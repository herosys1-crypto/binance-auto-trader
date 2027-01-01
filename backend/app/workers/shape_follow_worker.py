"""📐 Fix 609 크게 오른 코인의 차트 모양 2개 LONG — 가상매매 워커 (2027-01-01 사장님). 판정 = services/shape_follow.py(순수 함수).

🚫 주문 없음 — pump_flip_trades 가상 행(mode cs_sup · cs_tri)과 텔레그램만. 설정이 "on" 이어도 가상.
매시 1시간봉 마감 뒤. 볼 코인은 Fix 607 과 같은 거르개(7일 고가가 30일 저가의 3배)와 같은 일봉 저장소를 쓴다 → 무게가 거의 늘지 않는다.
UTC 0시대는 쉬고 1시대에 밀린 봉을 이어서 처리한다(진입가는 그 봉 시가라 같다). 못 받은 종목만 자리를 남겨 다음 회차에 이어 본다(최대 12시간).
설정: shape_follow_mode(기본 shadow · off = 새 거래도 청산 기록도 멈춤) · shape_follow_telegram(기본 1).
"""
from __future__ import annotations

import json
import logging
from datetime import timezone
from decimal import Decimal

from app.core.database import SessionLocal
from app.core.redis_client import get_redis_client
from app.services import shape_follow as F
from app.services.prepump_long import is_coin
from app.services.tier_flip import ok_price, short_history
from app.workers import pump_flip_worker as W
from app.workers.surge_follow_worker import _load, funding_sum
from app.workers.tier_flip_worker import CATCHUP, D1, DAY_KEY, QUIET_H, candidates, day_range, to_bars

logger = logging.getLogger(__name__)
S_MODE, S_TG = "shape_follow_mode", "shape_follow_telegram"
BAR_KEY, LAST_KEY = "shapef:bar", "shapef:last"
H1 = F.H1
GIVE_UP = 7 * 24 * H1       # 봉을 하나도 못 본 거래를 포기하기까지(보유가 끝난 뒤) — Claude가 정함


def load_last(db, sym: str) -> dict[str, dict]:
    """각 mode 의 마지막 거래. 값만 꺼내 두고 DB 연결은 놓는다."""
    from sqlalchemy import select
    from app.models.pump_flip_trade import PumpFlipTrade as Row
    ms = lambda v: None if v is None else int(round((v if v.tzinfo else v.replace(tzinfo=timezone.utc)).timestamp() * 1000))   # noqa: E731
    out = {}
    for mode in F.RULES:
        x = db.execute(select(Row.id, Row.entry_price, Row.entry_ts, Row.closed_at, Row.status).where(Row.mode == mode, Row.symbol == sym)
                       .order_by(Row.entry_ts.desc()).limit(1)).first()
        if x:
            out[mode] = {"id": x[0], "entry": float(x[1]), "entry_t": int(x[2]), "end": ms(x[3]) if x[4] == "CLOSED" else None}
    return out


def _open_symbols(db) -> set[str]:
    from sqlalchemy import select
    from app.models.pump_flip_trade import PumpFlipTrade as Row
    return set(db.scalars(select(Row.symbol).where(Row.mode.in_(list(F.RULES)), Row.status == "OPEN")))


def forced(last: dict, done: set, bars: list[dict], alive: bool, upto: int) -> list[dict]:
    """봉이 더 오지 않는 열린 거래를 마지막으로 본 종가로 닫는다(본 봉이 없으면 「확인불가」 — 수익률을 비워 성적에서 뺀다).
    거래가 끝난 종목 = 마지막 봉 뒤 하루 · 봉만 빠진 종목 = 보유가 끝나고 하루 · 본 봉이 없으면 = 보유가 끝나고 7일."""
    ev = []
    for mode, x in last.items():
        if x["end"] is not None or mode in done:
            continue
        z = x["entry_t"] + (F.RULES[mode].hold - 1) * H1
        b = max((b for b in bars if x["entry_t"] <= b["t"] <= z and ok_price(b)), key=lambda b: b["t"], default=None)
        t, px = (b["t"], b["c"]) if b else (x["entry_t"], x["entry"])
        if upto >= (z + GIVE_UP if b is None else (z if alive else min(z, t)) + F.N24 * H1):
            ev.append({"kind": "close", "mode": mode, "entry": x["entry"], "entry_t": x["entry_t"], "price": px, "end": t + H1,
                       "why": "확인불가" if b is None else "봉빠짐" if alive else "거래종료"})
    return ev


def apply_events(db, sym: str, last: dict, events: list[dict], funding) -> tuple[int, int, list[str]]:
    """사건을 행으로. 실패하면 예외 → 호출자가 이 종목만 되돌린다."""
    from app.models.pump_flip_trade import PumpFlipTrade as Row
    new: dict = {}
    n = [0, 0]
    lines: list[str] = []
    for e in events:
        key, g = (e["mode"], e["entry_t"]), F.RULES[e["mode"]]
        if e["kind"] == "open":
            new[key] = Row(mode=e["mode"], symbol=sym, side="LONG", signal_ts=e["signal_t"], entry_ts=e["entry_t"], entry_price=Decimal(str(e["entry"])),
                           sl_price=Decimal(0), tp_price=Decimal(0), status="OPEN", opened_at=W._dt(e["entry_t"]))      # 0 = 손절·익절 없음
            db.add(new[key])
            n[0] += 1
            lines.append(f"🟢 {sym} {g.name} 진입 {e['entry']:.6g} · {g.hold}시간 뒤 청산")
            continue
        row = new.get(key) or db.get(Row, last[e["mode"]]["id"])
        row.status, row.exit_price, row.exit_reason, row.closed_at = "CLOSED", Decimal(str(e["price"])), e["why"], W._dt(e["end"])
        n[1] += 1
        pct = None if e["why"] == "확인불가" else F.net_pct(e["entry"], e["price"], funding(e["entry_t"], e["end"]))
        if pct is None:
            lines.append(f"⚠️ {sym} {g.name} 시세를 확인할 수 없어 성적에서 뺍니다")
            continue
        row.roi_pct = Decimal(str(round(pct, 4)))
        lines.append(f"{'✅' if pct > 0 else '❌'} {sym} {g.name} {e['why']} {e['price']:.6g} · {pct:+.1f}%")
    db.flush()
    return n[0], n[1], lines


def process_symbol(db, bc, sym: str, listed_t: int | None, since: int, upto: int, now: int) -> dict:
    """한 종목. listed_t None = 거래가 끝난 종목(닫기만). 하나라도 실패하면 예외 → 이 종목만 되돌리고 같은 자리부터 다시."""
    out = {"opened": 0, "closed": 0, "seat": upto, "gap": False, "lines": []}
    last = load_last(db, sym)
    db.rollback()                                                           # 조회하는 동안 DB 연결을 붙들지 않는다
    alive = listed_t is not None
    if not alive and all(x["end"] is not None for x in last.values()):
        return out
    try:
        bars, opens = to_bars(bc.get_klines(symbol=sym, interval="1h", limit=1000) or [], now)
    except Exception:                                                       # noqa: BLE001
        if alive or not forced(last, set(), [], False, upto):               # 잠깐의 실패로 손실을 지우지 않는다 → 다음 회차에 다시
            raise
        bars, opens = [], {}                                                # 거래가 끝난 종목은 시세 조회가 거절된다
    if alive and (not bars or bars[-1]["t"] < upto):
        raise ValueError("마감 봉이 아직 없음")
    res = F.walk(bars, last, since, upto, opens, listed_t if alive else now)   # 거래가 끝난 종목은 새 신호를 내지 않는다
    ev = res["events"]
    ev += forced(last, {e["mode"] for e in ev if e["kind"] == "close"}, bars, alive, upto)
    if res["gap"] or alive and now - listed_t >= F.LISTED and short_history(bars, since, upto, False):
        out["gap"], out["seat"] = True, since - H1                          # 봉이 비어 판정이 끝나지 않음 → 채워질 때까지 자리를 옮기지 않는다(최대 12시간)
    if res["dropped_at"] is not None:
        out["seat"] = min(out["seat"], res["dropped_at"] - H1)                                # 진입 봉 시가가 아직 없음 → 그 신호부터 다시
    if not ev:
        return out
    fund, notes = {}, []
    for e in ev:                                                            # 네트워크 조회는 DB 를 열기 전에 끝낸다
        if e["kind"] == "open" or e["why"] == "확인불가":
            continue
        try:
            rows = bc.get_funding_rates(symbol=sym, start_time=e["entry_t"], end_time=e["end"] + 60_000, limit=1000)
        except Exception:                                                   # noqa: BLE001
            if alive or upto < e["entry_t"] + (F.RULES[e["mode"]].hold - 1) * H1 + GIVE_UP:
                raise
            rows = []                                                       # 폐지 종목의 펀딩비가 7일째 안 나온다 → 손실을 열어 두지 않고 펀딩 없이 닫는다
            notes.append(f"⚠️ {sym} 펀딩비를 확인할 수 없어 펀딩비 제외로 계산")
        fund[e["entry_t"], e["end"]] = funding_sum(rows, e["entry_t"], e["end"])
    out["opened"], out["closed"], out["lines"] = apply_events(db, sym, last, ev, lambda a, b: fund[a, b])
    out["lines"] += notes
    db.commit()
    return out


def run_shape_follow_once() -> dict:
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
        live = {s["symbol"]: int(s.get("onboardDate") or now) for s in info.get("symbols", [])
                if s.get("quoteAsset") == "USDT" and s.get("contractType") == "PERPETUAL" and s.get("status") == "TRADING" and is_coin(s)}
        if not live or not tick:
            return done("universe_empty")
        base = last if last > 0 else upto - H1                              # 첫 회차는 방금 마감된 봉부터
        floor = upto - CATCHUP * H1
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
                logger.warning("[Fix609] %s 일봉 실패: %s", s, type(e).__name__)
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
                res = process_symbol(db, bc, sym, live.get(sym), seen + H1, upto, now)
            except Exception as e:                                          # noqa: BLE001 — 한 종목 실패는 그 종목만 되돌린다
                db.rollback()
                pend[sym] = seen
                failed.append(sym)
                logger.warning("[Fix609] %s 처리 실패: %s", sym, type(e).__name__)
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
        if stat["lost_bars"]:
            lines.append(f"⚠️ 멈춘 동안의 1시간봉 {stat['lost_bars']}개는 새 신호를 보지 못했습니다")
        if lines and W._setting(db, S_TG, "1").lower() not in ("0", "false", "off"):
            try:
                from app.services.notification_service import NotificationService
                NotificationService(db).send_system_alert(title="📐 차트 모양 LONG (가상 · 주문 없음)", body="\n".join(lines[:20]))
                db.commit()
            except Exception as e:                                          # noqa: BLE001
                db.rollback()
                logger.warning("[Fix609] 텔레그램 실패: %s", type(e).__name__)
    return done()
