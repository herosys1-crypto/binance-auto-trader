"""⏳ Fix 573 급등 정점 실주문 — 신호 뒤 실제 가격이 7% 더 간 다음 진입 (1분마다 · 판정 = services/pump_flip_wait.py).

신호(그림자 행)는 지금까지와 같은 워커가 만든다. 여기서는 아직 안 산 신호의 현재가만 보고, 진입가에 닿으면 open_live 로 시장가 1단계를 낸다.
한 신호는 갈래를 합쳐 한 번만: 산 표식(Redis · 즉시 진입 워커와 같은 이름)을 주문 **전에** 남기고, DB 에 같은 신호의 실주문이 있는지도 본다(Redis 가 비워져도 두 번 사지 않게).
기능을 켠 시각 뒤에 난 신호만 쓴다 — 배포하자마자 며칠 전 신호로 들어가지 않는다.
주문 전 일시 실패(시세·잠금·조회)는 표식을 지우고 다음 분에 다시 본다. open_live 안에서 예외가 나면 나갔을 수도 있어 산 표식을 남긴다.
"""
from __future__ import annotations

import json
import logging
from datetime import timedelta, timezone

from app.core.database import SessionLocal
from app.services import pump_flip_wait as PW
from app.workers import pump_flip_i4_live_worker as LW
from app.workers import pump_flip_worker as W

logger = logging.getLogger(__name__)
SINCE_KEY, LAST_KEY = "pumpflip:wait_since", "pumpflip:wait_last"
LAST_TTL = 86_400


class _Later(Exception):
    """주문 전 일시 실패 — 다음 분에 다시."""


def already_bought(db, sym: str, sig_t: int) -> bool:
    """같은 신호로 나간 실주문이 DB 에 있나 (1단계 주문 없이 멈춘 것은 빼고)."""
    from sqlalchemy import select
    from app.core.strategy_status import TERMINAL_STATUSES
    from app.models.strategy_instance import StrategyInstance as SI
    from app.services import pump_flip_live as PL
    rows = db.execute(select(SI.entry_signal_meta, SI.status, SI.current_stage).where(
        SI.symbol == sym, SI.entry_signal.in_(tuple(PL.LIVE_SIGNALS)), SI.created_at >= W._dt(sig_t))).all()
    return any(isinstance(m, dict) and m.get("sig_t") == sig_t and (int(stage or 0) >= 1 or st not in TERMINAL_STATUSES) for m, st, stage in rows)


def _changed_ms(db) -> int:
    """대기 폭 칸을 마지막으로 바꾼 시각(DB) — 칸이 없으면 0. 1분 사이나 멈춘 동안 7→0→7 로 바꿔도 그 전 신호를 사지 않게."""
    from app.models.system_setting import SystemSetting
    from app.services import pump_flip_live as PL
    row = db.get(SystemSetting, PL.S_WAIT, populate_existing=True)
    if row is None or row.updated_at is None:
        return 0
    at = row.updated_at if row.updated_at.tzinfo else row.updated_at.replace(tzinfo=timezone.utc)
    return int(at.timestamp() * 1000)


def _since(db, r, now: int) -> int:
    """기능을 켠 시각 = Redis 기록(없으면 지금 · 만료 없음 · 끄면 지움)과 설정을 바꾼 시각 중 늦은 쪽."""
    r.set(SINCE_KEY, str(now), nx=True)
    v = r.get(SINCE_KEY)
    return max(int(v.decode() if isinstance(v, bytes) else v), _changed_ms(db))


def _order(db, bc, PL, arm, x, pct: float, trigger: float, sl_pct: float | None, sent: list) -> tuple[bool, str]:
    """잠금 안. 값을 모두 다시 보고 open_live 를 부른다. sent 가 채워지기 전의 실패는 주문이 안 나간 것이 확실하다."""
    try:
        if already_bought(db, x["sym"], x["sig_t"]):
            return False, "이 신호로 이미 산 기록이 있음"
        p, w, changed = PL.live_params(db, arm.fam), PL.wait_params(db), _changed_ms(db)
    except Exception as e:                                                  # noqa: BLE001
        db.rollback()
        raise _Later(type(e).__name__) from None
    if w["pct"] != pct or not p["ok"] or changed > x["entry_ts"]:
        raise _Later("설정이 바뀜")
    coin, why = PL.confirmed_coin(db, x["sym"])                             # 🪙 Fix 550 코인만
    if not coin:
        return False, why
    from app.integrations.binance.client import get_ip_ban_remaining_sec
    if get_ip_ban_remaining_sec() > 0:                                      # 첫 조회와 잠금 사이에 차단됐을 수 있다
        raise _Later("ip_ban")
    px = W._last_price(bc, x["sym"])
    if not PW.reached(arm.side, px, trigger):
        raise _Later("가격이 벗어남")
    if W._now_ms() - x["entry_ts"] > w["hours"] * PW.H1_MS:                 # 잠금을 기다리는 동안 시한이 지났나
        raise _Later("시한 지남")
    ev = PW.event(arm.side, float(px), now=W._now_ms(), sig_t=x["sig_t"], base=x["base"], pct=pct, row_sl=x["sl"], sl_pct=sl_pct)
    sent.append(1)
    return PL.open_live(db, x["sym"], ev, p, price_now=float(px), fam=arm.fam)


def _try(db, bc, PL, r, arm, x, pct, trigger, sl_pct) -> tuple[bool, str] | None:
    """한 신호를 한 번 시도. None = 이번엔 안 함(다음 분에 다시)."""
    bought, tried = f"pumpflipi4:done:{x['sym']}:{x['sig_t']}", f"pumpflipi4:try:{arm.name}:{x['sym']}:{x['sig_t']}"
    got: list[str] = []

    def undo():
        for k in got:
            try:
                r.delete(k)
            except Exception:                                               # noqa: BLE001 — 못 지우면 이 신호는 안 산다(중복보다 놓침)
                pass
    try:
        for k in (tried, bought):
            if not r.set(k, arm.name, nx=True, ex=LW.DONE_TTL):
                undo()
                return None
            got.append(k)
    except Exception:                                                       # noqa: BLE001 — 표식을 못 남기면 주문하지 않는다
        undo()
        return None
    sent: list = []
    called: list = []

    def go():
        called.append(1)
        return _order(db, bc, PL, arm, x, pct, trigger, sl_pct, sent)
    try:
        ok, why = PL.with_open_lock(r, go)
    except _Later:
        undo()
        return None
    except Exception as e:                                                  # noqa: BLE001 — 한 종목 실패가 다음 종목을 막지 않게
        db.rollback()
        logger.error("[Fix573] %s 대기 진입 오류: %s", x["sym"], type(e).__name__)
        if not sent:
            undo()
            return None
        return False, f"오류 {type(e).__name__} — 사람 확인 필요"             # 산 표식은 남긴다 — 나갔을 수도 있다
    if not called:                                                          # 잠금을 못 잡음
        undo()
        return None
    if not ok and why != "이 신호로 이미 산 기록이 있음":                      # 주문 없이 거절된 것이 확실 → 다른 갈래는 살 수 있다 (시도 표식은 남긴다)
        try:
            r.delete(bought)
        except Exception:                                                   # noqa: BLE001
            pass
    return ok, why


def run_pump_flip_wait_once() -> dict:
    from sqlalchemy import select
    from app.core.redis_client import get_redis_client
    from app.models.pump_flip_trade import PumpFlipTrade as Row
    from app.services import pump_flip_live as PL
    stat: dict = {"pct": 0.0, "hours": 0.0, "waiting": [], "opened": 0, "refused": 0, "skipped": None}
    r, lines = get_redis_client(), []
    with SessionLocal() as db:
        w = PL.wait_params(db)
        pct = stat["pct"] = w["pct"]
        stat["hours"] = w["hours"]
        if not pct:                                                         # 옛 즉시 진입 방식
            r.delete(SINCE_KEY, LAST_KEY)
            return stat
        from app.integrations.binance.client import BinanceClient, get_ip_ban_remaining_sec
        now = W._now_ms()
        since = _since(db, r, now)
        if get_ip_ban_remaining_sec() > 0:
            stat["skipped"] = "ip_ban"
            return stat
        bc, prices = None, {}
        for arm in PW.ARMS:
            if stat["skipped"]:                                             # 도중에 차단됨 — 남은 갈래도 멈춘다
                break
            if not PL.live_params(db, arm.fam)["ok"]:
                continue
            sl_pct = PL.wait_sl_pct(db, arm.s_sl) if arm.s_sl else None
            rows = [{"sym": x.symbol, "sig_t": int(x.signal_ts), "entry_ts": int(x.entry_ts), "base": float(x.entry_price), "sl": float(x.sl_price)}
                    for x in db.execute(select(Row).where(
                        Row.mode == arm.row_mode, Row.side == arm.side,      # 그림자 거래가 이미 끝났어도 기다린다 — 오르는 동안 그림자 손절이 먼저 닿는 것이 보통
                        Row.opened_at >= W._dt(now) - timedelta(hours=w["hours"])).order_by(Row.entry_ts, Row.id)).scalars().all()]
            for x in rows:
                if not PW.in_time(x["entry_ts"], now, since, w["hours"]):
                    continue
                if r.get(f"pumpflipi4:done:{x['sym']}:{x['sig_t']}") or r.get(f"pumpflipi4:try:{arm.name}:{x['sym']}:{x['sig_t']}"):
                    continue
                try:
                    trigger = PW.trigger_price(arm.side, x["base"], pct)
                except ValueError:
                    continue
                if get_ip_ban_remaining_sec() > 0:
                    stat["skipped"] = "ip_ban"
                    break
                if x["sym"] not in prices:
                    bc = bc or BinanceClient(api_key="", api_secret="", is_testnet=False)      # 현재가만 — 키 없음
                    prices[x["sym"]] = W._last_price(bc, x["sym"])
                px = prices[x["sym"]]
                res = _try(db, bc, PL, r, arm, x, pct, trigger, sl_pct) if PW.reached(arm.side, px, trigger) else None
                if res is None:
                    stat["waiting"].append({"sym": x["sym"], "side": arm.side, "arm": arm.title, "base": x["base"], "trigger": trigger, "px": px,
                                            "left_h": round(w["hours"] - (now - x["entry_ts"]) / PW.H1_MS, 1)})
                    continue
                ok, why = res
                stat["opened" if ok else "refused"] += 1
                move = f"신호가 {x['base']:.6g} → {pct:g}% {'더 오른' if arm.side == 'SHORT' else '더 내린'} {trigger:.6g} 도달"
                lines.append(f"💰 실주문 {x['sym']} {arm.side} ({arm.title}) — {'진입 ' + why if ok else '안 함: ' + why}\n   {move}")
        if lines:
            try:
                from app.services.notification_service import NotificationService
                NotificationService(db).send_system_alert(title=f"⏳ 급등 정점 — 신호 뒤 {pct:g}% 더 간 다음 진입 (실주문)", body="\n".join(lines))
                db.commit()
            except Exception as e:                                          # noqa: BLE001
                logger.warning("[Fix573] 텔레그램 실패: %s", type(e).__name__)
    try:
        r.setex(LAST_KEY, LAST_TTL, json.dumps({"at": W._now_ms(), **stat}))
    except Exception:                                                       # noqa: BLE001
        pass
    return stat


def board_line(raw) -> str | None:
    """관제실 한 줄 — 기다리는 신호와 진입가."""
    d = json.loads(raw) if raw else None
    if not isinstance(d, dict) or not d.get("pct"):
        return None
    ws = d.get("waiting") or []
    names = ", ".join(f"{x['sym'].removesuffix('USDT')} {x['side']} {x['trigger']:.5g}" for x in ws[:5]) + ("…" if len(ws) > 5 else "")
    return f"⏳ {d['pct']:g}% 대기 {len(ws)}" + (f" ({names})" if ws else "")
