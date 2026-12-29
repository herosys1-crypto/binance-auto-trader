"""🧺 Fix 603 분산 묶음 — 화면용 (지금 상태 · 손익 · 가상 성적). 읽기만 한다."""
from __future__ import annotations

import json
from datetime import date, timedelta

from fastapi import APIRouter, Depends
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.deps import get_current_user_id, get_db

router = APIRouter(prefix="/bundle-live", tags=["bundle-live"])


@router.get("")
def board(db: Session = Depends(get_db), user_id: int = Depends(get_current_user_id)) -> dict:
    from app.core.redis_client import get_redis_client
    from app.models.bundle_live import BundleDay, BundleOrder, BundleRun
    from app.services import bundle_live as V
    p = V.params(db)
    try:
        last = json.loads(get_redis_client().get("bundle:last") or "null")
    except Exception:  # noqa: BLE001
        last = None
    run = db.execute(select(BundleRun).order_by(BundleRun.id.desc()).limit(1)).scalar_one_or_none()
    days = db.execute(select(BundleDay).order_by(BundleDay.day.desc()).limit(400)).scalars().all()
    rets = [float(d.paper_ret) for d in reversed(days) if d.paper_ret is not None]
    out = {"mode": p["mode"], "ready": p["ready"], "why": p["why"], "capital": p["capital"], "loss": p["loss"], "mult": p["mult"], "last": last, "paper": V.curve(rets), "run": None, "today": None}
    if days:
        d = days[0]
        top = sorted(d.weights.items(), key=lambda x: -abs(x[1]))[:10]
        out["today"] = {"date": str(date(1970, 1, 1) + timedelta(days=d.day)), "status": d.status, "long": sum(w > 0 for w in d.weights.values()), "short": sum(w < 0 for w in d.weights.values()),
                        "gross": d.info.get("gross"), "net": d.info.get("net"), "share": d.info.get("share"), "top": [{"symbol": s, "pct": round(w * 100, 2)} for s, w in top]}
    if run is not None:
        own = V.ledger(db, run.account_id)
        bad = db.execute(select(BundleOrder.status, func.count()).where(BundleOrder.run_id == run.id, BundleOrder.status.in_(("REJECTED", "LOST", "EXPIRED", "SENT"))).group_by(BundleOrder.status)).all()
        out["run"] = {"account_id": run.account_id, "started_at": run.started_at.isoformat(), "start_equity": float(run.start_equity), "realized": float(run.realized), "unrealized": float(run.unrealized),
                      "pnl": float(run.realized) + float(run.unrealized), "positions": len(own), "stop_reason": run.stop_reason, "stopped": run.stopped_at is not None, "problems": {a: b for a, b in bad}}
    return out
