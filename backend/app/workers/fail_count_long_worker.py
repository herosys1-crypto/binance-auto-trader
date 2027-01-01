"""🔢 Fix 610 SHORT 실패를 세다가 셋째·넷째에 LONG — 가상매매 워커 (2027-01-01 사장님). 판정 = services/fail_count_long.py(순수 함수).

🚫 주문 없음 — pump_flip_trades 가상 행(fc_s 세기용 SHORT · fc_l3 · fc_l4)과 텔레그램만. 설정이 "on" 이어도 가상.
실패 횟수는 fc_s 행에서 매번 다시 센다(서버·레디스를 잃어도 이어진다). 켜기 전부터 오르던 코인은 켠 뒤 첫 신호부터 1번으로 센다.
운영 방식(매시 · UTC 0시대 쉼 · 못 받은 종목만 최대 12시간 다시 · 같은 거르개와 일봉 저장소)은 Fix 609 워커와 같다.
설정: fail_count_long_mode(기본 shadow · off = 새 거래도 청산 기록도 멈춤) · fail_count_long_telegram(기본 1 · LONG 만 알림).
"""
from __future__ import annotations

import json
import logging
from datetime import timezone
from decimal import Decimal

from app.core.database import SessionLocal
from app.core.redis_client import get_redis_client
from app.services import fail_count_long as F
from app.services.delisting import ending, leave
from app.services.prepump_long import is_coin
from app.services.tier_flip import ok_price, short_history
from app.workers import pump_flip_worker as W
from app.workers.surge_follow_worker import _load, funding_sum
from app.workers.tier_flip_worker import CATCHUP, D1, DAY_KEY, QUIET_H, candidates, day_range, to_bars

logger = logging.getLogger(__name__)
S_MODE, S_TG = "fail_count_long_mode", "fail_count_long_telegram"
BAR_KEY, LAST_KEY = "failc:bar", "failc:last"
H1 = F.H1
GIVE_UP = 7 * 24 * H1       # 봉을 하나도 못 본 거래를 포기하기까지(보유가 끝난 뒤) — Claude가 정함
BACK = 40                   # 세려고 읽는 지난 탐색 행 수. 4번째 이상은 모두 「세기만」이라 넉넉하다


def load_rows(db, sym: str) -> tuple[list[dict], list[dict]]:
    """(지난 탐색 SHORT 시간순, 열린 LONG). 값만 꺼내 두고 DB 연결은 놓는다."""
    from sqlalchemy import select
    from app.models.pump_flip_trade import PumpFlipTrade as Row
    ms = lambda v: None if v is None else int(round((v if v.tzinfo else v.replace(tzinfo=timezone.utc)).timestamp() * 1000))   # noqa: E731
    cut = lambda x: {"id": x.id, "mode": x.mode, "entry": float(x.entry_price), "entry_t": int(x.entry_ts), "top": float(x.hi7 or 0),   # noqa: E731
                     "end": ms(x.closed_at) if x.status == "CLOSED" else None, "why": x.exit_reason}
    sc = db.scalars(select(Row).where(Row.mode == F.SCOUT, Row.symbol == sym).order_by(Row.entry_ts.desc()).limit(BACK))
    lo = db.scalars(select(Row).where(Row.mode.in_(list(F.LONGS.values())), Row.symbol == sym, Row.status == "OPEN").order_by(Row.entry_ts))
    return [cut(x) for x in sc][::-1], [cut(x) for x in lo]


NO_SCORE = ("확인불가", "봉빠짐")


def _open_symbols(db) -> set[str]:
    from sqlalchemy import select
    from app.models.pump_flip_trade import PumpFlipTrade as Row
    return set(db.scalars(select(Row.symbol).where(Row.mode.in_(list(F.LEGS)), Row.status == "OPEN")))


def forced(rows: list[dict], done: set, bars: list[dict], alive: bool, upto: int) -> list[dict]:
    """봉이 더 오지 않는 열린 거래를 마지막으로 본 종가로 닫는다(본 봉이 없으면 「확인불가」 · 사이에 빈 봉이 있으면 「봉빠짐」 — 그 사이 손절됐을 수 있어 둘 다 수익률을 비워 성적에서 뺀다).
    거래가 끝난 종목 = 마지막 봉 뒤 하루 · 봉만 빠진 종목 = 보유가 끝나고 하루 · 본 봉이 없으면 = 보유가 끝나고 7일."""
    ev = []
    for x in rows:
        if (x["mode"], x["entry_t"]) in done:
            continue
        z = x["entry_t"] + (F.LEGS[x["mode"]].hold - 1) * H1
        b = max((b for b in bars if x["entry_t"] <= b["t"] <= z and ok_price(b)), key=lambda b: b["t"], default=None)
        t, px = (b["t"], b["c"]) if b else (x["entry_t"], x["entry"])
        whole = sum(x["entry_t"] <= q["t"] <= t and ok_price(q) for q in bars) == (t - x["entry_t"]) // H1 + 1
        if upto >= (z + GIVE_UP if b is None else (z if alive else min(z, t)) + F.N24 * H1):
            ev.append({"kind": "close", "mode": x["mode"], "entry": x["entry"], "entry_t": x["entry_t"], "price": px, "end": t + H1,
                       "why": "확인불가" if b is None else "거래종료" if whole and not alive else "봉빠짐"})
    return ev


def apply_events(db, sym: str, ids: dict, events: list[dict], funding) -> tuple[int, int, list[str]]:
    """사건을 행으로. 실패하면 예외 → 호출자가 이 종목만 되돌린다. 알림은 LONG 만."""
    from app.models.pump_flip_trade import PumpFlipTrade as Row
    from app.services.tier_flip import levels
    new: dict = {}
    n = [0, 0]
    lines: list[str] = []
    for e in events:
        key, g = (e["mode"], e["entry_t"]), F.LEGS[e["mode"]]
        say = lines.append if g.side > 0 else (lambda _: None)
        if e["kind"] == "open":
            stop, take = levels(g, e["entry"])
            new[key] = Row(mode=e["mode"], symbol=sym, side="LONG" if g.side > 0 else "SHORT", signal_ts=e["signal_t"], entry_ts=e["entry_t"],
                           entry_price=Decimal(str(e["entry"])), sl_price=Decimal(str(round(stop, 10))), tp_price=Decimal(str(round(take, 10))),
                           hi7=None if e["top"] is None else Decimal(str(e["top"])), status="OPEN", opened_at=W._dt(e["entry_t"]))
            db.add(new[key])
            n[0] += 1
            say(f"🟢 {sym} {g.name} 진입 {e['entry']:.6g} · 손절 {stop:.6g} · 익절 {take:.6g}")
            continue
        row = new.get(key) or db.get(Row, ids[key])
        row.status, row.exit_price, row.exit_reason, row.closed_at = "CLOSED", Decimal(str(e["price"])), e["why"], W._dt(e["end"])
        n[1] += 1
        pct = None if e["why"] in NO_SCORE else F.net_pct(e["mode"], e["entry"], e["price"], funding(e["entry_t"], e["end"]))
        if pct is None:
            say(f"⚠️ {sym} {g.name} 시세를 확인할 수 없어 성적에서 뺍니다")
            continue
        row.roi_pct = Decimal(str(round(pct, 4)))
        say(f"{'✅' if pct > 0 else '❌'} {sym} {g.name} {e['why']} {e['price']:.6g} · {pct:+.1f}%")
    db.flush()
    return n[0], n[1], lines


def process_symbol(db, bc, sym: str, listed_t: int | None, since: int, upto: int, now: int, stop: bool = False) -> dict:
    """한 종목. listed_t None = 거래가 끝난 종목(닫기만) · stop = 상장폐지 예정(새로 열지 않고 LONG 은 지금 나온다, Fix 612). 하나라도 실패하면 예외 → 이 종목만 되돌리고 같은 자리부터 다시."""
    out = {"opened": 0, "closed": 0, "seat": upto, "gap": False, "lines": []}
    scouts, longs = load_rows(db, sym)
    db.rollback()                                                           # 조회하는 동안 DB 연결을 붙들지 않는다
    held = [x for x in scouts if x["end"] is None] + longs
    alive = listed_t is not None
    if (stop or not alive) and not held:
        return out
    try:
        bars, opens = to_bars(bc.get_klines(symbol=sym, interval="1h", limit=1000) or [], now)
    except Exception:                                                       # noqa: BLE001
        if alive or not forced(held, set(), [], False, upto):               # 잠깐의 실패로 손실을 지우지 않는다 → 다음 회차에 다시
            raise
        bars, opens = [], {}                                                # 거래가 끝난 종목은 시세 조회가 거절된다
    if alive and (not bars or bars[-1]["t"] < upto):
        raise ValueError("마감 봉이 아직 없음")
    young = alive and bool(bars) and bars[0]["t"] - listed_t < D1           # 받은 첫 봉이 상장 첫날이면 30일이 안 돼도 본다
    res = F.walk(bars, scouts, longs, since if alive and not stop else upto + H1, upto, opens, young)   # 거래가 끝난 종목은 새 신호를 내지 않는다
    ev = res["events"]
    if stop:
        ev, out_now = leave(held, ev, bars, upto)
        ev += [e for e in out_now if e["mode"] != F.SCOUT]
    ev += forced(held, {(e["mode"], e["entry_t"]) for e in ev if e["kind"] == "close"}, bars, alive, upto)
    if res["gap"] or alive and not stop and short_history(bars, since, upto, young):
        out["gap"], out["seat"] = True, since - H1                          # 봉이 비어 판정이 끝나지 않음 → 채워질 때까지 자리를 옮기지 않는다(최대 12시간)
    if res["dropped_at"] is not None:
        out["seat"] = min(out["seat"], res["dropped_at"] - H1)              # 진입 봉 시가가 아직 없음 → 그 봉부터 다시
    if not ev:
        return out
    fund, notes = {}, []
    for e in ev:                                                            # 네트워크 조회는 DB 를 열기 전에 끝낸다
        if e["kind"] == "open" or e["why"] in NO_SCORE:
            continue
        try:
            rows = bc.get_funding_rates(symbol=sym, start_time=e["entry_t"], end_time=e["end"] + 60_000, limit=1000)
        except Exception:                                                   # noqa: BLE001
            if alive or upto < e["entry_t"] + (F.LEGS[e["mode"]].hold - 1) * H1 + GIVE_UP:
                raise
            rows = []                                                       # 폐지 종목의 펀딩비가 7일째 안 나온다 → 손실을 열어 두지 않고 펀딩 없이 닫는다
            notes.append(f"⚠️ {sym} 펀딩비를 확인할 수 없어 펀딩비 제외로 계산")
        fund[e["entry_t"], e["end"]] = funding_sum(rows, e["entry_t"], e["end"])
    out["opened"], out["closed"], out["lines"] = apply_events(db, sym, {(x["mode"], x["entry_t"]): x["id"] for x in held}, ev, lambda a, b: fund[a, b])
    out["lines"] += notes
    db.commit()
    return out


def run_fail_count_long_once() -> dict:
    stat: dict = {"mode": None, "bar": None, "watch": 0, "first": [], "opened": 0, "closed": 0, "held": 0, "gap": [], "failed": [], "lost_bars": 0, "skipped": None}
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
        from sqlalchemy import select
        from app.integrations.binance.client import BinanceClient, get_ip_ban_remaining_sec
        from app.models.pump_flip_trade import PumpFlipTrade as Row
        if get_ip_ban_remaining_sec() > 0:
            return done("ip_ban")
        bc = BinanceClient(api_key="", api_secret="", is_testnet=False)     # 공개 시세만 — 키 없음
        held = _open_symbols(db)
        db.rollback()
        try:
            info, tick = bc.get_exchange_info() or {}, bc.get_24hr_ticker() or []
        except Exception as e:                                              # noqa: BLE001
            return done(f"universe:{type(e).__name__}")
        live = {s["symbol"]: int(s.get("onboardDate") or now) for s in info.get("symbols", [])
                if s.get("quoteAsset") == "USDT" and s.get("contractType") == "PERPETUAL" and s.get("status") == "TRADING" and is_coin(s)}
        if not live or not tick:
            return done("universe_empty")
        gone = ending(info, now)
        stat["ending"] = sorted(gone)[:10]
        floor = upto - CATCHUP * H1
        known = last > 0 or db.scalar(select(Row.id).where(Row.mode.in_(list(F.LEGS))).limit(1)) is None
        db.rollback()
        base = last if last > 0 else upto - H1 if known else floor          # 첫 회차는 방금 마감된 봉부터 · 처리 위치를 잃었으면 12시간을 되돌아본다
        stat["lost_bars"] = max(0, (floor - base) // H1)
        day_key, miss = DAY_KEY + str(now // D1), 0
        days = _load(r, day_key)
        todo = candidates(tick, set(live), days)[1]
        turn = upto // H1 % len(todo) if todo else 0                        # 늘 같은 종목에서 막히지 않게 시작 자리를 돌린다
        for s in todo[turn:] + todo[:turn]:
            if get_ip_ban_remaining_sec() > 0 or miss >= 5:
                break
            try:
                if (d := day_range(bc.get_klines(symbol=s, interval="1d", limit=38))) is not None:
                    days[s] = d
            except Exception as e:                                          # noqa: BLE001
                miss += 1
                logger.warning("[Fix610] %s 일봉 실패: %s", s, type(e).__name__)
        if todo:
            r.setex(day_key, 2 * 86_400, json.dumps(days))
        watch, unknown = candidates(tick, set(live), days)
        stat["watch"], stat["first"] = len(watch), watch[:10]
        pend = {s: late.get(s, base) for s in unknown}                      # 아직 못 본 종목은 자리를 남겨 다음에 이어 본다
        failed = [f"일봉 {len(unknown)}종목"] if unknown else []
        lines: list[str] = []
        for sym in dict.fromkeys(sorted(held) + watch + sorted(s for s in late if s in live and s not in unknown)):
            seen = max(late.get(sym, base), floor)
            try:
                if get_ip_ban_remaining_sec() > 0:
                    raise RuntimeError("ip_ban")
                res = process_symbol(db, bc, sym, live.get(sym), seen + H1, upto, now, sym in gone)
            except Exception as e:                                          # noqa: BLE001 — 한 종목 실패는 그 종목만 되돌린다
                db.rollback()
                pend[sym] = seen
                failed.append(sym)
                logger.warning("[Fix610] %s 처리 실패: %s", sym, type(e).__name__)
                continue
            pend.pop(sym, None)                                             # 일봉은 못 받았어도 이 종목은 방금 다 보았다
            if sym in live and res["seat"] < upto:
                pend[sym] = max(res["seat"], floor)
            stat["opened"] += res["opened"]
            stat["closed"] += res["closed"]
            stat["gap"] += [sym] if res["gap"] else []
            lines += res["lines"]
        stat["failed"], stat["held"], stat["bar"] = failed[:10], len(_open_symbols(db)), upto
        db.rollback()
        r.set(BAR_KEY, json.dumps({"last": upto, "sym": pend}))
        if not known:
            lines.append("⚠️ 처리 위치 기록이 지워져 최근 12시간만 다시 보았습니다 — 그 전 신호는 빠졌을 수 있습니다")
        if stat["lost_bars"]:
            lines.append(f"⚠️ 멈춘 동안의 1시간봉 {stat['lost_bars']}개는 새 신호를 보지 못했습니다")
        if lines and W._setting(db, S_TG, "1").lower() not in ("0", "false", "off"):
            try:
                from app.services.notification_service import NotificationService
                NotificationService(db).send_system_alert(title="🔢 3·4번째 LONG (가상 · 주문 없음)", body="\n".join(lines[:20]))
                db.commit()
            except Exception as e:                                          # noqa: BLE001
                db.rollback()
                logger.warning("[Fix610] 텔레그램 실패: %s", type(e).__name__)
    return done()
