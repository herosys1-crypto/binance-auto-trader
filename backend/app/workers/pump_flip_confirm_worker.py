"""🧪 Fix 543 급등 정점 SHORT 「내려온 것을 확인하고 진입」 그림자 워커 — 주문 없음 (판정 = app/services/pump_flip_confirm.py).

매시 2분·13분: 1차 그림자 행(shadow = 4H · shadow4x = 4H 완화, SHORT)마다 열한 갈래를 pump_flip_trades 에 가상 행으로 남긴다.
  mode cfm4h00·03·10·i4·s6·n1 / cfm4x… 같음 (s6·n1 = 1배 · Fix 546 · g1 = 가격 조건 없는 1배 · Fix 547 · g2·h2 = 2배+확장 · g3·h3 = 1배+확장 · Fix 548 · g4·h4 = 그 자리보다 3% 오른 곳 지정가 · 2배 · 확장 없음 · Fix 555) · signal_ts = 1차 것 그대로(짝 비교 열쇠) · 손절가는 행에 박아 두고 그 값만 쓴다.
  1차가 이미 손절로 닫혔어도 확인은 계속 기다린다 — 이것이 지금 로직과의 차이다.
  기다리다 끝난 갈래는 닫힌 행(미진입 · roi 없음)으로 남긴다 → 판정 때 「안 들어감」과 「못 봄」이 섞이지 않는다.
  열린 행은 매번 진입부터 다시 재생한다(상태 저장 없음 → 멈췄다 살아나도 같은 답).
🚫 실주문·인스턴스 코드를 import 하지 않고 1차 행은 읽기만 한다. (4H g2·h2 갈래의 실주문은 따로 = pump_flip_i4_live_worker · Fix 544~548)
설정: pumpflip_confirm_mode (기본 shadow · off = 끔 · on 이어도 그림자) · pumpflip_confirm_params {"wait_h":120,"sl":0.25,"ind_tp":0.08,"ind_sl":0.40,"one_tp":0.125,"one_sl":0.60,"one_cap":0.90,"g_tp":0.10,"g_sl":0.60,"x_sl":0.60,"x_at":0.58,"x_part":0.50} · pumpflip_confirm_telegram 1|0.
"""
from __future__ import annotations

import json
import logging
from datetime import timedelta
from decimal import Decimal

from app.core.database import SessionLocal
from app.services import pump_flip_confirm as C
from app.workers import pump_flip_worker as W

logger = logging.getLogger(__name__)
H1 = C.H1
BASES = {"shadow": "cfm4h", "shadow4x": "cfm4x"}
NAMES = {"cfm4h": "4H", "cfm4x": "4H 완화"}
ARM_NAMES = {"03": "3% 확인", "10": "10% 확인", "i4": "지표 합의(RSI·MACD·OBV·CCI)",
             "s6": "지표 합의 1배·손절 60%", "n1": "지표 합의 1배·손절 없음", "g1": "지표 8개 약세 1배(가격 조건 없음)",
             "g2": "1번 방식 2배·확장", "g3": "1번 방식 1배·확장", "h2": "3번 방식 2배·확장", "h3": "3번 방식 1배·확장",
             "g4": "1번 자리 +3% 오른 뒤 2배", "h4": "3번 자리 +3% 오른 뒤 2배"}
QUIET_IN = frozenset({"00", "s6", "n1", "g1", "g2", "g3", "h2", "h3"})     # 진입이 다른 갈래와 같거나 거의 겹친다 — 알림을 여러 번 보내지 않는다
QUIET_OUT = frozenset({"00", "g3", "h3"})
SL_WHY = {"n1": "청산직전"}       # 손절 없음 갈래가 강제청산 직전(+90%)에 닫힌 것 — 손절과 구별
GRACE_DAYS = 2                # 기다림이 끝난 뒤에도 이만큼 더 본다(워커가 쉬던 사이 따라잡기)
MAX_1H = 1500


def _rows(fetch, sym: str, start: int, now: int) -> list[dict]:
    """start(봉 시작)부터의 1시간봉. 진행 중인 봉은 done=False(시가만 확정). 깨진 행이 나오면 거기서 멈춘다."""
    limit = int(min(MAX_1H, (now - start) // H1 + 2))
    out: list[dict] = []
    for x in fetch(sym, "1h", limit, start) or []:
        try:
            r = {"t": int(x[0]), "o": float(x[1]), "h": float(x[2]), "l": float(x[3]), "c": float(x[4]), "v": float(x[7])}
        except (TypeError, ValueError, IndexError):
            break
        if r["t"] > now or not all(0 < r[k] < float("inf") for k in "ohlc") or not 0 <= r["v"] < float("inf"):
            break
        r["done"] = r["t"] + H1 <= now
        out.append(r)
    return out


def _new_row(b, arm: str, ts: int, px: float, p: C.Params, missed: str | None = None):
    """갈래 행. missed = 들어가지 않고 끝난 까닭(미진입·무효) — 「못 봐서 빈 것」과 구별하려고 닫힌 행으로 남긴다(roi 없음)."""
    from app.models.pump_flip_trade import PumpFlipTrade
    tp, sl = p.exits(arm) if arm in C.IND_ARMS else (C.TP_LADDER[0] / 100 / C.LEV, p.sl)
    return PumpFlipTrade(mode=BASES[b.mode] + arm, symbol=b.symbol, side="SHORT", signal_ts=b.signal_ts, entry_ts=ts, entry_price=Decimal(str(px)),
                         sl_price=Decimal(str(round(px * (1 + sl), 10))), tp_price=Decimal(str(round(px * (1 - tp), 10))),
                         hi7=b.hi7, prior_pump=b.prior_pump, status="CLOSED" if missed else "OPEN", exit_reason=missed, opened_at=W._dt(ts),
                         closed_at=W._dt(ts + p.wait_h * H1) if missed else None)


def _plan(b, kids: dict, now: int, p: C.Params) -> tuple[list[str], int | None]:
    """아직 판정할 갈래와, 그러려면 몇 시부터의 봉이 필요한지(볼 것이 없으면 None)."""
    sig = int(b.entry_ts)
    open_for = lambda a: now < sig + (p.wait_h + (p.r_wait_h if a in C.RISE_ARMS else 0) + GRACE_DAYS * 24) * H1   # noqa: E731 — 오른 뒤 갈래는 지정가 대기만큼 더
    need = [a for a in C.ARMS if a not in kids and (open_for(a) or a == "00")]
    starts = [int(k.entry_ts) for k in kids.values() if k.status == "OPEN"] + ([sig] if need else [])
    if any(a in C.IND_ARMS for a in need):
        starts.append((sig - C.IND_WARM) // (4 * H1) * 4 * H1)
    return need, (min(starts) // H1 * H1 if starts else None)


def _one_base(db, b, kids: dict, need: list[str], rows: list[dict], p: C.Params) -> tuple[list[str], dict]:
    """1차 하나의 갈래들. kids = {갈래: 행}. 알림 줄·집계를 돌려준다(커밋은 부르는 쪽)."""
    fam, sig, px0 = BASES[b.mode], int(b.entry_ts), float(b.entry_price)
    lines, stat = [], {"opened": 0, "closed": 0, "waiting": 0, "missed": 0}
    gate = C.indicator_gate(rows) if any(a in C.IND_ARMS for a in need) else None
    for arm in need:
        hit = C.find_entry(px0, sig, rows, C.ARMS[arm], p.wait_h, gate if arm in C.IND_ARMS else None)
        if arm in C.RISE_ARMS and isinstance(hit, tuple):                  # 진입 자리가 난 뒤 r_up 오른 곳 지정가(Fix 555)
            hit = C.find_rise(hit[0], hit[1], rows, p.r_up, p.r_wait_h)
        if hit is None:
            stat["waiting"] += 1
            continue
        if isinstance(hit, str):
            row = _new_row(b, arm, sig, px0, p, "미진입" if hit == "expired" else "무효")
            stat["missed"] += 1
        else:
            row = _new_row(b, arm, hit[0], hit[1], p)
            stat["opened"] += 1
            if arm not in QUIET_IN:
                lines.append(f"🔴 SHORT {b.symbol} {NAMES[fam]} · {ARM_NAMES[arm]} 진입 {hit[1]:.6g} "
                             f"(신호가 {px0:.6g} · {(hit[0] - sig) / H1:.0f}시간 뒤)")
        db.add(row)
        kids[arm] = row
    for arm, k in kids.items():
        if k.status != "OPEN":
            continue
        z = C.replay(float(k.entry_price), float(k.sl_price), int(k.entry_ts), rows, float(k.tp_price) if arm in C.IND_ARMS and arm not in C.LADDER_ARMS else None,
                     C.IND_ARMS.get(arm, C.LEV), SL_WHY.get(arm, "손절"), p.ext(arm), arm in C.RISE_ARMS)
        if z["status"] != "CLOSED":
            continue
        k.status, k.exit_price, k.exit_reason = "CLOSED", Decimal(str(round(z["exit_px"], 10))), z["why"] + ("·확장" if z["added"] and z["roi"] is not None else "")
        k.roi_pct = None if z["roi"] is None else Decimal(str(round(z["roi"], 4)))
        k.closed_at = W._dt(int(z["closed_ts"]))
        stat["closed"] += 1
        if arm not in QUIET_OUT:
            res = "무효(가격 단절)" if z["roi"] is None else f"{k.exit_reason} {z['roi']:+.1f}%"
            lines.append(f"🏁 SHORT {b.symbol} {NAMES[fam]} · {ARM_NAMES[arm]} — {res}")
    db.flush()
    return lines, stat


def run_pump_flip_confirm_once() -> dict:
    from sqlalchemy import select
    from app.models.pump_flip_trade import PumpFlipTrade as Row
    stat: dict = {"mode": None, "bases": 0, "opened": 0, "closed": 0, "waiting": 0, "missed": 0, "failed": 0, "skipped": None}
    lines: list[str] = []
    with SessionLocal() as db:
        stat["mode"] = W._setting(db, "pumpflip_confirm_mode", "shadow").lower()
        if stat["mode"] in ("off", "0", "false"):
            stat["skipped"] = "off"
            return _save(stat)
        from app.integrations.binance.client import BinanceClient, get_ip_ban_remaining_sec
        if get_ip_ban_remaining_sec() > 0:
            stat["skipped"] = "ip_ban"
            return _save(stat)
        p = C.Params.from_raw(W._setting(db, "pumpflip_confirm_params", ""))
        tg = W._setting(db, "pumpflip_confirm_telegram", "1").lower() not in ("0", "false", "off")
        bc = BinanceClient(api_key="", api_secret="", is_testnet=False)     # 공개 시세만 — 키 없음
        now = W._now_ms()

        def fetch(sym, interval, limit, start_ms):
            if get_ip_ban_remaining_sec() > 0:
                raise W.Banned()
            return bc.get_klines(symbol=sym, interval=interval, limit=limit, start_time=start_ms) or []

        fams = {v: k for k, v in BASES.items()}
        since = W._dt(now) - timedelta(days=(p.wait_h + p.r_wait_h) / 24 + GRACE_DAYS)   # 오른 뒤 갈래(Fix 555)가 1차 창 뒤에도 기다린다
        bases = {(b.mode, b.symbol, int(b.signal_ts)): b for b in db.execute(select(Row).where(
            Row.mode.in_(tuple(BASES)), Row.side == "SHORT", Row.opened_at >= since)).scalars()}
        arm_modes = tuple(f + a for f in fams for a in C.ARMS)
        for k in db.execute(select(Row).where(Row.mode.in_(arm_modes), Row.status == "OPEN")).scalars().all():
            key = (fams[k.mode[:5]], k.symbol, int(k.signal_ts))            # 창을 지난 1차라도 열린 갈래는 끝까지 본다
            if key not in bases:
                b = db.execute(select(Row).where(Row.mode == key[0], Row.symbol == key[1], Row.side == "SHORT", Row.signal_ts == key[2])
                               .order_by(Row.entry_ts)).scalars().first()
                if b is not None:
                    bases[key] = b
        by_sym: dict[str, list[int]] = {}
        for b in bases.values():
            by_sym.setdefault(b.symbol, []).append(b.id)
        stat["bases"] = len(bases)
        for sym, ids in sorted(by_sym.items()):                             # 종목당 1시간봉 조회 한 번을 4H·완화 1차가 나눠 쓴다
            try:
                todo, st, ln = [], [], []
                for b in (db.get(Row, i) for i in ids):
                    kids = {k.mode[5:]: k for k in db.execute(select(Row).where(
                        Row.mode.in_(tuple(BASES[b.mode] + a for a in C.ARMS)), Row.symbol == sym, Row.side == "SHORT",
                        Row.signal_ts == b.signal_ts)).scalars()}
                    need, start = _plan(b, kids, now, p)
                    if start is not None:
                        todo.append((b, kids, need, start))
                if not todo:
                    continue
                edge = now - (MAX_1H - 2) * H1                              # 한 번에 받는 한도보다 오래된 것은 따로 — 새 신호 자리가 잘리지 않게
                near = [x[3] for x in todo if x[3] >= edge]
                rows = _rows(fetch, sym, min(near), now) if near else []
                for b, kids, need, start in todo:
                    a, z = _one_base(db, b, kids, need, rows if start >= edge else _rows(fetch, sym, start, now), p)
                    ln += a
                    st.append(z)
                db.commit()
                lines += ln                                                 # 커밋된 것만 알린다
                for key in ("opened", "closed", "waiting", "missed"):
                    stat[key] += sum(z[key] for z in st)
            except W.Banned:
                db.rollback()
                stat["skipped"] = "ip_ban_mid"
                break
            except Exception as e:                                          # noqa: BLE001 — 한 종목 실패가 다른 종목을 막지 않는다
                db.rollback()
                stat["failed"] += 1
                logger.warning("[pumpflip-confirm] %s 건너뜀: %s", sym, type(e).__name__)
        if tg and lines:
            try:
                from app.services.notification_service import NotificationService
                NotificationService(db).send_system_alert(title="🧪 급등 정점 확인 진입 (그림자 · 주문 없음)", body="\n".join(lines))
                db.commit()
            except Exception as e:                                          # noqa: BLE001
                logger.warning("[pumpflip-confirm] 텔레그램 실패: %s", type(e).__name__)
    return _save(stat)


def _save(stat: dict) -> dict:
    try:
        from app.core.redis_client import get_redis_client
        get_redis_client().setex("pumpflip_confirm:last", 3 * 86_400, json.dumps({"at": W._now_ms(), **stat}))
    except Exception:                                                       # noqa: BLE001
        pass
    return stat
