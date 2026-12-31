"""🪜 Fix 599 새 최고점 사다리 SHORT — 실주문 워커 (1분마다 · 판정 = services/newpeak_live.py · 2026-12-27 사장님).

한 회차 = 진행 중인 순환마다 ① 보낸 주문 확정 ② 청산 반영 ③ 기다리는 단계의 진입가 확인·주문 ④ 다음 단계 신호 → 자리가 있으면 새 순환.
돈 규칙:
  M1 주문 **전에** 「보냄(SENT)」을 저장한다. 결과를 모르면 다시 보내지 않고 사람에게 알린다.
  M2 새 돈은 매번 다시 본다 — 켜짐·누적 손실 한도·Kill-Switch·IP 차단·코인 종목·같은 종목 보유.
  M3 꺼도 이미 연 포지션의 손절·익절은 엔진이 계속한다. 이 워커는 결과만 적는다.
     결과를 모르는 추가가 있으면 다음 단계도 멈춘다 — 늦게라도 체결이 보이면 풀리고, 그대로 청산되면 순환을 끝낸다.
  M5 「손절 없이」(npl_no_stop, Fix 602)면 우리 시스템은 손실로 닫지 않는다. 익절·사람의 종료는 그대로. 거래소가 강제청산하면 순환 끝.
  M4 손절(강제손절 기록이 있음)로 끝난 포지션만 다음 단계로 이어진다. 사람이 닫았거나 이겼으면 순환 끝.
"""
from __future__ import annotations

import json
import logging
from datetime import timezone
from decimal import Decimal

from app.core.database import SessionLocal
from app.services import newpeak_ladder as L
from app.services import newpeak_live as N
from app.workers import pump_flip_worker as W

logger = logging.getLogger(__name__)
LAST_KEY = "npl:last"
RETRY_MS = 30 * 60_000          # 주문 없이 거절된 뒤 다시 해 보기까지
SETTLE_MS = 5 * 60_000          # 추가 주문이 포지션에 안 보일 때 「결과 모름」으로 넘기기까지
PNL_WAIT_MS = 150_000           # 청산 뒤 실현손익이 다 맞춰질 때까지(손익 보정 워커 1분 주기)
_OBV: dict = {}                 # (종목, 마감된 4시간봉) → OBV 되돌림(바뀌지 않는다)
_TOLD: dict = {}                # 거른 신호를 한 번만 알리기
_HIGH: dict = {}                # 마감된 봉의 진입 뒤 고가(바뀌지 않는다)
STOP_EVENTS = ("FORCE_STOP_LOSS_TRIGGERED", "STOP_LOSS_TRIGGERED")


def _D(x) -> Decimal:
    return Decimal(str(x))


def _ms(dt) -> int:
    return int((dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)).timestamp() * 1000)


class Ctx:
    """한 회차가 같이 쓰는 것 — 시험에서 갈아 끼운다."""

    def __init__(self, db, r, now: int, p: dict):
        self.db, self.r, self.now, self.p = db, r, now, p
        self.lines: list[str] = []
        self.stat = {"opened": 0, "closed": 0, "errors": []}
        self._bc = None
        self._blocked = None

    @property
    def bc(self):
        if self._bc is None:
            from app.integrations.binance.client import BinanceClient
            self._bc = BinanceClient(api_key="", api_secret="", is_testnet=False)        # 공개 시세만 — 키 없음
        return self._bc

    def price(self, sym: str) -> float | None:
        return W._last_price(self.bc, sym)

    def bars4(self, sym: str, start: int) -> list[dict]:
        from app.workers.newpeak_ladder_worker import _bars
        limit = min(500, max(3, (self.now - start) // L.H4 + 3))
        return _bars(self.bc.get_klines(symbol=sym, interval="4h", limit=limit) or [], L.H4, self.now)

    def high_after(self, sym: str, entry_t: int) -> float | None:
        """진입한 4시간봉에서 진입 다음 분부터 봉 끝까지의 고가(1분봉). 그런 분이 없으면 0, 못 받으면 None."""
        key, a, end = (sym, entry_t), -(-entry_t // 60_000) * 60_000, (entry_t // L.H4 + 1) * L.H4
        if key not in _HIGH:
            if a >= end:
                return 0.0
            raw = self.bc.get_klines(symbol=sym, interval="1m", limit=240, start_time=a, end_time=end - 1) or []
            hs = [float(x[2]) for x in raw if a <= int(x[0]) < end]
            if not hs:
                return None
            if len(_HIGH) > 200:
                _HIGH.clear()
            _HIGH[key] = max(hs)
        return _HIGH[key]

    def execs(self, si):
        from app.services.auto_entry_start import _exec_for
        return _exec_for(self.db, si.exchange_account_id)

    def blocked(self) -> str | None:
        """M2 새 돈을 막는 이유. 조회 실패 = 막는다."""
        if self._blocked is None:
            self._blocked = self._why() or ""
        return self._blocked or None

    def recheck(self) -> str | None:
        """주문 직전 — 회차 도중 바뀐 스위치·한도·손실을 다시 읽는다."""
        self.db.expire_all()
        self.p, self._blocked = N.params(self.db), None
        return self.blocked()

    def _why(self) -> str | None:
        if not self.p["ok"]:
            return self.p["why"]
        from app.integrations.binance.client import get_ip_ban_remaining_sec
        if get_ip_ban_remaining_sec() > 0:
            return "거래소 조회 차단 중"
        try:
            from app.services import family_loss_breaker as FLB
            st = FLB.state(self.db, N.FAM)
        except Exception as e:                                              # noqa: BLE001
            self.db.rollback()
            return f"손실 한도 확인 실패({type(e).__name__})"
        if st["tripped"] or not st["pnl"] > -self.p["loss"]:
            return f"누적 손실 {st['pnl']:+,.0f} USDT — 한도 {self.p['loss']:,.0f} 에 닿아 새 진입 멈춤"
        return None


def _note(cx: Ctx, row, text: str, *, retry: bool = True) -> None:
    """주문 안 한 이유. 이유가 바뀔 때만 알린다."""
    if row.note != text[:200]:
        cx.lines.append(f"⏸ {row.symbol} {row.stage}단계 진입 안 함 — {text[:160]}")
        row.note = text[:200]
    if retry:
        row.retry_at = cx.now + RETRY_MS
    cx.db.commit()


def _claim(cx: Ctx, row, **vals) -> bool:
    """M1 기다림 → 보냄. 그 사이 화면에서 취소·수정했으면 False(주문 안 함)."""
    from sqlalchemy import exists, update
    from sqlalchemy.orm import aliased
    from app.models.newpeak_live_stage import NewpeakLiveStage as Row
    rid, seen, sym, sig = row.id, row.trigger_price, row.symbol, row.signal_ts   # 이 값을 보고 정한 주문이다(아래서 다시 읽히기 전에)
    if cx.recheck():                                                        # M2 — 이유는 다음 회차가 적는다
        return False
    o = aliased(Row)
    ended = exists().where(o.symbol == sym, o.signal_ts == sig, o.over.is_(True) | (o.exit_reason == N.HUMAN_STOP))
    n = cx.db.execute(update(Row).where(Row.id == rid, Row.status == "WAIT", Row.over.is_(False), Row.trigger_price == seen, ~ended)
                      .values(status="SENT", sent_at=cx.now, **vals).execution_options(synchronize_session=False)).rowcount
    cx.db.commit()
    cx.db.refresh(row)
    return n == 1


def _instance(cx: Ctx, iid):
    from app.models.strategy_instance import StrategyInstance as SI
    return cx.db.get(SI, iid, populate_existing=True) if iid else None


def _held(cx: Ctx, symbol: str, acc) -> bool:
    """이 계정에서 끝나지 않은 같은 종목 SHORT 가 있나(모든 전략 · 사람이 만든 것 포함)."""
    from sqlalchemy import select
    from app.core.strategy_status import TERMINAL_STATUSES
    from app.models.strategy_instance import StrategyInstance as SI
    return cx.db.execute(select(SI.id).where(SI.symbol == symbol, SI.side == "SHORT", SI.exchange_account_id == acc, SI.status.notin_(tuple(TERMINAL_STATUSES)),
                                             SI.is_archived.is_(False)).limit(1)).scalar() is not None


def _open_rows(rows: list) -> list:
    return [r for r in rows if r.status in ("OPEN", "SENT") and r.instance_id]


def _realized(rows: list) -> float:
    return sum(float(r.pnl or 0) for r in rows if r.status == "CLOSED")


def _finish(rows: list, why: str | None = None) -> None:
    for r in rows:
        r.over = True
        if r.status == "WAIT":
            r.status, r.exit_reason = "EXPIRED", why


# ───────────── ② 청산 반영 ─────────────
def _sync_closed(cx: Ctx, rows: list) -> bool:
    """포지션이 끝났으면 손익을 적는다. True = 아직 들고 있다(또는 손익이 맞춰지는 중)."""
    from sqlalchemy import select
    from app.core.strategy_status import TERMINAL_STATUSES
    from app.models.risk_event import RiskEvent
    mine = _open_rows(rows)
    if not mine:
        return False
    si = _instance(cx, mine[0].instance_id)
    if si is None:
        raise RuntimeError(f"인스턴스 {mine[0].instance_id} 없음")
    first = len(mine) == 1 and not any(r.status == "UNKNOWN" for r in rows)  # 결과 모를 추가가 섞이면 평단이 첫 체결가가 아니다
    if si.status not in TERMINAL_STATUSES:
        if first and si.avg_entry_price:                                    # 첫 체결가는 엔진이 적은 평단으로 맞춘다
            mine[0].entry_price = si.avg_entry_price
        return True
    end = _ms(si.stopped_at or si.updated_at)
    if cx.now - end < PNL_WAIT_MS:
        return True
    pnl, tot = float(si.realized_pnl or 0), sum(float(r.usdt) for r in mine)
    stopped = cx.db.execute(select(RiskEvent.id).where(RiskEvent.strategy_instance_id == si.id, RiskEvent.event_type.in_(STOP_EVENTS)).limit(1)).scalar() is not None
    why = "익절" if pnl > 0 else "손절" if stopped else "사람·기타"
    for r in mine:
        r.status, r.exit_ts, r.exit_reason, r.pnl = "CLOSED", end, why, _D(round(pnl * float(r.usdt) / tot, 4))
    top = max(r.stage for r in rows if r.status != "WAIT" and r.status != "EXPIRED")
    cont = why == "손절" and top < 4 and not any(r.exit_reason == N.HUMAN_STOP or r.status == "UNKNOWN" for r in rows)
    if not cont:
        _finish(rows, "순환 끝")
    cx.stat["closed"] += 1
    total = _realized(rows)
    cx.lines.append(f"{'✅' if pnl > 0 else '❌'} {si.symbol} #{si.id} {why} {pnl:+,.2f} USDT ({top}단계까지) · 이 순환 합계 {total:+,.2f}"
                    + (f"\n   다음 = 앞 진입가 +{cx.p['gap'][top] or 0:g}% 이상의 새 최고점이 나온 뒤 꺾이면 {top + 1}단계 {cx.p['usdt'][top] or 0:,.0f} USDT" if cont else " · 순환 끝"))
    cx.db.commit()
    cx._blocked = None                                                      # 방금 손실을 넣고 다시 본다
    if cx.p["ok"] and "누적 손실" in (cx.blocked() or ""):
        cx.lines.append(f"⛔ {cx.blocked()} — 관제실에서 「새 최고점 사다리」 손실 차단을 「허용」으로 풀거나 한도를 올릴 때까지")
    return False


# ───────────── ① 보낸 주문 확정 ─────────────
def _find_instance(cx: Ctx, row):
    from sqlalchemy import select
    from app.models.strategy_instance import StrategyInstance as SI
    for si in cx.db.execute(select(SI).where(SI.symbol == row.symbol, SI.entry_origin == N.ORIGIN).order_by(SI.id.desc()).limit(20)).scalars():
        m = si.entry_signal_meta or {}
        if m.get("sig_t") == int(row.signal_ts) and m.get("stage") == row.stage and m.get("sent_at") == int(row.sent_at or 0):
            return si
    return None


def _stop_unlabelled(cx: Ctx, row) -> None:
    """만들자마자 죽어 표식이 없는 인스턴스 — 표식 뒤에만 주문하므로 주문이 없다. 두면 같은 종목이 계속 막힌다."""
    from sqlalchemy import select
    from app.models.strategy_instance import StrategyInstance as SI
    from app.services import pump_flip_live as PL
    from app.services.auto_entry_start import order_sent
    for si in cx.db.execute(select(SI).where(SI.symbol == row.symbol, SI.entry_origin == N.ORIGIN, SI.status == "WAITING")).scalars().all():
        if not (si.entry_signal_meta or {}).get("sent_at") and not si.current_position_qty and not order_sent(cx.db, si.id):
            PL._stop_untagged(cx.db, si)


def _stop_text(si, avg: float) -> str:
    if si is None:
        return "손절 확인 필요"
    return "손절 없음" if N.no_stop(si) else f"손절 {avg * (1 + float(si.force_sl_roi_override) / 100):.6g}" if si.force_sl_roi_override is not None else "손절 = 화면에서 정한 값"


def _hand_over(cx: Ctx, row, si) -> None:
    """마지막 단계까지 들어갔다 — 이제 사장님이 관리한다."""
    if row.stage == 4 and N.no_stop(si):
        liq = float(si.liquidation_price or 0)
        cx.lines.append(f"🙋 {row.symbol} #{si.id} 4단계까지 들어갔습니다 — 더 들어갈 돈도 손절도 없습니다. 이제부터 직접 관리해 주세요(익절은 계속 작동)."
                        + (f" 거래소 강제청산가 {liq:.6g}" if liq > 0 else ""))


def _drop_stop(cx: Ctx, rows: list) -> None:
    """「손절 없이」를 켜면 들고 있는 사다리에도 한 번 적용한다. 그 뒤 사람이 그 포지션만 손절을 다시 켜면 되돌리지 않는다."""
    from sqlalchemy import update
    from app.models.strategy_instance import StrategyInstance as SI
    si = _instance(cx, _open_rows(rows)[0].instance_id)
    if cx.p["no_stop"] is not True or si is None or (si.entry_signal_meta or {}).get("no_stop"):
        return
    iid, meta = si.id, {**(si.entry_signal_meta or {}), "no_stop": True}
    n = cx.db.execute(update(SI).where(SI.id == iid, SI.status == "STAGE1_OPEN").values(force_sl_enabled_override=False, force_sl_roi_override=None, entry_signal_meta=meta)
                      .execution_options(synchronize_session=False)).rowcount
    cx.db.commit()
    if n:
        cx.db.refresh(si)
        cx.lines.append(f"🛑 {si.symbol} #{iid} 손절을 껐습니다 — 이제 손실이 커져도 우리 시스템은 닫지 않습니다(익절은 계속).")


def _set_exits(cx: Ctx, rows: list, si, notional: float) -> None:
    si.tp1_pct_override = _D(round(N.tp_pct(_realized(rows), notional), 4))


def _settle(cx: Ctx, rows: list, row) -> None:
    if row.qty0 is None:                                                    # 새 인스턴스로 보내던 중 멈췄다
        si = _instance(cx, row.instance_id) or _find_instance(cx, row)
        if si is None:                                                      # 인스턴스가 없으면 주문도 없다(만든 뒤에만 주문)
            if cx.now - int(row.sent_at or 0) >= SETTLE_MS:
                _stop_unlabelled(cx, row)
                row.status, row.entry_price = "WAIT", None
                _note(cx, row, "주문 전에 멈춤 — 다시 시도")
            return
        row.instance_id, row.status, row.entry_ts = si.id, "OPEN", row.entry_ts or row.sent_at
        cx.lines.append(f"🚨 {row.symbol} {row.stage}단계 #{si.id} — 주문 도중 멈췄던 진입입니다. 포지션을 확인해 주세요.")
        cx.db.commit()
        return
    si = _instance(cx, row.instance_id)
    from app.core.strategy_status import TERMINAL_STATUSES
    if si is None or si.status in TERMINAL_STATUSES or si.status == "STOPPING":   # 확정 전에 청산됐다 — 들어갔는지 모른다 = 이 순환은 여기서 끝낸다
        if row.status != "UNKNOWN":
            cx.lines.append(f"🚨🚨 {row.symbol} {row.stage}단계 {float(row.usdt):,.0f} USDT 추가 주문과 청산이 겹쳤습니다 — 손절 없는 SHORT 가 남았을 수 있습니다. 지금 바이낸스에서 {row.symbol} 포지션을 확인해 닫아 주세요.")
        row.status = "UNKNOWN"
        cx.db.commit()
        return
    from app.services.pump_flip_extend import _position
    pos = _position(cx.execs(si), si)
    want = _D(row.usdt) / _D(row.entry_price)
    if pos is not None and pos[1] > 0 and pos[0] >= row.qty0 + want / 2:
        si.current_position_qty, si.avg_entry_price = -pos[0], pos[1]       # 손절·익절은 새 평단 기준 — 스트림을 기다리지 않는다
        if pos[2] > 0:
            si.liquidation_price = pos[2]
        row.status, row.entry_ts, row.note = "OPEN", row.sent_at, None
        _set_exits(cx, rows, si, float(pos[0] * pos[1]))
        row.ref = max(_D(row.ref), _D(row.entry_price))
        cx.stat["opened"] += 1
        cx.lines.append(f"🔴 {row.symbol} SHORT {row.stage}단계 {float(row.usdt):,.0f} USDT 추가 → #{si.id} 평단 {float(pos[1]):.6g} · {_stop_text(si, float(pos[1]))} · 익절 {float(pos[1]) * (1 - float(si.tp1_pct_override) / 100):.6g}")
        _hand_over(cx, row, si)
        cx.db.commit()
    elif cx.now - int(row.sent_at or 0) >= SETTLE_MS:
        if row.status == "UNKNOWN":
            return
        row.status = "UNKNOWN"
        cx.lines.append(f"🚨 {row.symbol} {row.stage}단계 추가 주문 결과를 모릅니다 — 다시 넣지 않습니다. 바이낸스에서 #{si.id} 수량을 확인해 주세요({_stop_text(si, float(si.avg_entry_price or 0))}).")
        cx.db.commit()


# ───────────── ③ 주문 ─────────────
def _create(cx: Ctx, rows: list, row, px: float) -> tuple[str, str]:
    """새 인스턴스 + 1단계 시장가. (started|unconfirmed|stopped|refused, 이유)"""
    from datetime import datetime
    from app.models.strategy_template import StrategyTemplate
    from app.services import pump_flip_live as PL
    from app.services.auto_entry_start import start_or_stop
    from app.services.strategy_service import StrategyService
    db, usdt = cx.db, float(row.usdt)
    tp = N.tp_pct(_realized(rows), usdt)
    try:
        acc = PL._mainnet_account_id(db)
        if acc is None:
            return "refused", "실계정 없음"
        tpl = StrategyTemplate(**N.template_kwargs(row.symbol, row.stage, usdt, tp, datetime.now(timezone.utc)))
        db.add(tpl)
        db.flush()
        si = StrategyService(db).create_strategy_instance(user_id=1, exchange_account_id=acc, strategy_template_id=tpl.id, symbol=row.symbol, side="SHORT",
                                                          start_price=_D(px), leverage_override=1, entry_origin=N.ORIGIN)
    except Exception as e:                                                  # noqa: BLE001 — 주문 전이다
        db.rollback()
        return "refused", (str(e) if isinstance(e, ValueError) else type(e).__name__).split("\n")[0][:160]
    iid = si.id
    bare = cx.p["no_stop"] is True
    if not PL._tag(db, si, {"force_sl_enabled_override": not bare, "force_sl_roi_override": None if bare else _D(cx.p["sl"]), "tp1_pct_override": _D(round(tp, 4)), "entry_signal": N.SIGNAL,
                            "entry_signal_meta": {"fix": N.FIX, "fam": N.FAM, "side": "SHORT", "sig_t": int(row.signal_ts), "stage": row.stage, "sent_at": int(row.sent_at), **({"no_stop": True} if bare else {})}}):
        PL._stop_untagged(db, si)
        return "refused", "표식 저장 실패 — 주문 전에 멈춤"
    row.instance_id = iid
    db.commit()                                                             # 주문 전에 연결을 남긴다
    res, why = start_or_stop(db, si, acc, code="NPL_START_FAILED")
    return res, why


def _order_new(cx: Ctx, rows: list, row, px: float) -> None:
    from app.services import pump_flip_live as PL
    db = cx.db
    if not _claim(cx, row, qty0=None, instance_id=None, entry_price=_D(px)):
        return
    got: list = []

    def go():
        why = cx.recheck()                                                  # 자리 잠금을 기다린 사이 꺼졌을 수 있다
        if why:
            got.append(("refused", why))
        elif _held(cx, row.symbol, PL._mainnet_account_id(db)):               # 같은 종목·방향은 거래소에서 포지션 하나 — 나눠 들지 않는다
            got.append(("refused", "다른 전략이 같은 종목 SHORT 를 들고 있음"))
        else:
            got.append(_create(cx, rows, row, px))
        return True, ""
    _, lock_why = PL.with_open_lock(cx.r, go, wait_s=10)
    res, why = got[0] if got else ("refused", lock_why)
    if res in ("refused", "stopped"):
        row.status, row.instance_id, row.entry_price = "WAIT", None, None
        _note(cx, row, why)
        return
    row.status, row.entry_ts, row.entry_price, row.ref, row.note = "OPEN", cx.now, _D(px), max(_D(row.ref), _D(px)), None
    db.commit()
    cx.stat["opened"] += 1
    si, tp = _instance(cx, row.instance_id), px * (1 - N.tp_pct(_realized(rows), float(row.usdt)) / 100)
    cx.lines.append(f"🔴 {row.symbol} SHORT {row.stage}단계 {float(row.usdt):,.0f} USDT 진입 #{row.instance_id} {px:.6g} · {_stop_text(si, px)} · 익절 {tp:.6g}"
                    + ("" if res == "started" else f"\n   🚨 주문 결과 확인 필요: {why[:120]}"))
    if res == "started":
        _hand_over(cx, row, si)


def _order_add(cx: Ctx, rows: list, row, px: float, iid: int) -> None:
    """들고 있는 포지션에 더한다. 손절 판정과 겹치지 않게 엔진과 같은 잠금 안에서."""
    from app.core.redis_lock import RedisLockError, redis_lock
    from app.services.execution_service import EXTEND_ORIGIN
    from app.services.pump_flip_extend import SAME_TOL, _position, _rejected
    try:
        with redis_lock(cx.r, f"lock:strategy:{iid}:tp_sl", ttl_seconds=60, wait_timeout_seconds=10), \
             N.add_lock(cx.r, iid), \
             redis_lock(cx.r, f"lock:strategy:{iid}:emergency_close", ttl_seconds=60, wait_timeout_seconds=10):   # 화면의 청산도 이 사이에 끼지 못한다
            si = _instance(cx, iid)
            if si is None or si.status != "STAGE1_OPEN" or not si.current_position_qty or not si.avg_entry_price:
                return                                                      # 청산 중·익절 중 — 다음 회차가 정한다
            ex = cx.execs(si)
            before = _position(ex, si)
            if before is None or before[0] <= 0 or abs(before[0] / abs(_D(si.current_position_qty)) - 1) > SAME_TOL:
                return _note(cx, row, "거래소 수량과 기록이 달라 추가하지 않음")
            if not _claim(cx, row, qty0=before[0], instance_id=iid, entry_price=_D(px)):
                return
            err = None
            try:
                ex.add_position_now(iid, amount_usdt=_D(row.usdt), order_type="MARKET", mode="preserve", origin=EXTEND_ORIGIN)
            except Exception as e:                                          # noqa: BLE001
                err = e
                cx.db.rollback()
            if err is not None and _rejected(err):
                after = _position(ex, si)
                if after is not None and after[0] <= before[0]:    # 조금이라도 늘었으면 거절이 아니다
                    row.status, row.qty0, row.instance_id, row.entry_price = "WAIT", None, None, None
                    return _note(cx, row, f"추가 주문 거절 — {str(err).splitlines()[0][:120] if str(err) else type(err).__name__}")
            _settle(cx, rows, row)
    except RedisLockError:
        return                                                              # 엔진이 판정 중 — 다음 분에


def _try_wait(cx: Ctx, rows: list, row, holding: bool) -> None:
    if cx.now > int(row.expires_at):
        row.status = "EXPIRED"
        if row.stage == 1:
            _finish(rows, "진입가 안 옴")
        cx.lines.append(f"⌛ {row.symbol} {row.stage}단계 — 진입가 {float(row.trigger_price):.6g} 에 닿지 않아 이 신호는 버림")
        cx.db.commit()
        return
    if row.retry_at and cx.now < int(row.retry_at):
        return
    px = cx.price(row.symbol)
    if not N.reached(px, float(row.trigger_price)):
        return
    why = cx.blocked()
    if why:
        return _note(cx, row, why, retry=False)
    from app.services.pump_flip_live import confirmed_coin
    ok, why = confirmed_coin(cx.db, row.symbol)
    if not ok:
        return _note(cx, row, why)
    if holding:
        _order_add(cx, rows, row, px, _open_rows(rows)[0].instance_id)
    else:
        _order_new(cx, rows, row, px)


# ───────────── ④ 다음 단계 · 새 순환 ─────────────
def _wait_row(cx: Ctx, symbol: str, sig_ts: int, stage: int, sig_bar: int, ref: float, price: float, row=None, floor: float = 0.0):
    from app.models.newpeak_live_stage import NewpeakLiveStage as Row
    v = {"usdt": _D(cx.p["usdt"][stage - 1]), "status": "WAIT", "ref": _D(ref), "sig_bar": sig_bar, "signal_price": _D(price),
         "trigger_price": _D(max(floor, N.trigger_for(price, cx.p["up"][stage - 1]))), "edited": False, "expires_at": cx.now + int(cx.p["wait_h"] * L.H1),
         "retry_at": None, "note": None, "over": False, "exit_reason": None}
    if row is None:
        row = Row(symbol=symbol, signal_ts=sig_ts, stage=stage, **v)
        cx.db.add(row)
    else:
        for k, x in v.items():
            setattr(row, k, x)
    cx.db.commit()
    return row


def _obv_ok(cx: Ctx, sym: str, stage: int) -> bool:
    """Fix 605 — OBV 가 정한 만큼 되돌렸나(방금 마감된 4시간봉까지). 모르면 False = 이번에는 안 들어가고 다음 분에 다시 본다."""
    need = cx.p["obv"]
    if need == 0:
        return True
    if need is None:
        return False
    t = cx.now // L.H4 * L.H4 - L.H4
    d = _OBV.get((sym, t))
    if d is None:
        try:
            d = N.obv_drop(cx.bars4(sym, t - (N.OBV_BARS - 1) * L.H4), t)
        except Exception as e:                                              # noqa: BLE001 — 시세 조회 실패가 다른 종목을 막지 않게
            logger.warning("[%s] %s OBV 조회 실패: %s", N.FIX, sym, type(e).__name__)
        if d is not None:
            if len(_OBV) > 200:
                _OBV.clear()
            _OBV[(sym, t)] = d
    if d is not None and d * 100 >= need:
        return True
    if (sym, t, stage, d is None) not in _TOLD:
        if len(_TOLD) > 200:
            _TOLD.clear()
        _TOLD[(sym, t, stage, d is None)] = 1
        cx.lines.append(f"⏸ {sym} {stage}단계 신호 — " + (f"OBV 되돌림 {d * 100:.0f}% < 기준 {need:g}% (아직 버티는 중) · 진입 안 함" if d is not None else "OBV 를 계산하지 못해 기다림"))
    return False


def _next_stage(cx: Ctx, rows: list, holding: bool) -> None:
    done = [r for r in rows if r.status not in ("WAIT", "EXPIRED")]
    entered = [r for r in done if r.entry_ts is not None]
    if not done:                                                            # 들어간 단계가 없는 순환은 이어갈 것이 없다
        _finish(rows)
        cx.db.commit()
        return
    stage = max(r.stage for r in done) + 1
    if stage > 4 or not entered:
        return
    if any(r.status == "UNKNOWN" for r in done):                            # 결과를 모르는 추가가 있으면 새 돈을 넣지 않는다
        return
    last = entered[-1]
    since, ref = int(last.entry_ts), max(float(r.ref) for r in done)
    old = next((r for r in rows if r.stage == stage), None)                 # 버린 신호가 있으면 그 행을 다시 쓴다
    start = since // L.H4 * L.H4
    bars = cx.bars4(last.symbol, start - L.H4)
    fh = None
    if since > start and any(b["t"] == start and float(b["h"] or 0) > ref for b in bars):
        fh = cx.high_after(last.symbol, since)
        if fh is None:                                                      # 진입 전 고가인지 모르면 신호로 쓰지 않는다
            return
    gap, ready = cx.p["gap"][stage - 1], None not in cx.p["usdt"] + cx.p["up"] + cx.p["gap"] + [cx.p["wait_h"], cx.p["obv"]]
    sig = N.next_signal(bars, since, ref, float(last.entry_price), fh, gap or 0.0)
    if sig["go"] and ready and (old is None or sig["bar"] > int(old.sig_bar)):
        if not _obv_ok(cx, last.symbol, stage):                             # 거른 신호가 아래의 「대기끝」으로 넘어가지 않게 따로 끝낸다
            return
        row = _wait_row(cx, last.symbol, int(last.signal_ts), stage, sig["bar"], sig["ref"], sig["price"], old, N.floor_for(float(last.entry_price), gap))
        cx.lines.append(f"🔔 {row.symbol} {stage}단계 신호 — 새 최고점 {sig['ref']:.6g} 뒤 꺾임 · 앞 진입가 +{(sig['price'] / float(last.entry_price) - 1) * 100:.0f}% (기준 +{gap:g}%) · 진입가 {float(row.trigger_price):.6g} 이상 · {float(row.usdt):,.0f} USDT")
    elif not holding and cx.now - max(since, sig["anchor"] or 0) >= L.WAIT_H * L.H1:
        _finish(rows, "대기끝")
        rows[-1].exit_reason = rows[-1].exit_reason or "대기끝"
        cx.lines.append(f"⌛ {last.symbol} 30일 동안 새 최고점이 없어 순환 끝 · 합계 {_realized(rows):+,.2f} USDT")
        cx.db.commit()


def _cycles(db, key: tuple | None = None) -> list[list]:
    from sqlalchemy import select
    from app.models.newpeak_live_stage import NewpeakLiveStage as Row
    by: dict = {}
    q = select(Row).where(Row.over.is_(False)).order_by(Row.signal_ts, Row.symbol, Row.stage).execution_options(populate_existing=True)
    if key:
        q = q.where(Row.symbol == key[0], Row.signal_ts == key[1])
    for r in db.execute(q).scalars():
        by.setdefault((r.symbol, int(r.signal_ts)), []).append(r)
    return list(by.values())


def _enabled_since(db, key: str = N.S_MODE) -> int:
    from app.models.system_setting import SystemSetting
    row = db.get(SystemSetting, key, populate_existing=True)
    return _ms(row.updated_at) if row is not None and row.updated_at is not None else 1 << 62


def _first_signals(cx: Ctx) -> list[tuple[str, int, float, float]]:
    """켠 뒤에 난 새 첫 신호 [(종목, 순환 시각, 그때 최고가, 신호가)]."""
    from sqlalchemy import select
    from app.models.pump_flip_trade import PumpFlipTrade as Sh
    since = max(cx.now - N.FRESH_MS, _enabled_since(cx.db))
    if cx.p["early"]:                                                       # Fix 601 — 1번 신호 전 고점
        from app.workers import newpeak_early_scan as ES
        since = max(since, _enabled_since(cx.db, N.S_FIRST))
        cx.db.commit()                                                      # 조회하는 동안 DB 연결을 붙들지 않는다
        got = ES.signals(cx, since)
        return [] if cx.recheck() or not cx.p["early"] else got             # 조회하는 사이 끄거나 바꿨으면 버린다
    q = select(Sh).where(Sh.mode == L.MODES[0], Sh.entry_ts >= since).order_by(Sh.entry_ts, Sh.symbol)
    return [(s.symbol, int(s.signal_ts), float(s.hi7), float(s.entry_price)) for s in cx.db.execute(q).scalars()]


def _new_cycles(cx: Ctx, active: list[list]) -> None:
    """새 첫 신호를 순서대로 — 자리만큼."""
    from sqlalchemy import select
    from app.models.newpeak_live_stage import NewpeakLiveStage as Row
    from app.services.pump_flip_live import _mainnet_account_id
    room = cx.p["cap"] - len(active)
    if room <= 0 or cx.blocked():
        return
    db = cx.db
    acc = _mainnet_account_id(db)
    for sym, ts, ref, price in _first_signals(cx):
        if room <= 0:
            break
        if db.execute(select(Row.id).where(Row.symbol == sym, (Row.signal_ts == ts) | Row.over.is_(False)).limit(1)).scalar():
            continue
        if _held(cx, sym, acc) or not _obv_ok(cx, sym, 1):
            continue
        with N.cycle_lock(cx.r, sym, ts):
            row = _wait_row(cx, sym, ts, 1, ts, ref, price)
            room -= 1
            _try_wait(cx, [row], row, False)


def _settle_late(cx: Ctx, rows: list, row) -> None:
    """지난 회차에 못 끝낸 확정. 추가 주문이면 평단·익절을 바꾸므로 엔진과 같은 잠금 안에서."""
    from app.core.redis_lock import RedisLockError, redis_lock
    if row.qty0 is None:
        return _settle(cx, rows, row)
    try:
        with redis_lock(cx.r, f"lock:strategy:{int(row.instance_id)}:tp_sl", ttl_seconds=60, wait_timeout_seconds=10):
            _settle(cx, rows, row)
    except RedisLockError:
        return


def _one(cx: Ctx, rows: list) -> None:
    for r in rows:
        if r.status == "SENT" or r.status == "UNKNOWN" and _open_rows(rows):
            _settle_late(cx, rows, r)
    if any(r.status == "SENT" for r in rows):
        return
    holding = _sync_closed(cx, rows)
    cx.db.commit()
    if holding:
        _drop_stop(cx, rows)
    if rows[-1].over:
        return
    wait = next((r for r in rows if r.status == "WAIT"), None)
    if wait is None:
        _next_stage(cx, rows, holding)
        return
    if any(r.status == "UNKNOWN" for r in rows):                            # 결과를 모르는 추가가 풀리기 전에는 사람이 정한 진입가라도 새 돈 0
        return
    if holding and _instance(cx, _open_rows(rows)[0].instance_id).status != "STAGE1_OPEN":
        return
    _try_wait(cx, rows, wait, holding)


def run_newpeak_live_once(ctx=Ctx) -> dict:
    from app.core.redis_client import get_redis_client
    from app.core.redis_lock import RedisLockError
    r = get_redis_client()
    with SessionLocal() as db:
        cx = ctx(db, r, W._now_ms(), N.params(db))
        for sym, ts in [(c[0].symbol, int(c[0].signal_ts)) for c in _cycles(db)]:
            db.commit()
            try:
                with N.cycle_lock(r, sym, ts):                              # 화면의 수정·멈춤과 겹치지 않게 — 잡은 뒤 다시 읽는다
                    for rows in _cycles(db, (sym, ts)):
                        _one(cx, rows)
            except RedisLockError:
                continue
            except Exception as e:                                          # noqa: BLE001 — 한 종목 실패가 다른 종목을 막지 않게
                db.rollback()
                cx.stat["errors"].append(f"{sym}:{type(e).__name__}")
                logger.error("[%s] %s 처리 실패: %s", N.FIX, sym, type(e).__name__, exc_info=True)
        active = _cycles(db)
        if cx.p["ok"]:
            try:
                _new_cycles(cx, active)
            except Exception as e:                                          # noqa: BLE001
                db.rollback()
                cx.stat["errors"].append(f"new:{type(e).__name__}")
                logger.error("[%s] 새 순환 실패: %s", N.FIX, type(e).__name__, exc_info=True)
        cx.stat.update(mode=cx.p["mode"], ok=cx.p["ok"], why=cx.p["why"], active=len(_cycles(db)))
        if cx.lines:
            try:
                from app.services.notification_service import NotificationService
                NotificationService(db).send_system_alert(title="🪜 새 최고점 사다리 SHORT (실주문)", body="\n".join(cx.lines[:20]))
                db.commit()
            except Exception as e:                                          # noqa: BLE001
                db.rollback()
                logger.warning("[%s] 텔레그램 실패: %s", N.FIX, type(e).__name__)
    try:
        r.setex(LAST_KEY, 86_400, json.dumps({"at": cx.now, **cx.stat}))
    except Exception:                                                       # noqa: BLE001
        pass
    return cx.stat
