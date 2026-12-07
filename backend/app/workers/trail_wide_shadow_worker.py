"""🪁 트레일링 넓히기 그림자 기록 (Fix 520 · 기록·알림 전용 · 주문·설정 변경 없음).

사장님 2026-12-07 「그림자로 트레일링 넓히는 규칙 만들어줘」·「그림자 워커 진행해줘」
— POWER #4527 이 트레일링(고점 대비 ROI 5%p)으로 0.0946 에 전량 청산된 뒤 같은 날 0.208.

사전 연구(scripts/entry_condition_study/trailing_wide_study_2026_12_07.py, 197건): 고점 대비 5~20% 로 넓히면
평균 +0.5~3.5% 지만 중앙값 −0.2~−6%·이긴 비율 28~49% — 큰 급등 몇 건이 평균을 끌어올림. 거래대금 급증 배수로도 갈리지 않음.
→ 실주문에 넣을 근거 없음. 실제 트레일링 청산마다 「넓혔다면」을 따라가 실전 증거를 모은다.

15분마다(:07 :22 :37 :52)
  ① 새 「[TRAILING_TP 익절」 알림(커서 trailwide:cursor, 처음은 최근 24시간) → 추적 생성
     시작 고점 = 청산가 × (1 + 방향 × 5/레버리지/100) (기본 되돌림을 가격으로 되돌린 근사) · 청산 직전 1H 거래대금 급증 배수
  ② 열린 추적마다 공개 15분 봉(마감만) → 폭 W 마다 advance · trailwide_days 지나면 남은 W 는 마지막 종가로 닫음
  ③ 다 닫히면 텔레그램 한 통 + trailwide:done(300개) · 발송 실패면 다음 회차에 다시
설정 trailwide_mode on/off(기본 on) · trailwide_widths "5,10,15,20"(가격 %) · trailwide_days 7 — Claude가 정함.
"""
from __future__ import annotations

import json
import logging
import math
import re
from datetime import datetime, timedelta, timezone

from app.core.database import SessionLocal

logger = logging.getLogger(__name__)

M15, H1 = 900_000, 3_600_000
TITLE_LIKE = "%[TRAILING_TP 익절%"
TRACK_TTL = 40 * 86_400
DONE_KEEP = 300
BASE_RETRACE_ROI = 5.0          # 운영 기본 트레일링 되돌림(ROI %p) — risk_constants.TRAILING_RETRACE_PCT 와 같은 값
DEFAULT_WIDTHS = (5.0, 10.0, 15.0, 20.0)
MAX_BARS = 672


def parse_widths(raw: str | None) -> list[float]:
    out: list[float] = []
    for x in str(raw or "").split(","):
        try:
            f = float(x)
        except ValueError:
            continue
        if math.isfinite(f) and 0 < f <= 50 and f not in out:
            out.append(f)
    return sorted(out)[:6] or list(DEFAULT_WIDTHS)


def parse_days(raw: str | None) -> int:
    try:
        d = int(float(raw or 7))
    except ValueError:
        return 7
    return d if 1 <= d <= 30 else 7


def advance(v: dict, bars: list[dict], sg: int, w: float) -> dict:
    """보수적 순서 — 이 봉에서 「직전 고점 기준 stop」 에 먼저 닿았나 보고, 아니면 고점 갱신.
    v = {pk, out, out_t}. out 이 정해지면 그대로 둔다. 새 dict 를 돌려준다."""
    v = dict(v)
    if v.get("out") is not None:
        return v
    pk = v["pk"]
    for b in bars:
        stop = pk * (1 - sg * w)
        if sg > 0 and b["l"] <= stop:
            v.update(pk=pk, out=min(stop, b["o"]), out_t=b["t"])
            return v
        if sg < 0 and b["h"] >= stop:
            v.update(pk=pk, out=max(stop, b["o"]), out_t=b["t"])
            return v
        pk = max(pk, b["h"]) if sg > 0 else min(pk, b["l"])
    v["pk"] = pk
    return v


def _num(pat: str, body: str) -> float | None:
    m = re.search(pat, body or "")
    if not m:
        return None
    try:
        f = float(m.group(1).replace(",", ""))
    except ValueError:
        return None
    return f if math.isfinite(f) and f > 0 else None


def _closed(raw, now: int, step: int) -> list[dict]:
    return [{"t": int(x[0]), "o": float(x[1]), "h": float(x[2]), "l": float(x[3]), "c": float(x[4]), "qv": float(x[7])}
            for x in raw or [] if int(x[0]) + step <= now]


def _surge(bc, sym: str, t0: int, now: int) -> float | None:
    try:
        h = _closed(bc.get_klines(symbol=sym, interval="1h", limit=500, start_time=t0 // H1 * H1 - 481 * H1), now, H1)
    except Exception:  # noqa: BLE001
        return None
    prev = [x["qv"] for x in h if x["t"] + H1 <= t0]
    if len(prev) < 100:
        return None
    base = sum(prev[-481:-1]) / max(1, len(prev[-481:-1]))
    return round(prev[-1] / base, 1) if base > 0 else None


def _fmt_done(tr: dict) -> str:
    kst = timezone(timedelta(hours=9))
    t = lambda ms: datetime.fromtimestamp(ms / 1000, kst).strftime("%m/%d %H:%M")
    sx = "—" if tr.get("surge") is None else f"{tr['surge']:g}배"
    lines = [f"#{tr['id']} {tr['sym']} {tr['side']} · 실제 트레일링 {tr['px']:.6g} ({t(tr['t0'])} KST) · 수량 {tr['qty']:,.0f} · 직전 1H 거래대금 {sx}"]
    for w, v in sorted(tr["v"].items(), key=lambda kv: float(kv[0])):
        out = v.get("out")
        if out is None:
            continue
        pct = (out / tr["px"] - 1) * tr["sg"] * 100
        usd = (out - tr["px"]) * tr["qty"] * tr["sg"]
        lines.append(f"   고점 −{float(w):g}%: {out:.6g} ({pct:+.1f}% · {usd:+,.0f} USDT) {t(v['out_t'])}{' 만료' if v.get('exp') else ''}")
    return "\n".join(lines)


def run_trail_wide_once() -> dict:
    from sqlalchemy import select
    from app.models.notification import Notification
    from app.models.strategy_instance import StrategyInstance
    from app.workers import pump_flip_worker as W
    stat: dict = {"new": 0, "open": 0, "done": 0, "skipped": None}
    with SessionLocal() as db:
        if W._setting(db, "trailwide_mode", "on").lower() != "on":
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
        widths = parse_widths(W._setting(db, "trailwide_widths", ""))
        days = parse_days(W._setting(db, "trailwide_days", "7"))
        now = W._now_ms()
        bc = C.BinanceClient(api_key="", api_secret="", is_testnet=False)        # 공개 시세만 — 키 없음

        # ① 새 트레일링 알림 → 추적
        cur = r.get("trailwide:cursor")
        q = select(Notification).where(Notification.title.like(TITLE_LIKE))
        if cur is None:
            q = q.where(Notification.created_at >= datetime.fromtimestamp(now / 1000, timezone.utc) - timedelta(hours=24))
        else:
            q = q.where(Notification.id > int(cur))
        last_id = int(cur) if cur is not None else 0
        for n in db.execute(q.order_by(Notification.id).limit(50)).scalars():
            last_id = max(last_id, n.id)
            key = f"trailwide:track:{n.id}"
            if r.get(key) is not None or not n.strategy_instance_id:
                continue
            s = db.get(StrategyInstance, n.strategy_instance_id)
            px, qty = _num(r"청산 단가\s*:\s*([0-9.,]+)", n.body), _num(r"청산 수량\s*:\s*([0-9.,]+)", n.body)
            if s is None or px is None or qty is None or s.side not in ("LONG", "SHORT"):
                continue
            sg = 1 if s.side == "LONG" else -1
            lev = max(1, int(s.leverage or 1))
            ts = n.sent_at or n.created_at
            t0 = int((ts if ts.tzinfo else ts.replace(tzinfo=timezone.utc)).timestamp() * 1000)
            pk0 = px * (1 + sg * BASE_RETRACE_ROI / lev / 100)
            tr = {"nid": n.id, "id": s.id, "sym": s.symbol, "side": s.side, "sg": sg, "lev": lev, "px": px, "qty": qty, "t0": t0,
                  "surge": None if C.get_ip_ban_remaining_sec() > 0 else _surge(bc, s.symbol, t0, now),
                  "last_t": t0 // M15 * M15, "v": {f"{w:g}": {"pk": pk0, "out": None, "out_t": None} for w in widths}}
            r.setex(key, TRACK_TTL, json.dumps(tr))
            r.sadd("trailwide:open", n.id)
            stat["new"] += 1
        if last_id:
            r.set("trailwide:cursor", last_id)

        # ② 열린 추적 진행
        done_msgs: list[tuple[int, dict, str]] = []
        for nid in sorted(int(x) for x in (r.smembers("trailwide:open") or set())):
            key = f"trailwide:track:{nid}"
            raw = r.get(key)
            if raw is None:
                r.srem("trailwide:open", nid)
                continue
            try:
                tr = json.loads(raw)
                if any(v.get("out") is None for v in tr["v"].values()):
                    if C.get_ip_ban_remaining_sec() > 0:
                        stat["skipped"] = "ip_ban_mid"
                        break
                    start = tr["last_t"] + M15 if tr.get("seen") else tr["last_t"]
                    try:                                  # 시세 실패(상장폐지 400 등)여도 아래 만료 닫기는 돈다 — 영원히 안 닫히는 추적 방지
                        bars = [b for b in _closed(bc.get_klines(symbol=tr["sym"], interval="15m", limit=MAX_BARS, start_time=start), now, M15)
                                if b["t"] >= start and b["t"] + M15 > tr["t0"]]
                    except Exception as e:  # noqa: BLE001
                        logger.warning("[trailwide] %s 시세 실패: %s", tr["sym"], type(e).__name__)
                        bars = []
                    end = tr["t0"] + days * 86_400_000
                    use = [b for b in bars if b["t"] + M15 <= end]          # 만료 시각 넘는 봉은 쓰지 않는다
                    for w, v in tr["v"].items():
                        tr["v"][w] = advance(v, use, tr["sg"], float(w) / 100)
                    if use:
                        tr["last_t"], tr["seen"] = use[-1]["t"], True
                        tr["last_c"] = use[-1]["c"]
                    if now >= end or (bars and bars[-1]["t"] >= end):
                        for w, v in tr["v"].items():
                            if v.get("out") is None:
                                v.update(out=tr.get("last_c") or tr["px"], out_t=tr["last_t"], exp=True)
                r.setex(key, TRACK_TTL, json.dumps(tr))
                stat["open"] += 1
                if all(v.get("out") is not None for v in tr["v"].values()):
                    done_msgs.append((nid, tr, _fmt_done(tr)))
            except Exception as e:  # noqa: BLE001 — 한 추적 실패는 다른 추적을 막지 않는다
                logger.warning("[trailwide] %s 건너뜀: %s", nid, type(e).__name__)

        # ③ 완료 알림 → 성공한 것만 완료 처리
        for nid, tr, body in done_msgs:
            ok = False
            try:
                from app.services.notification_service import NotificationService
                n = NotificationService(db).send_system_alert(
                    title="🪁 트레일링 넓혔다면 (그림자 · 주문 없음)",
                    body=body + "\n\n※ 15분 봉 근사 · 시작 고점은 청산가에서 기본 되돌림 5 ROI%p 로 역산 · 실주문 트레일링은 그대로")
                ok = getattr(n, "send_status", "SENT") == "SENT"
            except Exception as e:  # noqa: BLE001
                logger.warning("[trailwide] 텔레그램 실패: %s", type(e).__name__)
            if ok:
                r.lpush("trailwide:done", json.dumps(tr))
                r.ltrim("trailwide:done", 0, DONE_KEEP - 1)
                r.srem("trailwide:open", nid)
                stat["done"] += 1
        try:
            r.setex("trailwide:last", 7 * 86_400, json.dumps({"at": now, **stat}))
        except Exception:  # noqa: BLE001
            pass
    return stat
