"""🔔 보유 포지션 상황 변화 텔레그램 (Fix 519 · 표시·알림 전용 · 주문 없음).

사장님 2026-12-07 「인스턴스에 추가 계산기 넣고 텔레그램 알림도 만들어줘」 — 앞서 「포지션 추가를 해서 수익으로 마무리 할수 있게 실시간 리포트해줘」.

15분마다(:03 :18 :33 :48 — 1H 마감 3분 뒤) 보유 중 인스턴스마다 공개 1H 봉 721개(종목당 1번)로 상태를 만들고
바뀐 것만 한 통에 묶어 보낸다.
  ① 4H 마감 종가 vs 4H EMA20 · EMA50 (위/아래)          ② 1H 마감 종가가 직전 30일(719봉) 최저 이탈 · 최고 돌파
  ③ 위험 단계(보통/주의/위험 = 불리 먼저 <50 / ≥50 / ≥70%)  ④ 강제청산까지 20% 이내 처음
메시지 = 현재가(표시가 → 진행 중 1H 종가 순)·ROI·위험 막대 % + 추가 계산(설정 posrisk_add_amounts) + 「주문 없음 · 판단은 사장님」.
상태 Redis posrisk:alert:{id} (30일) — 처음 보는 인스턴스는 저장만(알림 없음) · 발송 성공 뒤에만 저장(실패하면 다음 회차에 다시).
설정 posrisk_alert_mode on/off (기본 on).
"""
from __future__ import annotations

import json
import logging

from app.core.database import SessionLocal

logger = logging.getLogger(__name__)

H1, H4 = 3_600_000, 14_400_000
STATE_TTL = 30 * 86_400
NEAR_LIQ_PCT = 20.0           # Claude가 정함
BARS = 721
MSG_LIMIT = 3_500             # 텔레그램 4,096자 한도 여유 — Claude가 정함


def _ema(xs: list[float], n: int) -> list[float]:
    a, out = 2 / (n + 1), []
    for i, x in enumerate(xs):
        out.append(x if i == 0 else a * x + (1 - a) * out[-1])
    return out


def chart_state(rows: list[dict]) -> dict | None:
    """마감 1H 봉 시간순 → {e20, e50(4H 마감 종가가 EMA 위인가), lo, hi(30일 최저 이탈·최고 돌파), c, t}. 봉이 모자라면 None."""
    if len(rows) < 240:
        return None
    if any(b["t"] - a["t"] != H1 for a, b in zip(rows, rows[1:])):
        return None                                   # 봉 공백 → EMA·30일 판정이 틀어진다 → 이번 회차는 판정 안 함(상태 유지)
    g: dict[int, list[dict]] = {}
    for r in rows:
        g.setdefault(r["t"] // H4, []).append(r)
    c4 = [v[-1]["c"] for k, v in sorted(g.items()) if len(v) == 4]
    if len(c4) < 50:
        return None
    e20, e50 = _ema(c4, 20)[-1], _ema(c4, 50)[-1]
    last, prev = rows[-1], rows[:-1][-719:]
    return {"e20": c4[-1] > e20, "e50": c4[-1] > e50, "ema20": e20, "ema50": e50,
            "lo": last["c"] < min(x["l"] for x in prev), "hi": last["c"] > max(x["h"] for x in prev),
            "lo30": min(x["l"] for x in prev), "hi30": max(x["h"] for x in prev), "c": last["c"], "t": last["t"] + H1}


def events(old: dict | None, new: dict) -> list[str]:
    """이전 상태 → 지금 상태에서 바뀐 것만 사람 말로. 처음(old None)은 빈 목록."""
    if not old:
        return []
    ev: list[str] = []
    for k, n in (("e20", "4H EMA20"), ("e50", "4H EMA50")):
        if k in old and k in new and old[k] != new[k]:
            ev.append(f"4H 종가가 {n}({new.get('ema' + k[1:], 0):.6g}) {'위로 올라섬 ▲' if new[k] else '아래로 내려감 ▼'}")
    if new.get("lo") and not old.get("lo"):
        ev.append(f"1H 종가가 30일 최저({new.get('lo30', 0):.6g}) 아래로 이탈 ▼")
    if new.get("hi") and not old.get("hi"):
        ev.append(f"1H 종가가 30일 최고({new.get('hi30', 0):.6g}) 위로 돌파 ▲")
    if old.get("danger") and new.get("danger") and old["danger"] != new["danger"]:
        ev.append(f"위험 단계 {old['danger']} → {new['danger']}")
    if new.get("near") and not old.get("near"):
        ev.append(f"강제청산까지 {NEAR_LIQ_PCT:g}% 이내 진입 🚨")
    return ev


def _fmt(s, v: dict, ev: list[str]) -> str:
    R = v.get("risk") or {}
    head = f"#{s.id} {s.symbol} {s.side} · 현재 {v['px']:.6g} · ROI {v['roi']:+.1f}%"
    bar = (f"   {R['fav']['name']} 먼저 {R['p_fav']}% / {R['adv']['name']} 먼저 {R['p_adv']}% "
           f"(장세 따라 {R['lo']}~{R['hi']}%) {R['danger']}") if R else ""
    lines = [head] + ([bar] if bar else []) + [f"   • {e}" for e in ev]
    for x in v.get("scen") or []:
        p = f"{x['p_be'][0]}%" if x.get("p_be") else "—"
        liq = "—" if x.get("liq_pct") is None else f"{x['liq_pct']:+.0f}%"
        lines.append(f"   ➕ {'추가 없음' if not x['add'] else '+' + format(int(x['add']), ',')}: 평단 {x['avg']:.6g} · 본전 {x['be_pct']:+.0f}% 먼저 {p}"
                     f" · 청산 {liq} · 청산되면 {int(x['risk_margin']):,}")
    return "\n".join(lines)


def run_posrisk_alert_once() -> dict:
    from app.services import position_risk as PR
    from app.services import position_view as PV
    from app.workers import pump_flip_worker as W
    stat: dict = {"held": 0, "changed": 0, "sent": False, "skipped": None}
    with SessionLocal() as db:
        if W._setting(db, "posrisk_alert_mode", "on").lower() != "on":
            stat["skipped"] = "off"
            return stat
        import app.integrations.binance.client as C
        if C.get_ip_ban_remaining_sec() > 0:
            stat["skipped"] = "ip_ban"
            return stat
        try:
            from app.core.redis_client import get_redis_client
            r = get_redis_client()
        except Exception:  # noqa: BLE001
            stat["skipped"] = "no_redis"
            return stat
        items = PV.held(db, None, r)
        stat["held"] = len(items)
        if not items:
            return stat
        amounts = PR.parse_amounts(W._setting(db, "posrisk_add_amounts", ""))
        try:                                          # 메시지·위험·청산 거리는 지금 가격(표시가) — 사건 ①② 만 마감 봉
            from app.services.mark_price_cache import get_mark_prices_bulk
            marks = {k.upper(): float(v) for k, v in get_mark_prices_bulk(list({it["s"].symbol for it in items})).items()}
        except Exception:  # noqa: BLE001
            marks = {}
        live: dict[str, float] = {}
        bc = C.BinanceClient(api_key="", api_secret="", is_testnet=False)        # 공개 시세만 — 키 없음
        now = W._now_ms()
        charts: dict[str, dict | None] = {}
        blocks: list[str] = []
        to_save: dict[int, dict] = {}
        for it in items:
            s = it["s"]
            try:
                if s.symbol not in charts:
                    if C.get_ip_ban_remaining_sec() > 0:
                        stat["skipped"] = "ip_ban_mid"
                        break
                    raw = bc.get_klines(symbol=s.symbol, interval="1h", limit=BARS)
                    rows = [{"t": int(x[0]), "o": float(x[1]), "h": float(x[2]), "l": float(x[3]), "c": float(x[4])}
                            for x in raw or [] if int(x[0]) + H1 <= now]
                    if raw and int(raw[-1][0]) + H1 > now:
                        live[s.symbol] = float(raw[-1][4])          # 진행 중 봉 종가 = 지금 가격 대용
                    charts[s.symbol] = chart_state(rows)
                cs = charts[s.symbol]
                if cs is None:
                    continue
                px = marks.get(s.symbol.upper()) or live.get(s.symbol) or cs["c"]
                v = PV.view(it, px, amounts)
                if v is None:
                    continue
                liq_lv = next((x for x in v["levels"] if x["name"] == "강제청산"), None)
                new = {k: cs[k] for k in ("e20", "e50", "lo", "hi", "ema20", "ema50", "lo30", "hi30")}
                new["danger"] = (v.get("risk") or {}).get("danger")
                new["near"] = bool(liq_lv and abs(liq_lv["dist"]) <= NEAR_LIQ_PCT)
                key = f"posrisk:alert:{s.id}"
                try:
                    old = json.loads(r.get(key) or "null")
                except ValueError:
                    old = None
                ev = events(old if isinstance(old, dict) else None, new)
                if ev:
                    stat["changed"] += 1
                    blocks.append(_fmt(s, v, ev))
                to_save[s.id] = new
            except Exception as e:  # noqa: BLE001 — 한 종목 실패는 다음 종목을 막지 않는다
                logger.warning("[posrisk-alert] %s 건너뜀: %s", s.symbol, type(e).__name__)
        sent_ok = True
        if blocks:
            sent_ok = False
            try:
                from app.services.notification_service import NotificationService
                tail = "\n\n※ 확률은 거리 기준(과거 검증) · 추가 계산은 지금 가격·레버리지 그대로, 청산가는 근사 · 판단은 사장님"
                parts, cur = [], ""
                for b in blocks:                                  # 텔레그램 4,096자 한도(넘으면 잘림) → MSG_LIMIT 넘으면 나눠 보냄
                    if cur and len(cur) + len(b) + 2 > MSG_LIMIT:
                        parts.append(cur)
                        cur = ""
                    cur = f"{cur}\n\n{b}" if cur else b
                parts.append(cur)
                sent_ok = True
                for i, body in enumerate(parts):
                    n = NotificationService(db).send_system_alert(
                        title="🔔 보유 포지션 상황 변화 (알림만 · 주문 없음)" + (f" {i + 1}/{len(parts)}" if len(parts) > 1 else ""),
                        body=body[:MSG_LIMIT] + tail)
                    sent_ok = sent_ok and getattr(n, "send_status", "SENT") == "SENT"
            except Exception as e:  # noqa: BLE001
                logger.warning("[posrisk-alert] 텔레그램 실패: %s", type(e).__name__)
            stat["sent"] = sent_ok
        for sid, st in to_save.items():
            if sent_ok:                                           # 실패하면 상태를 안 바꿔 다음 회차에 다시 보낸다
                r.setex(f"posrisk:alert:{sid}", STATE_TTL, json.dumps(st))
        try:
            r.setex("posrisk:last", 7 * 86_400, json.dumps({"at": now, **stat}))
        except Exception:  # noqa: BLE001
            pass
    return stat
