"""🧭 Fix 608 기간별 팀 가상 계좌 — 화면용. 읽기만 한다."""
from __future__ import annotations

import time
from datetime import date, timedelta

from fastapi import APIRouter, Depends, HTTPException
from redis.exceptions import RedisError
from sqlalchemy.orm import Session

from app.api.deps import get_current_user_id, get_db

router = APIRouter(prefix="/horizon-team", tags=["horizon-team"])


@router.get("")
def board(db: Session = Depends(get_db), user_id: int = Depends(get_current_user_id)) -> dict:
    from app.core.redis_client import get_redis_client
    from app.services import horizon_team as T
    try:
        b = T.board(db, get_redis_client(), int(time.time() * 1000))
    except RedisError as e:
        raise HTTPException(503, "시간별 기록을 읽지 못했습니다") from e
    day = lambda d: str(date(1970, 1, 1) + timedelta(days=d))               # noqa: E731
    c = b["cfg"]
    return {"on": c["on"], "why": c["why"], "capital": c["capital"], "pct": c["pct"], "slots": c["slots"], "loss_pct": c["loss_pct"], "started": b["now"] >= T.START, "start": T.START,
            "equity": b["equity"], "cash": b["cash"], "unrealized": b["unrealized"], "ret_pct": (b["equity"] / c["capital"] - 1) * 100, "drawdown_pct": b["drawdown_pct"],
            "halted_at": b["halted_at"], "no_price": b["no_price"], "missing_days": [day(d) for d in b["missing"]],
            "parts": [{"name": T.NAMES[g], "pnl": b["parts"][g], "open": sum(h["group"] == g for h in b["open"]), **b["count"].get(g, {})} for g in (T.SHORT, T.MID, T.LONG)],
            "open": [{"symbol": h["symbol"], "side": "LONG" if h["side"] > 0 else "SHORT", "part": T.NAMES[h["group"]].split(" ")[0], "usdt": h["usdt"], "entry": h["entry"], "pnl": h["pnl"]} for h in b["open"]],
            "top": [{"symbol": s, "pnl": p} for s, p in b["top"]], "curve": [{"date": day(d), "cash": v} for d, v in b["curve"][-400:]]}
