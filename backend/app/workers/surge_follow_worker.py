"""🧪 Fix 606 극단 급등 따라가기 LONG — 가상매매 워커 (2026-12-31 사장님). 판정 = services/surge_follow.py(순수 함수).

🚫 주문 없음 — pump_flip_trades 가상 행과 텔레그램만. 실주문·인스턴스 코드를 부르지 않는다. 설정이 "on" 이어도 가상.
15분마다 깨어나 마감된 봉만 본다. UTC 0시대는 쉬고 1시대에 밀린 봉을 이어서 처리한다(진입가는 언제 처리해도 그 봉 시가라 같다).
  ① 24시간 티커(공유 캐시)로 거래대금이 있는 코인을 추리고, 일봉(하루 한 번 · 종목당 무게 1)으로 일주일 새 두 배로 뛰었거나 40% 넘게 빠진 코인만 남긴다.
  ② 남은 코인 + 열린 종목의 15분봉 1000개(무게 5)·4시간봉 99개(무게 1)로 여섯 칸을 판정. 7일 저가의 3배에 닿은 코인을 먼저 본다.
  ③ 못 받은 종목만 자리를 남겨 다음 회차에 이어 본다(최대 3시간 · 같은 거래는 겹치지 않음).
칸: mode surge15 = 본 전략 · srg_* = 비교용(텔레그램 없음 · 승격 대상 아님). signal_ts = 신호 봉 시작 · entry_ts = 진입 봉 시작 · roi_pct = 1배 순수익 %(왕복 0.2% + 실제 펀딩).
설정: surge_follow_mode(기본 shadow · off = 새 거래도 청산 기록도 멈춤) · surge_follow_telegram(기본 1).
"""
from __future__ import annotations

import json
import logging
from decimal import Decimal

from app.core.database import SessionLocal
from app.core.redis_client import get_redis_client
from app.services import surge_follow as F
from app.services.prepump_long import is_coin
from app.workers import pump_flip_worker as W

logger = logging.getLogger(__name__)
S_MODE, S_TG = "surge_follow_mode", "surge_follow_telegram"
BAR_KEY, LAST_KEY, DAY_KEY = "surgef:bar", "surgef:last", "surgef:day:"
D1 = 86_400_000
BARS = 1000                 # 무게 5
CATCHUP = 12                # 멈췄던 봉을 거슬러 보는 최대 수(3시간) — Claude가 정함
PRE_QV = 5_000_000.0        # 일봉을 받을 코인을 추리는 거래대금(신호 기준 1천만의 절반 — 24시간 창이 조금 달라도 놓치지 않게)
QUIET_H = 1


def _num(x) -> float | None:
    try:
        v = float(x)
        return v if 0 < v < 1e18 else None
    except (TypeError, ValueError):
        return None


def to_bars(raw: list, now: int) -> tuple[list[dict], dict[int, float]]:
    """(마감된 봉, 모든 봉의 시가 — 아직 안 끝난 봉 포함)."""
    seen: dict[int, dict] = {}
    opens: dict[int, float] = {}
    for x in raw or []:
        try:
            t = int(x[0])
            b = {"t": t, "o": float(x[1]), "h": float(x[2]), "l": float(x[3]), "c": float(x[4])}
        except (TypeError, ValueError, IndexError):
            continue
        try:
            b["qv"] = float(x[7])
        except (TypeError, ValueError, IndexError):
            b["qv"] = float("nan")                                          # 거래대금만 깨진 봉 — 신호에는 못 쓰지만 손절·익절은 본다
        opens[t] = b["o"]
        if t + F.M15 <= now:
            seen[t] = b
    return [seen[t] for t in sorted(seen)], opens


def day_range(raw: list) -> dict | None:
    """일봉 16개 → 7일 저가·고가와 「최근 8일 안에 두 배로 뛰었거나 40% 넘게 빠졌나」. 넉넉하게 잡는다(정확한 판정은 4시간봉·15분봉이 한다)."""
    v = [(h, lo) for x in raw or [] if (h := _num(x[2])) is not None and (lo := _num(x[3])) is not None]
    if not v:
        return None
    hot = False
    for i in range(max(0, len(v) - 9), len(v)):
        w = v[max(0, i - 8):i + 1]
        hot = hot or v[i][0] >= 2 * min(x[1] for x in w) or v[i][1] <= 0.6 * max(x[0] for x in w)
    return {"lo": min(x[1] for x in v[-9:]), "hi": max(x[0] for x in v[-9:]), "hot": hot}


def candidates(tickers: list, live: dict | set, days: dict[str, dict]) -> tuple[list[str], list[str]]:
    """(볼 코인 — 7일 저가의 3배에 닿은 코인이 앞, 일봉을 아직 못 받은 코인)."""
    first, rest, unknown = [], [], []
    for t in tickers or []:
        s = t.get("symbol")
        hi, lo, qv = _num(t.get("highPrice")), _num(t.get("lowPrice")), _num(t.get("quoteVolume"))
        if s not in live or hi is None or lo is None or (qv or 0) < PRE_QV:
            continue
        d = days.get(s)
        if d is None:
            unknown.append(s)
        elif hi >= (1 + F.MAIN.lo) * min(lo, d["lo"]):
            first.append(s)
        elif d["hot"] or hi >= 2 * min(lo, d["lo"]) or lo <= 0.6 * max(hi, d["hi"]):
            rest.append(s)
    return sorted(first) + sorted(rest), sorted(unknown)


def _load(r, key: str) -> dict:
    try:
        d = json.loads(r.get(key) or "{}")
        return d if isinstance(d, dict) else {}
    except Exception:                                                       # noqa: BLE001 — 없으면 다시 만든다
        return {}


def _open_rows(db) -> dict:
    """{(종목, 칸): (id, 진입가, 진입 시각)} — 값만 꺼내 두고 DB 연결은 놓는다."""
    from sqlalchemy import select
    from app.models.pump_flip_trade import PumpFlipTrade as Row
    q = select(Row.symbol, Row.mode, Row.id, Row.entry_price, Row.entry_ts).where(Row.mode.in_(list(F.TIERS)), Row.status == "OPEN")
    return {(x[0], x[1]): (x[2], float(x[3]), int(x[4])) for x in db.execute(q)}


def _busy_until(db, sym: str) -> dict[str, int]:
    from datetime import timezone
    from sqlalchemy import func, select
    from app.models.pump_flip_trade import PumpFlipTrade as Row
    q = select(Row.mode, func.max(Row.closed_at)).where(Row.mode.in_(list(F.TIERS)), Row.symbol == sym, Row.status == "CLOSED").group_by(Row.mode)
    return {m: int(round((v if v.tzinfo else v.replace(tzinfo=timezone.utc)).timestamp() * 1000)) for m, v in db.execute(q)}


def funding_sum(rows: list, entry_t: int, end: int) -> float:
    """진입 뒤 ~ 청산까지 낸 펀딩비율 합(거래소 시각은 몇 ms 늦게 찍힌다)."""
    return sum(float(x["fundingRate"]) for x in rows or [] if entry_t < int(x["fundingTime"]) // 60_000 * 60_000 <= end)


def apply_events(db, sym: str, mode: str, row_id: int | None, events: list[dict], funding) -> tuple[int, int, list[str]]:
    """사건을 행으로. funding(entry_t, end) 가 실패하면 예외 → 호출자가 이 종목만 되돌린다."""
    from app.models.pump_flip_trade import PumpFlipTrade as Row
    tier = F.TIERS[mode]
    side = "LONG" if tier.side > 0 else "SHORT"
    opened = closed = 0
    lines: list[str] = []
    row = db.get(Row, row_id) if row_id is not None else None
    for e in events:
        if e["kind"] == "open":
            sl, tp = F.levels(e["entry"], tier)
            row = Row(mode=mode, symbol=sym, side=side, signal_ts=e["signal_t"], entry_ts=e["entry_t"], entry_price=Decimal(str(e["entry"])),
                      sl_price=Decimal(str(sl)), tp_price=Decimal(str(tp)), status="OPEN", opened_at=W._dt(e["entry_t"]))
            db.add(row)
            opened += 1
            lines.append(f"🟢 {sym} {side} 진입 {e['entry']:.6g} · 손절 {sl:.6g} · 익절 {tp:.6g}")
        else:
            row.status, row.exit_price, row.exit_reason, row.closed_at = "CLOSED", Decimal(str(e["price"])), e["why"], W._dt(e["end"])
            closed += 1
            if e["why"] == "확인불가":
                lines.append(f"⚠️ {sym} 시세를 확인할 수 없어 성적에서 뺍니다")
                continue
            pct = F.net_pct(e["entry"], e["price"], funding(e["entry_t"], e["end"]), tier.side)
            row.roi_pct = Decimal(str(round(pct, 4)))
            lines.append(f"{'✅' if pct > 0 else '❌'} {sym} {e['why']} {e['price']:.6g} · {pct:+.1f}%")
    db.flush()
    return opened, closed, lines


def _forced_close(pos: tuple, w: dict, alive: bool, err: bool, upto: int) -> list[dict]:
    """봉이 더 오지 않는 열린 거래를 마지막으로 본 종가로 닫는다(본 봉이 하나도 없으면 「확인불가」 — 수익률을 비워 성적에서 뺀다). 목록에서 잠깐 빠지거나 조회가 잠깐 실패한 것일 수 있어 기다린다:
    거래가 끝난 종목 = 마지막 봉 뒤 하루 · 봉이 빠졌거나 조회가 안 되는 종목 = 최장 보유가 끝나고 하루."""
    t, px = w["last"] or (pos[2], pos[1])
    if w["events"] or upto < (pos[2] + (F.HOLD + F.N24) * F.M15 if alive or err else t + F.N24 * F.M15):
        return []
    return [{"kind": "close", "entry": pos[1], "entry_t": pos[2], "price": px, "end": t + F.M15, "why": "확인불가" if w["last"] is None else "봉빠짐" if alive else "거래종료"}]


def process_symbol(db, bc, sym: str, held: dict, alive: bool, since: int, upto: int, now: int, born: int | None = None) -> dict:
    """한 종목의 여섯 칸. 하나라도 실패하면 예외 → 이 종목 전체를 되돌리고 다음 회차에 같은 자리부터 다시."""
    out = {"opened": 0, "closed": 0, "dropped": 0, "gap": False, "seat": upto, "lines": []}
    busy, err = _busy_until(db, sym), False
    db.rollback()                                                           # 조회하는 동안 DB 연결을 붙들지 않는다
    try:
        bars, opens = to_bars(bc.get_klines(symbol=sym, interval="15m", limit=BARS) or [], now)
    except Exception:                                                       # noqa: BLE001
        if alive:
            raise
        bars, opens, err = [], {}, True                                     # 거래가 끝난 종목은 시세 조회가 거절된다
    if alive and (not bars or bars[-1]["t"] < upto):
        raise ValueError("마감 봉이 아직 없음")
    spans: list = []
    if alive:
        try:
            b4 = [b for b in to_bars(bc.get_klines(symbol=sym, interval="4h", limit=99) or [], now)[0] if b["t"] + F.H4 <= now]
        except Exception as e:                                              # noqa: BLE001 — 비교 칸 자료다. 본 칸과 청산은 그대로 진행
            b4 = []
            logger.warning("[Fix606] %s 4시간봉 실패: %s", sym, type(e).__name__)
        spans, end4 = F.hot_spans(b4), now // F.H4 * F.H4 - F.H4
        if F.has_hole(bars, since - (F.NEED - 1) * F.M15, upto, born=born) or F.has_hole(b4, end4 - 84 * F.H4, end4, F.H4, born):
            out["seat"] = since - F.M15                                     # 자료가 비어 판정이 끝나지 않음 → 자리를 옮기지 않는다
    fund: dict = {}

    def funding(a: int, b: int) -> float:
        if (a, b) not in fund:
            fund[a, b] = funding_sum(bc.get_funding_rates(symbol=sym, start_time=a, end_time=b + 60_000, limit=1000), a, b)
        return fund[a, b]
    todo = []
    for mode, tier in F.TIERS.items():
        pos, pb = held.get((sym, mode)), None
        if pos is None and not alive:
            continue
        if pos and bars and bars[0]["t"] > pos[2]:                          # 오래 멈춰 진입 봉이 창 밖 → 그 자리부터 따로 받는다
            pb = to_bars(bc.get_klines(symbol=sym, interval="15m", start_time=pos[2], limit=F.HOLD + 5) or [], now)[0]
        w = F.walk(bars, pos[1:] if pos else None, busy.get(mode, 0), since if alive else upto + 1, upto if alive or not bars else bars[-1]["t"], opens, pb, tier,
                   None if mode == F.MODE else spans)
        ev = w["events"] or (_forced_close(pos, w, alive, err, upto) if pos else [])
        out["dropped"] += w["dropped"]
        if w["gap"] and not ev:
            out["gap"], out["seat"] = True, since - F.M15
        if w["dropped_at"] is not None:
            out["seat"] = min(out["seat"], w["dropped_at"] - F.M15)         # 진입 봉 시가가 아직 없음 → 그 신호부터 다시
        if ev:
            for e in ev:
                if e["kind"] == "close" and e["why"] != "확인불가":
                    funding(e["entry_t"], e["end"])                         # 네트워크 조회는 DB 를 열기 전에 끝낸다
            todo.append((mode, pos[0] if pos else None, ev))
    for mode, rid, ev in todo:
        o, c, ln = apply_events(db, sym, mode, rid, ev, funding)
        out["opened"] += o
        out["closed"] += c
        if mode == F.MODE:                                                  # 텔레그램은 본 칸만
            out["lines"] += ln
    db.commit()
    return out


def run_surge_follow_once() -> dict:
    stat: dict = {"mode": None, "bar": None, "watch": 0, "first": [], "opened": 0, "closed": 0, "held": 0, "gap": [], "failed": [], "dropped": 0, "lost_bars": 0, "skipped": None}
    r, now = get_redis_client(), W._now_ms()

    def done(why=None):
        stat["skipped"] = why
        try:
            r.setex(LAST_KEY, 7 * 86_400, json.dumps({"at": now, **stat}))
        except Exception:                                                   # noqa: BLE001 — 표시용
            pass
        return stat
    upto = now // F.M15 * F.M15 - F.M15
    with SessionLocal() as db:
        mode = W._setting(db, S_MODE, "shadow").lower()
        stat["mode"] = mode
        if mode in ("off", "0", "false"):
            return done("off")
        if (now % D1) // 3_600_000 < QUIET_H:
            stat["skipped"] = "quiet"
            return stat
        try:
            seat = json.loads(r.get(BAR_KEY) or "{}")
            int(seat.get("last") or 0)
        except Exception as e:                                              # noqa: BLE001 — 읽지 못한 것을 「처음」으로 보면 밀린 봉을 잃는다
            return done(f"seat:{type(e).__name__}")
        # {"last": 마지막으로 훑은 봉, "sym": {밀린 종목: 거기까지 처리한 봉}}
        last, late = int(seat.get("last") or 0), {k: int(v) for k, v in (seat.get("sym") or {}).items()}
        if last >= upto and not late:
            stat["skipped"] = "done"
            return stat
        from app.integrations.binance.client import BinanceClient, get_ip_ban_remaining_sec
        if get_ip_ban_remaining_sec() > 0:
            return done("ip_ban")
        bc = BinanceClient(api_key="", api_secret="", is_testnet=False)     # 공개 시세만 — 키 없음
        held = _open_rows(db)
        db.rollback()
        try:
            info, tick = bc.get_exchange_info() or {}, bc.get_24hr_ticker() or []
        except Exception as e:                                              # noqa: BLE001
            return done(f"universe:{type(e).__name__}")
        live = {s["symbol"]: int(s.get("onboardDate") or 0) or None for s in info.get("symbols", []) if s.get("quoteAsset") == "USDT" and s.get("contractType") == "PERPETUAL" and s.get("status") == "TRADING" and is_coin(s)}
        if not live or not tick:
            return done("universe_empty")
        base = last if last > 0 else upto - F.M15                           # 첫 회차는 방금 마감된 봉부터
        floor = upto - CATCHUP * F.M15
        stat["lost_bars"] = max(0, (floor - base) // F.M15)
        day = now // D1
        days = _load(r, DAY_KEY + str(day))
        miss = 0
        todo = candidates(tick, live, days)[1]
        turn = upto // F.M15 % len(todo) if todo else 0                     # 늘 같은 종목에서 막히지 않게 시작 자리를 돌린다
        for s in todo[turn:] + todo[:turn]:
            if get_ip_ban_remaining_sec() > 0 or miss >= 5:                 # 한 종목 탓이면 넘어가고, 여럿이면 공통 한도로 보고 다음 회차에
                break
            try:
                if (d := day_range(bc.get_klines(symbol=s, interval="1d", limit=16))) is not None:
                    days[s] = d
            except Exception as e:                                          # noqa: BLE001
                miss += 1
                logger.warning("[Fix606] %s 일봉 실패: %s", s, type(e).__name__)
        r.setex(DAY_KEY + str(day), 2 * 86_400, json.dumps(days))
        watch, unknown = candidates(tick, live, days)
        stat["watch"], stat["first"] = len(watch), watch[:10]
        pend = {s: late.get(s, base) for s in unknown}                      # 아직 못 본 종목은 자리를 남겨 다음에 이어 본다
        failed = [f"일봉 {len(unknown)}종목"] if unknown else []
        lines: list[str] = []
        own = {s for s, _ in held}
        order = list(dict.fromkeys(sorted(own) + watch + sorted(s for s in late if s in live and s not in unknown)))
        for sym in order:
            seen = max(late.get(sym, base), floor)
            try:
                if get_ip_ban_remaining_sec() > 0:
                    raise RuntimeError("ip_ban")
                alive = sym in live
                res = process_symbol(db, bc, sym, held, alive, seen + F.M15, upto, now, live.get(sym))
            except Exception as e:                                          # noqa: BLE001 — 한 종목 실패는 그 종목만 되돌린다
                db.rollback()
                pend[sym] = seen
                failed.append(sym)
                logger.warning("[Fix606] %s 처리 실패: %s", sym, type(e).__name__)
                continue
            if alive and res["seat"] < upto:                                    # 판정을 다 못 했다 → 자료가 채워지면 그 자리부터 다시(최대 3시간)
                pend[sym] = max(res["seat"], floor)
            stat["opened"] += res["opened"]
            stat["closed"] += res["closed"]
            stat["dropped"] += res["dropped"]
            stat["gap"] += [sym] if res["gap"] else []
            lines += res["lines"]
        stat["failed"], stat["held"], stat["bar"] = failed[:10], len(_open_rows(db)), upto
        db.rollback()
        r.set(BAR_KEY, json.dumps({"last": upto, "sym": pend}))
        if stat["lost_bars"]:
            lines.append(f"⚠️ 멈춘 동안의 15분봉 {stat['lost_bars']}개는 새 신호를 보지 못했습니다")
        if lines and W._setting(db, S_TG, "1").lower() not in ("0", "false", "off"):
            try:
                from app.services.notification_service import NotificationService
                NotificationService(db).send_system_alert(title="🧪 극단 급등 따라가기 LONG (가상 · 주문 없음)", body="\n".join(lines[:20]))
                db.commit()
            except Exception as e:                                          # noqa: BLE001
                db.rollback()
                logger.warning("[Fix606] 텔레그램 실패: %s", type(e).__name__)
    return done()
