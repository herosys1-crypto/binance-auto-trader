"""🫴 Fix 611 1배·손절 없음 LONG — 가상매매 워커 (2027-01-02 사장님). 판정 = services/hold_long.py(순수 함수).

🚫 주문 없음 — pump_flip_trades 가상 행(ss_l1x · fc_l3n · fc_l4n · 사다리 ss_l1l · fc_l3l · fc_l4l)과 텔레그램만. 설정이 "on" 이어도 가상.
fc_l3n · fc_l4n 은 Fix 610 이 남긴 fc_l3 · fc_l4 행의 진입가·시각을 따라 연다(Fix 610 을 끄면 새로 열리지 않는다).
매시 마감된 1시간봉으로 판정 · UTC 0시대는 쉬고 다음 회차가 이어 본다 · 못 받은 종목만 최대 12시간 다시 · 한 종목 = 한 DB 묶음(실패하면 그 종목만 되돌린다).
손절이 없어 sl_price 는 0 으로 적는다. 사다리 한 순환 = 한 행: entry_price = 첫 진입가, hi7 = 채운 단계 수, tp_price = 지금 평균가의 익절선, roi_pct = 준비금 10,000 USDT 에 대한 %. 설정: hold_long_mode(기본 shadow · off = 새 거래도 청산 기록도 멈춤) · hold_long_telegram(기본 1).
"""
from __future__ import annotations

import json
import logging
from datetime import timezone
from decimal import Decimal

from app.core.database import SessionLocal
from app.core.redis_client import get_redis_client
from app.services import hold_long as F
from app.services.delisting import ending, leave
from app.services.prepump_long import is_coin
from app.services.tier_flip import ok_price, short_history
from app.workers import pump_flip_worker as W
from app.workers.surge_follow_worker import funding_sum
from app.workers.tier_flip_worker import CATCHUP, PRE_QV, QUIET_H, _num, to_bars

logger = logging.getLogger(__name__)
S_MODE, S_TG = "hold_long_mode", "hold_long_telegram"
BAR_KEY, LAST_KEY = "holdl:bar", "holdl:last"
H1, D1 = F.H1, 24 * F.H1
PRE_RISE = 1.25             # 24시간 고가/저가가 이보다 작으면 봉을 받지 않는다(판정은 +30%)
PRE_LATE = 1.10             # 밀린 봉을 볼 때는 오른 시각이 24시간 창을 벗어났을 수 있어 넓게 받는다
SRC_LATE = 24 * H1          # Fix 610 이 늦게 적은 진입도 이만큼은 따라간다
GIVE_UP = 7 * D1            # 봉을 하나도 못 본 거래를 포기하기까지(보유가 끝난 뒤)
NO_SCORE = ("확인불가", "봉빠짐")


def watch_list(tickers: list, live: set, rise: float = PRE_RISE) -> list[str]:
    """지금 24시간 흔들림과 거래대금이 급등 초입일 수 있는 코인."""
    out = []
    for t in tickers or []:
        hi, lo, qv = _num(t.get("highPrice")), _num(t.get("lowPrice")), _num(t.get("quoteVolume"))
        if t.get("symbol") in live and hi and lo and (qv or 0) >= PRE_QV and hi >= rise * lo:
            out.append(t["symbol"])
    return sorted(out)


def load_rows(db, sym: str, upto: int) -> tuple[list[dict], dict[str, int], list[dict]]:
    """(열린 거래, 방식별 마지막 종료 시각, 따라 열 Fix 610 거래)."""
    from sqlalchemy import select
    from app.models.pump_flip_trade import PumpFlipTrade as Row
    ms = lambda v: int(round((v if v.tzinfo else v.replace(tzinfo=timezone.utc)).timestamp() * 1000))   # noqa: E731
    held, ends = [], {}
    for m in F.LEGS:
        x = db.scalars(select(Row).where(Row.mode == m, Row.symbol == sym).order_by(Row.entry_ts.desc()).limit(1)).first()
        if x is not None and x.status == "OPEN":
            held.append({"id": x.id, "mode": m, "entry": float(x.entry_price), "entry_t": int(x.entry_ts), "steps": int(x.hi7 or 1)})
        elif x is not None and x.closed_at is not None:
            ends[m] = ms(x.closed_at)
    src = [{"mode": x.mode, "entry": float(x.entry_price), "entry_t": int(x.entry_ts)}
           for x in db.scalars(select(Row).where(Row.mode.in_(list(F.COPY)), Row.symbol == sym, Row.entry_ts >= upto - SRC_LATE, Row.entry_ts <= upto + H1).order_by(Row.entry_ts))]
    return held, ends, src


def _open_symbols(db) -> set[str]:
    from sqlalchemy import select
    from app.models.pump_flip_trade import PumpFlipTrade as Row
    return set(db.scalars(select(Row.symbol).where(Row.mode.in_(list(F.LEGS)), Row.status == "OPEN")))


def _sources(db, upto: int) -> list[list]:
    """따라갈 Fix 610 거래 [[종목, 방식, 진입 시각]]."""
    from sqlalchemy import select
    from app.models.pump_flip_trade import PumpFlipTrade as Row
    return sorted([a, b, int(c)] for a, b, c in db.execute(select(Row.symbol, Row.mode, Row.entry_ts).where(Row.mode.in_(list(F.COPY)), Row.entry_ts >= upto - SRC_LATE, Row.entry_ts <= upto + H1)))


def _never_ran(db) -> bool:
    from sqlalchemy import select
    from app.models.pump_flip_trade import PumpFlipTrade as Row
    return db.scalar(select(Row.id).where(Row.mode.in_(list(F.LEGS))).limit(1)) is None


def forced(held: list[dict], done: set, bars: list[dict], alive: bool, upto: int) -> list[dict]:
    """봉이 더 오지 않는 열린 거래를 마지막으로 본 종가로 닫는다. 본 봉이 없거나 사이가 비었으면 수익률을 비워 성적에서 뺀다.
    거래가 끝난 종목 = 마지막 봉 뒤 하루 · 봉만 빠진 종목 = 보유가 끝나고 하루 · 본 봉이 없으면 = 보유가 끝나고 7일."""
    ev = []
    for x in held:
        if (x["mode"], x["entry_t"]) in done:
            continue
        z = x["entry_t"] + (F.LEGS[x["mode"]].hold - 1) * H1
        seen = [b for b in bars if x["entry_t"] <= b["t"] <= z and ok_price(b)]
        t, px = (seen[-1]["t"], seen[-1]["c"]) if seen else (x["entry_t"], x["entry"])
        if upto >= (z + GIVE_UP if not seen else (z if alive else min(z, t)) + D1):
            whole = len(seen) == (t - x["entry_t"]) // H1 + 1
            g = F.LEGS[x["mode"]]
            fills = F.climb(g, x["entry"], x["entry_t"], bars, t)["fills"] if isinstance(g, F.Ladder) else None
            ev.append({"kind": "close", "mode": x["mode"], "entry": x["entry"], "entry_t": x["entry_t"], "price": px, "end": t + H1, "fills": fills,
                       "why": "확인불가" if not seen else "거래종료" if whole and not alive else "봉빠짐"})
    return ev


def apply_events(db, sym: str, ids: dict, events: list[dict], funding) -> tuple[int, int, list[str]]:
    """사건을 행으로. 실패하면 예외 → 호출자가 이 종목만 되돌린다."""
    from app.models.pump_flip_trade import PumpFlipTrade as Row
    new: dict = {}
    n = [0, 0]
    lines: list[str] = []
    for e in events:
        key, g = (e["mode"], e["entry_t"]), F.LEGS[e["mode"]]
        if e["kind"] == "open":
            take, steps = e["entry"] * (1 + g.tp), isinstance(g, F.Ladder)
            new[key] = Row(mode=e["mode"], symbol=sym, side="LONG", signal_ts=e["signal_t"], entry_ts=e["entry_t"], entry_price=Decimal(str(e["entry"])),
                           sl_price=Decimal(0), tp_price=Decimal(str(round(take, 10))), hi7=Decimal(1) if steps else None, status="OPEN", opened_at=W._dt(e["entry_t"]))
            db.add(new[key])
            n[0] += 1
            lines.append(f"🟢 {sym} {g.name} 1배 {'1단계 1,000 USDT ' if steps else ''}진입 {e['entry']:.6g} · 손절 없음 · 익절 {take:.6g} · 30일째 정리")
            continue
        row = new.get(key) or db.get(Row, ids[key])
        if e["kind"] == "add":
            take = e["avg"] * (1 + g.tp)
            row.hi7, row.tp_price = Decimal(e["step"]), Decimal(str(round(take, 10)))
            lines.append(f"➕ {sym} {g.name} {e['step']}단계 {e['usdt']:,.0f} USDT · {e['price']:.6g} · 평균 {e['avg']:.6g} · 익절 {take:.6g}")
            continue
        row.status, row.exit_price, row.exit_reason, row.closed_at = "CLOSED", Decimal(str(e["price"])), e["why"], W._dt(e["end"])
        n[1] += 1
        won = ""
        if e["why"] in NO_SCORE:
            pct = None
        elif e["fills"]:
            got = F.ladder_pct(e["fills"], e["price"], lambda t, end=e["end"]: funding(t, end))
            pct, won = (None, "") if got is None else (got[1], f" ({got[0]:+,.0f} USDT · {len(e['fills'])}단계까지)")
        else:
            pct = F.net_pct(e["mode"], e["entry"], e["price"], funding(e["entry_t"], e["end"]))
        if pct is None:
            lines.append(f"⚠️ {sym} {g.name} 시세를 확인할 수 없어 성적에서 뺍니다")
            continue
        row.roi_pct = Decimal(str(round(pct, 4)))
        lines.append(f"{'✅' if pct > 0 else '❌'} {sym} {g.name} {e['why']} {e['price']:.6g} · {pct:+.1f}%{won}")
    db.flush()
    return n[0], n[1], lines


def process_symbol(db, bc, sym: str, alive: bool, since: int, upto: int, now: int, btc: dict, stop: bool = False) -> dict:
    """한 종목. alive=False = 거래가 끝난 종목(닫기만) · stop = 상장폐지 예정(새로 사지 않고 지금 나온다, Fix 612). 하나라도 실패하면 예외 → 이 종목만 되돌리고 같은 자리부터 다시."""
    out = {"opened": 0, "closed": 0, "seat": upto, "gap": False, "lines": []}
    held, ends, src = load_rows(db, sym, upto)
    db.rollback()                                                           # 조회하는 동안 DB 연결을 붙들지 않는다
    if (stop or not alive) and not held:
        return out
    try:
        old = held and min(x["entry_t"] for x in held) < upto - 980 * H1       # 오래 멈췄다 돌아왔으면 진입 봉까지 길게 받는다
        bars, opens = to_bars(bc.get_klines(symbol=sym, interval="1h", limit=1500 if old else 1000) or [], now)
    except Exception:                                                       # noqa: BLE001
        if alive or not forced(held, set(), [], False, upto):               # 잠깐의 실패로 손실을 지우지 않는다 → 다음 회차에 다시
            raise
        bars, opens = [], {}                                                # 거래가 끝난 종목은 시세 조회가 거절된다
    if alive and (not bars or bars[-1]["t"] < upto):
        raise ValueError("마감 봉이 아직 없음")
    res = F.walk(bars, held, ends, src if alive and not stop else [], since if alive and not stop else upto + H1, upto, opens, btc)
    ev = res["events"]
    if stop:
        ev, out_now = leave(held, ev, bars, upto)
        for e in out_now:
            e["fills"] = F.climb(g, e["entry"], e["entry_t"], bars, upto)["fills"] if isinstance(g := F.LEGS[e["mode"]], F.Ladder) else None
        ev += out_now
    ev += forced(held, {(e["mode"], e["entry_t"]) for e in ev if e["kind"] == "close"}, bars, alive, upto)
    if alive and (res["gap"] or not stop and short_history(bars, since - H1, upto, True)):
        out["gap"], out["seat"] = True, since - H1                          # 열린 거래나 신호에 필요한 봉이 비었다 → 채워질 때까지 자리를 옮기지 않는다(최대 12시간)
    if alive and res["dropped_at"] is not None:
        out["seat"] = min(out["seat"], res["dropped_at"] - H1)                                # 진입 시가가 아직 없음 → 그 봉부터 다시(최대 12시간)
    if not ev:
        return out
    fund, notes = {}, []
    for e in ev:                                                            # 네트워크 조회는 DB 를 열기 전에 끝낸다
        if e["kind"] != "close" or e["why"] in NO_SCORE:
            continue
        try:
            rows = bc.get_funding_rates(symbol=sym, start_time=e["entry_t"], end_time=e["end"] + 60_000, limit=1000)
        except Exception:                                                   # noqa: BLE001
            if alive or upto < e["entry_t"] + (F.LEGS[e["mode"]].hold - 1) * H1 + GIVE_UP:
                raise
            rows = []                                                       # 폐지 종목의 펀딩비가 끝내 안 나온다 → 손실을 열어 두지 않고 펀딩 없이 닫는다
            notes.append(f"⚠️ {sym} 펀딩비를 확인할 수 없어 펀딩비 제외로 계산")
        for t in {e["entry_t"], *(x[0] for x in e["fills"] or ())}:
            fund[t, e["end"]] = funding_sum(rows, t, e["end"])
    out["opened"], out["closed"], out["lines"] = apply_events(db, sym, {(x["mode"], x["entry_t"]): x["id"] for x in held}, ev, lambda a, b: fund[a, b])
    out["lines"] += notes
    db.commit()
    return out


def run_hold_long_once() -> dict:
    stat: dict = {"mode": None, "bar": None, "watch": 0, "first": [], "opened": 0, "closed": 0, "held": 0, "gap": [], "failed": [], "lost_bars": 0, "btc_up": None, "skipped": None}
    r, now = get_redis_client(), W._now_ms()

    def done(why=None):
        stat["skipped"] = why
        try:
            r.setex(LAST_KEY, 7 * 86_400, json.dumps({"at": now, **stat}))
        except Exception:                                                   # noqa: BLE001 — 표시용
            pass
        return stat
    upto = now // H1 * H1 - H1
    with SessionLocal() as db:
        stat["mode"] = mode = W._setting(db, S_MODE, "shadow").lower()
        if mode in ("off", "0", "false"):
            return done("off")
        if (now % D1) // H1 < QUIET_H:
            stat["skipped"] = "quiet"
            return stat
        try:
            seat = json.loads(r.get(BAR_KEY) or "{}")
            last, late = int(seat.get("last") or 0), {k: int(v) for k, v in (seat.get("sym") or {}).items()}
        except Exception as e:                                              # noqa: BLE001 — 읽지 못한 것을 「처음」으로 보면 밀린 봉을 잃는다
            return done(f"seat:{type(e).__name__}")
        held, copied = _open_symbols(db), _sources(db, upto)
        follow, fresh = {x[0] for x in copied}, last == 0 and _never_ran(db)
        db.rollback()
        if last >= upto and not late and seat.get("follow") == copied:      # Fix 610 이 그 사이 새로 적은 종목이 있으면 다시 본다
            stat["skipped"] = "done"
            return stat
        from app.integrations.binance.client import BinanceClient, get_ip_ban_remaining_sec
        if get_ip_ban_remaining_sec() > 0:
            return done("ip_ban")
        bc = BinanceClient(api_key="", api_secret="", is_testnet=False)     # 공개 시세만 — 키 없음
        try:
            info, tick = bc.get_exchange_info() or {}, bc.get_24hr_ticker() or []
        except Exception as e:                                              # noqa: BLE001
            return done(f"universe:{type(e).__name__}")
        live = {s["symbol"] for s in info.get("symbols", [])
                if s.get("quoteAsset") == "USDT" and s.get("contractType") == "PERPETUAL" and s.get("status") == "TRADING" and is_coin(s)}
        if not live or not tick:
            return done("universe_empty")
        gone = ending(info, now)
        stat["ending"] = sorted(gone)[:10]
        try:
            btc = F.btc_up(to_bars(bc.get_klines(symbol="BTCUSDT", interval="1h", limit=1000) or [], now)[0], upto)
        except Exception as e:                                              # noqa: BLE001 — 급등 초입 새 진입만 기다린다(그 신호의 자리를 남긴다) · 청산과 따라 열기는 계속
            btc = {}
            logger.warning("[Fix611] 비트코인 봉 실패: %s", type(e).__name__)
        floor = upto - CATCHUP * H1
        base = last if last > 0 else upto - H1 if fresh else floor          # 첫 회차는 방금 마감된 봉부터 · 처리 위치를 잃었으면 12시간을 되돌아본다
        stat["btc_up"], stat["lost_bars"] = btc.get(upto), max(0, (floor - base) // H1)
        watch = [s for s in watch_list(tick, live, PRE_RISE if base >= upto - H1 else PRE_LATE) if s != "BTCUSDT"]
        stat["watch"], stat["first"] = len(watch), watch[:10]
        pend: dict[str, int] = {}
        failed, lines = [], []
        for sym in dict.fromkeys(sorted(held | (follow & live)) + watch + sorted(s for s in late if s in live)):
            seen = max(late.get(sym, base), floor)
            try:
                if get_ip_ban_remaining_sec() > 0:
                    raise RuntimeError("ip_ban")
                res = process_symbol(db, bc, sym, sym in live, seen + H1, upto, now, btc, sym in gone)
            except Exception as e:                                          # noqa: BLE001 — 한 종목 실패는 그 종목만 되돌린다
                db.rollback()
                pend[sym] = seen
                failed.append(sym)
                logger.warning("[Fix611] %s 처리 실패: %s", sym, type(e).__name__)
                continue
            if sym in live and res["seat"] < upto:
                pend[sym] = max(res["seat"], floor)
            stat["opened"] += res["opened"]
            stat["closed"] += res["closed"]
            stat["gap"] += [sym] if res["gap"] else []
            lines += res["lines"]
        stat["failed"], stat["held"], stat["bar"] = failed[:10], len(_open_symbols(db)), upto
        db.rollback()
        r.set(BAR_KEY, json.dumps({"last": upto, "sym": pend, "follow": copied}))
        if last == 0 and not fresh:
            lines.append("⚠️ 처리 위치 기록이 지워져 최근 12시간만 다시 보았습니다 — 그 전 신호는 빠졌을 수 있습니다")
        if stat["lost_bars"]:
            lines.append(f"⚠️ 멈춘 동안의 1시간봉 {stat['lost_bars']}개는 새 신호를 보지 못했습니다")
        if lines and W._setting(db, S_TG, "1").lower() not in ("0", "false", "off"):
            try:
                from app.services.notification_service import NotificationService
                NotificationService(db).send_system_alert(title="🫴 1배·손절 없음 LONG (가상 · 주문 없음)", body="\n".join(lines[:20]))
                db.commit()
            except Exception as e:                                          # noqa: BLE001
                db.rollback()
                logger.warning("[Fix611] 텔레그램 실패: %s", type(e).__name__)
    return done()
