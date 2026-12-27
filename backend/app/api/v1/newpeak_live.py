"""🪜 Fix 599 새 최고점 사다리 실주문 — 화면용 (진입가 고치기 · 순환 끝내기 · 단계별 성적). 주문은 내지 않는다(워커가 낸다)."""
from __future__ import annotations

import json
import math
import time
from contextlib import contextmanager

from fastapi import APIRouter, Body, Depends, HTTPException
from sqlalchemy.orm import Session

from app.api.deps import get_current_user_id, get_db

router = APIRouter(prefix="/newpeak-live", tags=["newpeak-live"])


def _row(r) -> dict:
    f = lambda x: None if x is None else float(x)      # noqa: E731
    return {"stage": r.stage, "usdt": f(r.usdt), "status": r.status, "signal_price": f(r.signal_price), "trigger_price": f(r.trigger_price), "edited": bool(r.edited),
            "expires_at": int(r.expires_at), "instance_id": r.instance_id, "entry_price": f(r.entry_price), "entry_ts": r.entry_ts, "exit_ts": r.exit_ts,
            "pnl": f(r.pnl), "exit_reason": r.exit_reason, "note": r.note}


@router.get("")
def board(db: Session = Depends(get_db), user_id: int = Depends(get_current_user_id)) -> dict:
    from sqlalchemy import select
    from app.core.redis_client import get_redis_client
    from app.models.newpeak_live_stage import NewpeakLiveStage as Row
    from app.services import newpeak_live as N
    rows = db.execute(select(Row).order_by(Row.signal_ts, Row.symbol, Row.stage)).scalars().all()
    by: dict = {}
    for r in rows:
        by.setdefault((r.symbol, int(r.signal_ts)), []).append(r)
    cyc = [{**N.cycle_view(v), "rows": [_row(r) for r in v]} for v in by.values()]
    p = N.params(db)
    try:
        last = json.loads(get_redis_client().get("npl:last") or "null")
    except Exception:  # noqa: BLE001
        last = None
    return {"ok": p["ok"], "why": p["why"], "cap": p["cap"], "usdt": p["usdt"], "last": last, "active": [c for c in cyc if not c["over"]],
            "done": [c for c in cyc if c["over"] and c["stage"] > 0][-20:][::-1], "summary": N.summary(rows, p["gap"])}


@contextmanager
def _cycle(db, payload: dict):
    """워커와 겹치지 않게 순환을 잠그고 그 행들을 읽는다."""
    from sqlalchemy import select
    from app.core.redis_client import get_redis_client
    from app.core.redis_lock import RedisLockError
    from app.models.newpeak_live_stage import NewpeakLiveStage as Row
    from app.services.newpeak_live import cycle_lock
    try:
        sym, ts = str(payload["symbol"]), int(payload["signal_ts"])
    except (KeyError, TypeError, ValueError):
        raise HTTPException(status_code=400, detail="종목과 순환이 필요합니다") from None
    busy = HTTPException(status_code=409, detail="지금 주문을 처리하는 중입니다 — 1분 뒤 다시 해 주세요")
    db.commit()
    try:
        with cycle_lock(get_redis_client(), sym, ts, 5):
            rows = db.execute(select(Row).where(Row.symbol == sym, Row.signal_ts == ts, Row.over.is_(False)).order_by(Row.stage)
                              .execution_options(populate_existing=True)).scalars().all()
            if not rows:
                raise HTTPException(status_code=404, detail="진행 중인 순환이 아닙니다")
            if any(r.status == "SENT" for r in rows):
                raise busy
            yield rows
    except RedisLockError:
        raise busy from None


def _flip(db, row, was: str, **vals) -> None:
    """상태가 그대로일 때만 바꾼다(잠금이 만료된 경우의 두 번째 방어)."""
    from sqlalchemy import update
    from app.models.newpeak_live_stage import NewpeakLiveStage as Row
    if db.execute(update(Row).where(Row.id == row.id, Row.status == was).values(**vals)).rowcount != 1:
        db.rollback()
        raise HTTPException(status_code=409, detail="그 사이 주문이 나갔습니다 — 화면을 새로 고친 뒤 다시 확인해 주세요")


@router.post("/price")
def set_price(payload: dict = Body(...), db: Session = Depends(get_db), user_id: int = Depends(get_current_user_id)) -> dict:
    """{"symbol","signal_ts","trigger_price"} — 다음 단계 진입가를 정한다. 신호 전이어도 된다(그 가격에 닿으면 신호 없이 진입)."""
    from decimal import Decimal
    from app.models.newpeak_live_stage import NewpeakLiveStage as Row
    from app.services import newpeak_live as N
    with _cycle(db, payload) as rows:
        if any(r.status == "UNKNOWN" for r in rows):
            raise HTTPException(status_code=409, detail="결과를 모르는 추가 주문이 있어 다음 단계를 정할 수 없습니다 — 바이낸스에서 수량을 확인해 주세요")
        try:
            px = float(payload.get("trigger_price"))
        except (TypeError, ValueError):
            px = math.nan
        wait = next((r for r in rows if r.status == "WAIT"), None)
        entered = [r for r in rows if r.entry_ts is not None]
        base = float(wait.signal_price if wait else entered[-1].entry_price or 0) if (wait or entered) else 0.0
        if not (math.isfinite(px) and base > 0 and base / 2 <= px <= base * 6):
            raise HTTPException(status_code=400, detail=f"진입가가 기준가 {base:.6g} 의 절반~6배 밖입니다")
        until = int(time.time() * 1000) + N.EDIT_DAYS * 86_400_000
        vals = {"trigger_price": Decimal(str(px)), "edited": True, "expires_at": until, "retry_at": None, "note": None}
        if wait is not None:
            _flip(db, wait, "WAIT", **vals)
            stage = wait.stage
        else:
            stage = max(r.stage for r in rows if r.status != "EXPIRED") + 1
            if stage > 4:
                raise HTTPException(status_code=400, detail="4단계까지 다 들어갔습니다")
            usdt = N.params(db)["usdt"][stage - 1]
            if usdt is None:
                raise HTTPException(status_code=400, detail=f"{stage}단계 금액 설정이 잘못됐습니다")
            vals.update(usdt=Decimal(str(usdt)), status="WAIT", ref=entered[-1].ref, signal_price=Decimal(str(base)), exit_reason=None)
            old = next((r for r in rows if r.stage == stage), None)
            if old is not None:
                _flip(db, old, "EXPIRED", sig_bar=0, **vals)
            else:
                db.add(Row(symbol=rows[0].symbol, signal_ts=rows[0].signal_ts, stage=stage, sig_bar=0, over=False, **vals))
        db.commit()
    return {"stage": stage, "trigger_price": px}


@router.post("/end")
def end_cycle(payload: dict = Body(...), db: Session = Depends(get_db), user_id: int = Depends(get_current_user_id)) -> dict:
    """{"symbol","signal_ts"} — 다음 단계를 더 하지 않는다. 들고 있는 포지션은 건드리지 않는다(손절·익절 계속)."""
    from sqlalchemy import update
    from app.models.newpeak_live_stage import NewpeakLiveStage as Row
    from app.services import newpeak_live as N
    with _cycle(db, payload) as rows:
        held = any(r.status in ("OPEN", "UNKNOWN") for r in rows)
        wait = next((r for r in rows if r.status == "WAIT"), None)
        sym, ts = rows[0].symbol, rows[0].signal_ts
        if wait is not None:
            _flip(db, wait, "WAIT", status="EXPIRED", sig_bar=1 << 62, exit_reason=N.HUMAN_STOP)
        elif held:
            stage, last = max(r.stage for r in rows if r.status != "EXPIRED") + 1, rows[-1]
            old = next((r for r in rows if r.stage == stage), None)
            if old is not None:
                _flip(db, old, "EXPIRED", sig_bar=1 << 62, exit_reason=N.HUMAN_STOP)
            elif stage <= 4:                                                # 다음 단계 자리를 「멈춤」으로 채워 신호가 나도 열리지 않게
                db.add(Row(symbol=sym, signal_ts=ts, stage=stage, usdt=0, status="EXPIRED", ref=last.ref, sig_bar=1 << 62, signal_price=last.signal_price,
                           trigger_price=last.trigger_price, expires_at=0, exit_reason=N.HUMAN_STOP))
        if not held:
            db.execute(update(Row).where(Row.symbol == sym, Row.signal_ts == ts).values(over=True))
        db.commit()
    return {"held": held}
