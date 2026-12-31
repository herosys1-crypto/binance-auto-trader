"""🔄 Fix 607 급등 SHORT → 손절되면 LONG 뒤집기 — 가상매매 워커 (2027-01-01 사장님). 판정 = services/tier_flip.py(순수 함수).

🚫 주문 없음 — pump_flip_trades 가상 행과 텔레그램만. 실주문·인스턴스 코드를 부르지 않는다. 설정이 "on" 이어도 가상.
매시 1시간봉 마감 뒤. UTC 0시대는 쉬고 1시대에 밀린 봉을 이어서 처리한다(진입가는 그 봉 시가라 같다).
  ① 하루 한 번 일봉 38개(종목당 무게 1)로 7일 고가가 30일 저가의 3배에 닿은 코인만 남긴다(넉넉하게 — 정확한 판정은 1시간봉).
  ② 남은 코인 + 열린 종목의 1시간봉으로 판정. 순환 상태는 DB 의 거래 행과 봉에서 매번 다시 센다(서버가 다시 떠도 이어진다).
  ③ 못 받은 종목만 자리를 남겨 다음 회차에 이어 본다(최대 12시간). 1단계 손절 뒤의 LONG 은 자리와 상관없이 반드시 연다.
mode: tf_s1 일반 SHORT · tf_l1 뒤집은 LONG · tf_s2 극단 SHORT · tf_s3 초극단 SHORT. roi_pct = 1배 순수익 %(왕복 0.2% + 실제 펀딩).
설정: tier_flip_mode(기본 shadow · off = 새 거래도 청산 기록도 멈춤) · tier_flip_telegram(기본 1).
"""
from __future__ import annotations

import json
import logging
from datetime import timezone
from decimal import Decimal

from app.core.database import SessionLocal
from app.core.redis_client import get_redis_client
from app.services import tier_flip as F
from app.services.prepump_long import is_coin
from app.workers import pump_flip_worker as W
from app.workers.surge_follow_worker import _load, _num, funding_sum

logger = logging.getLogger(__name__)
S_MODE, S_TG = "tier_flip_mode", "tier_flip_telegram"
BAR_KEY, LAST_KEY, DAY_KEY = "tierf:bar", "tierf:last", "tierf:day:"
D1 = 86_400_000
CATCHUP = 12                # 멈췄던 봉을 거슬러 보는 최대 수(시간) — Claude가 정함
PRE_QV = 5_000_000.0        # 신호 기준 1천만의 절반 — 24시간 창이 조금 달라도 놓치지 않게
QUIET_H = 1
MAX_PAGES = 40              # 1,500봉씩 — 옛 순환의 시작까지 거슬러 받는다


def to_bars(raw: list, now: int) -> tuple[list[dict], dict[int, float]]:
    """(마감된 봉, 모든 봉의 시가 — 아직 안 끝난 봉 포함)."""
    seen: dict[int, dict] = {}
    opens: dict[int, float] = {}
    for x in raw or []:
        try:
            b = {"t": int(x[0]), "o": float(x[1]), "h": float(x[2]), "l": float(x[3]), "c": float(x[4])}
        except (TypeError, ValueError, IndexError):
            continue
        try:
            b["qv"] = float(x[7])
        except (TypeError, ValueError, IndexError):
            b["qv"] = float("nan")
        opens[b["t"]] = b["o"]
        if b["t"] + F.H1 <= now:
            seen[b["t"]] = b
    return [seen[t] for t in sorted(seen)], opens


def day_range(raw: list) -> dict | None:
    """일봉 → 30일 저가 · 최근 8일 고가(조금 넓게 잡는다)."""
    v = [(h, lo) for x in raw or [] if (h := _num(x[2])) is not None and (lo := _num(x[3])) is not None]
    return {"lo": min(x[1] for x in v), "hi": max(x[0] for x in v[-9:])} if v else None


def candidates(tickers: list, live: set, days: dict[str, dict]) -> tuple[list[str], list[str]]:
    """(볼 코인, 일봉을 아직 못 받은 코인)."""
    watch, unknown = [], []
    for t in tickers or []:
        s = t.get("symbol")
        hi, lo, qv = _num(t.get("highPrice")), _num(t.get("lowPrice")), _num(t.get("quoteVolume"))
        if s not in live or hi is None or lo is None or (qv or 0) < PRE_QV:
            continue
        if (d := days.get(s)) is None:
            unknown.append(s)
        elif max(hi, d["hi"]) >= F.MULT[0] * min(lo, d["lo"]):
            watch.append(s)
    return sorted(watch), sorted(unknown)


def _open_symbols(db) -> set[str]:
    from sqlalchemy import select
    from app.models.pump_flip_trade import PumpFlipTrade as Row
    return set(db.scalars(select(Row.symbol).where(Row.mode.in_(list(F.LEGS)), Row.status == "OPEN")))


def load_legs(db, sym: str) -> list[dict]:
    """마지막 tf_s1 부터의 거래들 = 현재(또는 마지막) 순환. 값만 꺼내 두고 DB 연결은 놓는다."""
    from sqlalchemy import select
    from app.models.pump_flip_trade import PumpFlipTrade as Row
    ms = lambda v: None if v is None else int(round((v if v.tzinfo else v.replace(tzinfo=timezone.utc)).timestamp() * 1000))   # noqa: E731
    q = select(Row.id, Row.mode, Row.signal_ts, Row.entry_price, Row.entry_ts, Row.closed_at, Row.exit_reason).where(
        Row.mode.in_(list(F.LEGS)), Row.symbol == sym).order_by(Row.entry_ts.desc()).limit(10)
    out: list[dict] = []
    for x in db.execute(q):
        out.append({"id": x[0], "mode": x[1], "signal_t": int(x[2]), "entry": float(x[3]), "entry_t": int(x[4]), "end": ms(x[5]), "why": x[6]})
        if x[1] == F.SHORTS[0]:
            break
    return out[::-1]


def fetch(bc, sym: str, start: int, now: int) -> tuple[list[dict], dict[int, float]]:
    """start 부터 지금까지의 1시간봉. 짧으면 한 번(무게 5), 길면 1,500개씩(무게 10)."""
    if now - start <= 990 * F.H1:
        return to_bars(bc.get_klines(symbol=sym, interval="1h", limit=1000) or [], now)
    raw: list = []
    for _ in range(MAX_PAGES):
        part = bc.get_klines(symbol=sym, interval="1h", start_time=start, limit=1500) or []
        raw += part
        if len(part) < 1500:
            break
        start = int(part[-1][0]) + F.H1
    return to_bars(raw, now)


def apply_events(db, sym: str, legs: list[dict], events: list[dict], funding) -> tuple[int, int, list[str]]:
    """사건을 행으로. funding(entry_t, end) 가 실패하면 예외 → 호출자가 이 종목만 되돌린다."""
    from app.models.pump_flip_trade import PumpFlipTrade as Row
    rows = {(x["mode"], x["entry_t"]): x["id"] for x in legs if x["end"] is None}
    new: dict = {}
    opened = closed = 0
    lines: list[str] = []
    for e in events:
        key, g = (e["mode"], e["entry_t"]), F.LEGS[e["mode"]]
        if e["kind"] == "open":
            sl, tp = F.levels(e["mode"], e["entry"])
            row = new[key] = Row(mode=e["mode"], symbol=sym, side="LONG" if g.side > 0 else "SHORT", signal_ts=e["signal_t"], entry_ts=e["entry_t"],
                                 entry_price=Decimal(str(e["entry"])), sl_price=Decimal(str(sl)), tp_price=Decimal(str(tp)), status="OPEN", opened_at=W._dt(e["entry_t"]))
            db.add(row)
            opened += 1
            lines.append(f"🟢 {sym} {g.name} 진입 {e['entry']:.6g} · 손절 {sl:.6g} · 익절 {tp:.6g}")
            continue
        row = new.get(key) or db.get(Row, rows[key])
        row.status, row.exit_price, row.exit_reason, row.closed_at = "CLOSED", Decimal(str(e["price"])), e["why"], W._dt(e["end"])
        closed += 1
        if e["why"] == "확인불가":
            lines.append(f"⚠️ {sym} {g.name} 시세를 확인할 수 없어 성적에서 뺍니다")
            continue
        pct = F.net_pct(e["mode"], e["entry"], e["price"], funding(e["entry_t"], e["end"]))
        row.roi_pct = Decimal(str(round(pct, 4)))
        lines.append(f"{'✅' if pct > 0 else '❌'} {sym} {g.name} {e['why']} {e['price']:.6g} · {pct:+.1f}%")
    db.flush()
    return opened, closed, lines


def _forced_close(x: dict, last: tuple | None, waiting: bool, upto: int) -> list[dict]:
    """봉이 더 오지 않는 열린 거래를 마지막으로 본 종가로 닫는다(본 봉이 없으면 「확인불가」 — 수익률을 비워 성적에서 뺀다).
    거래가 끝난 종목 = 마지막 봉 뒤 하루 · 봉이 빠졌거나 조회가 안 되는 종목(waiting) = 최장 보유가 끝나고 하루."""
    t, px = last or (x["entry_t"], x["entry"])
    if upto < (x["entry_t"] + (F.LEGS[x["mode"]].hold + F.N24) * F.H1 if waiting else t + F.N24 * F.H1):
        return []
    return [{"kind": "close", "mode": x["mode"], "entry": x["entry"], "entry_t": x["entry_t"], "price": px, "end": t + F.H1,
             "why": "확인불가" if last is None else "봉빠짐" if waiting else "거래종료"}]


def process_symbol(db, bc, sym: str, alive: bool, since: int, upto: int, now: int) -> dict:
    """한 종목의 순환을 잇는다. 하나라도 실패하면 예외 → 이 종목을 되돌리고 다음 회차에 같은 자리부터 다시."""
    out = {"opened": 0, "closed": 0, "seat": upto, "gap": False, "lines": []}
    legs = load_legs(db, sym)
    db.rollback()                                                           # 조회하는 동안 DB 연결을 붙들지 않는다
    held = legs[-1] if legs and legs[-1]["end"] is None else None
    if not alive and held is None:
        return out
    start = since - (F.N30 + 4) * F.H1
    if legs:
        start = min(start, legs[0]["signal_t"] - (F.N7 + 4) * F.H1)
    err = False
    try:
        bars, opens = fetch(bc, sym, start, now)
    except Exception:                                                       # noqa: BLE001
        if alive:
            raise
        bars, opens, err = [], {}, True                                     # 거래가 끝난 종목은 시세 조회가 거절된다
    if alive:
        if not bars or bars[-1]["t"] < upto:
            raise ValueError("마감 봉이 아직 없음")
        young = bars[0]["t"] > start + F.H1                                 # 달라고 한 때부터 봉이 없다 = 상장 첫 봉부터 받았다
        res = F.walk(bars, legs, since, upto, opens, young)
        ev = res["events"]
        if held and res["gap"] and not ev:
            ev = _forced_close(held, res["last"], True, upto)
        if res["gap"] and not ev or F.short_history(bars, since, upto, young):
            out["gap"], out["seat"] = True, since - F.H1                    # 자료가 비어 판정이 끝나지 않음 → 자리를 옮기지 않는다
        if res["dropped_at"] is not None:
            out["seat"] = min(out["seat"], res["dropped_at"] - F.H1)        # 진입 봉 시가가 아직 없음 → 그 신호부터 다시
    else:
        r = F.replay(held["mode"], held["entry"], held["entry_t"], bars, min(upto, bars[-1]["t"]) if bars else held["entry_t"] - F.H1)
        ev = [{"kind": "close", "mode": held["mode"], "entry": held["entry"], "entry_t": held["entry_t"], "price": r["price"], "end": r["end"], "why": r["why"]}] \
            if r["closed"] else _forced_close(held, r["last"], err or r["gap"], upto)
    if not ev:
        return out
    fund = {(e["entry_t"], e["end"]): funding_sum(bc.get_funding_rates(symbol=sym, start_time=e["entry_t"], end_time=e["end"] + 60_000, limit=1000), e["entry_t"], e["end"])
            for e in ev if e["kind"] == "close" and e["why"] != "확인불가"}   # 네트워크 조회는 DB 를 열기 전에 끝낸다
    out["opened"], out["closed"], out["lines"] = apply_events(db, sym, legs, ev, lambda a, b: fund[a, b])
    db.commit()
    return out


def run_tier_flip_once() -> dict:
    stat: dict = {"mode": None, "bar": None, "watch": 0, "first": [], "opened": 0, "closed": 0, "held": 0, "gap": [], "failed": [], "lost_bars": 0, "skipped": None}
    r, now = get_redis_client(), W._now_ms()

    def done(why=None):
        stat["skipped"] = why
        try:
            r.setex(LAST_KEY, 7 * 86_400, json.dumps({"at": now, **stat}))
        except Exception:                                                   # noqa: BLE001 — 표시용
            pass
        return stat
    upto = now // F.H1 * F.H1 - F.H1
    with SessionLocal() as db:
        stat["mode"] = mode = W._setting(db, S_MODE, "shadow").lower()
        if mode in ("off", "0", "false"):
            return done("off")
        if (now % D1) // 3_600_000 < QUIET_H:
            stat["skipped"] = "quiet"
            return stat
        try:
            seat = json.loads(r.get(BAR_KEY) or "{}")
            last, late = int(seat.get("last") or 0), {k: int(v) for k, v in (seat.get("sym") or {}).items()}
        except Exception as e:                                              # noqa: BLE001 — 읽지 못한 것을 「처음」으로 보면 밀린 봉을 잃는다
            return done(f"seat:{type(e).__name__}")
        if last >= upto and not late:
            stat["skipped"] = "done"
            return stat
        from app.integrations.binance.client import BinanceClient, get_ip_ban_remaining_sec
        if get_ip_ban_remaining_sec() > 0:
            return done("ip_ban")
        bc = BinanceClient(api_key="", api_secret="", is_testnet=False)     # 공개 시세만 — 키 없음
        held = _open_symbols(db)
        db.rollback()
        try:
            info, tick = bc.get_exchange_info() or {}, bc.get_24hr_ticker() or []
        except Exception as e:                                              # noqa: BLE001
            return done(f"universe:{type(e).__name__}")
        live = {s["symbol"] for s in info.get("symbols", [])
                if s.get("quoteAsset") == "USDT" and s.get("contractType") == "PERPETUAL" and s.get("status") == "TRADING" and is_coin(s)}
        if not live or not tick:
            return done("universe_empty")
        base = last if last > 0 else upto - F.H1                            # 첫 회차는 방금 마감된 봉부터
        floor = upto - CATCHUP * F.H1
        stat["lost_bars"] = max(0, (floor - base) // F.H1)
        day_key, miss = DAY_KEY + str(now // D1), 0
        days = _load(r, day_key)
        todo = candidates(tick, live, days)[1]
        turn = upto // F.H1 % len(todo) if todo else 0                      # 늘 같은 종목에서 막히지 않게 시작 자리를 돌린다
        for s in todo[turn:] + todo[:turn]:
            if get_ip_ban_remaining_sec() > 0 or miss >= 5:
                break
            try:
                if (d := day_range(bc.get_klines(symbol=s, interval="1d", limit=38))) is not None:
                    days[s] = d
            except Exception as e:                                          # noqa: BLE001
                miss += 1
                logger.warning("[Fix607] %s 일봉 실패: %s", s, type(e).__name__)
        r.setex(day_key, 2 * 86_400, json.dumps(days))
        watch, unknown = candidates(tick, live, days)
        stat["watch"], stat["first"] = len(watch), watch[:10]
        pend = {s: late.get(s, base) for s in unknown}                      # 아직 못 본 종목은 자리를 남겨 다음에 이어 본다
        failed = [f"일봉 {len(unknown)}종목"] if unknown else []
        lines: list[str] = []
        for sym in dict.fromkeys(sorted(held) + watch + sorted(s for s in late if s in live and s not in unknown)):
            seen, alive = max(late.get(sym, base), floor), sym in live
            try:
                if get_ip_ban_remaining_sec() > 0:
                    raise RuntimeError("ip_ban")
                res = process_symbol(db, bc, sym, alive, seen + F.H1, upto, now)
            except Exception as e:                                          # noqa: BLE001 — 한 종목 실패는 그 종목만 되돌린다
                db.rollback()
                pend[sym] = seen
                failed.append(sym)
                logger.warning("[Fix607] %s 처리 실패: %s", sym, type(e).__name__)
                continue
            if alive and res["seat"] < upto:
                pend[sym] = max(res["seat"], floor)
            stat["opened"] += res["opened"]
            stat["closed"] += res["closed"]
            stat["gap"] += [sym] if res["gap"] else []
            lines += res["lines"]
        stat["failed"], stat["held"], stat["bar"] = failed[:10], len(_open_symbols(db)), upto
        db.rollback()
        r.set(BAR_KEY, json.dumps({"last": upto, "sym": pend}))
        if stat["lost_bars"]:
            lines.append(f"⚠️ 멈춘 동안의 1시간봉 {stat['lost_bars']}개는 새 신호를 보지 못했습니다")
        if lines and W._setting(db, S_TG, "1").lower() not in ("0", "false", "off"):
            try:
                from app.services.notification_service import NotificationService
                NotificationService(db).send_system_alert(title="🔄 급등 SHORT → LONG 뒤집기 (가상 · 주문 없음)", body="\n".join(lines[:20]))
                db.commit()
            except Exception as e:                                          # noqa: BLE001
                db.rollback()
                logger.warning("[Fix607] 텔레그램 실패: %s", type(e).__name__)
    return done()
