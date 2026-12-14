"""급등 정점 SHORT · 돌파 LONG 그림자 현황 (Fix 500 · 화면 카드용, 읽기 전용 · 주문 없음).

  GET /pump-flip/status → 마지막 회차 · 지켜보는 종목(WATCH) · 열린 가상 포지션 전부 · 최근 마감 20건(마감 시각순) · 합계(마감 전부, DB 집계)
"""
from __future__ import annotations

import json
import logging

from fastapi import APIRouter, Depends
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.deps import get_current_user_id, get_db

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/pump-flip", tags=["pump-flip"])


def _f(x):
    return None if x is None else float(x)


@router.get("/status")
def pump_flip_status(db: Session = Depends(get_db), user_id: int = Depends(get_current_user_id)) -> dict:
    from app.models.pump_flip_trade import PumpFlipTrade
    res: dict = {"last": None, "last_retry": None, "board": None, "watching": [], "open": [], "recent": [], "summary": {}}
    try:
        from app.core.redis_client import get_redis_client
        r = get_redis_client()
        raw = r.get("pumpflip:last")
        res["last"] = json.loads(raw) if raw else None
        for key, name in (("pumpflip:last_retry", "last_retry"), ("pumpflip:watch", "board")):   # Fix 507 재시도 · Fix 506 감시 후보 표
            try:
                v = r.get(key)
                res[name] = json.loads(v) if v else None
            except ValueError:
                res[name] = None
        try:                                    # 🥇 Fix 547: 실주문 준비 상태는 주문 워커(매시 :02·:13)가 적는다
            o = json.loads(r.get("pumpflip:order_last") or "null")
            if o and res["last"]:
                res["last"]["live"] = "준비됨" if o.get("ready") else (o.get("why") or "?")
        except (ValueError, AttributeError):
            pass
        for k in r.scan_iter("pumpflip:state:*"):
            sym = (k.decode() if isinstance(k, bytes) else k).split(":", 2)[2]
            try:
                s = json.loads(r.get(k) or "{}")
            except ValueError:
                continue
            if s.get("mode") == "WATCH":
                res["watching"].append({"symbol": sym, "hi7": s.get("hi7"), "prior": s.get("prior"), "bars": s.get("bars"),
                                        "sig_t": s.get("sig_t")})
        res["watching"].sort(key=lambda x: -(x.get("sig_t") or 0))
    except Exception as e:  # noqa: BLE001 — 화면이 죽지 않게
        logger.warning("[pumpflip] 상태 조회 실패: %s", e)
    def _row(t) -> dict:
        return {"symbol": t.symbol, "side": t.side, "entry": _f(t.entry_price), "sl": _f(t.sl_price), "tp": _f(t.tp_price),
                "exit": _f(t.exit_price), "why": t.exit_reason, "roi": _f(t.roi_pct),
                "opened_at": t.opened_at.isoformat() if t.opened_at else None,
                "closed_at": t.closed_at.isoformat() if t.closed_at else None}
    base = (PumpFlipTrade.mode == "shadow",)
    res["open"] = [_row(t) for t in db.execute(select(PumpFlipTrade).where(*base, PumpFlipTrade.status == "OPEN")
                                               .order_by(PumpFlipTrade.opened_at.desc())).scalars()]
    res["recent"] = [_row(t) for t in db.execute(select(PumpFlipTrade).where(*base, PumpFlipTrade.status == "CLOSED")
                                                 .order_by(PumpFlipTrade.closed_at.desc()).limit(20)).scalars()]
    # 합계는 마감 전부를 DB 에서 집계 (건수 제한 없음)
    agg = db.execute(select(PumpFlipTrade.side, func.count(PumpFlipTrade.roi_pct), func.sum(PumpFlipTrade.roi_pct),
                            func.count(PumpFlipTrade.roi_pct).filter(PumpFlipTrade.roi_pct > 0), func.min(PumpFlipTrade.roi_pct))
                     .where(*base, PumpFlipTrade.status == "CLOSED").group_by(PumpFlipTrade.side)).all()
    res["summary"] = summarize_agg([(side, int(n or 0), _f(sm), int(w or 0), _f(mn)) for side, n, sm, w, mn in agg])
    res["tf"] = tf_families(db)
    return res


def tf_families(db: Session) -> dict:
    """🧪 Fix 509 1시간봉·일봉 그림자 가족 — 가족별 마지막 회차 · 열린 가상 포지션 · 마감 합계 (읽기 전용)."""
    from app.models.pump_flip_trade import PumpFlipTrade
    out: dict = {}
    for name, mode, prefix in (("1h", "shadow1h", "pumpflip1h"), ("1d", "shadow1d", "pumpflip1d")):
        fam: dict = {"last": None, "open": [], "summary": {}}
        try:
            from app.core.redis_client import get_redis_client
            raw = get_redis_client().get(f"{prefix}:last")
            fam["last"] = json.loads(raw) if raw else None
        except Exception:  # noqa: BLE001 — 화면이 죽지 않게
            pass
        rows = db.execute(select(PumpFlipTrade).where(PumpFlipTrade.mode == mode, PumpFlipTrade.status == "OPEN")
                          .order_by(PumpFlipTrade.opened_at.desc())).scalars()
        fam["open"] = [{"symbol": t.symbol, "side": t.side, "entry": _f(t.entry_price), "sl": _f(t.sl_price), "tp": _f(t.tp_price),
                        "opened_at": t.opened_at.isoformat() if t.opened_at else None} for t in rows]
        agg = db.execute(select(PumpFlipTrade.side, func.count(PumpFlipTrade.roi_pct), func.sum(PumpFlipTrade.roi_pct),
                                func.count(PumpFlipTrade.roi_pct).filter(PumpFlipTrade.roi_pct > 0), func.min(PumpFlipTrade.roi_pct))
                         .where(PumpFlipTrade.mode == mode, PumpFlipTrade.status == "CLOSED").group_by(PumpFlipTrade.side)).all()
        fam["summary"] = summarize_agg([(side, int(n or 0), _f(sm), int(w or 0), _f(mn)) for side, n, sm, w, mn in agg])
        out[name] = fam
    return out


def summarize_agg(rows: list[tuple]) -> dict:
    """(방향, 건수, 합계, 승, 최악) → 방향별·전체 요약 (순수 함수)."""
    out = {side: {"n": 0, "wins": 0, "sum": 0.0, "avg": None, "worst": None} for side in ("SHORT", "LONG")}
    for side, n, sm, w, mn in rows:
        if side not in out or not n:
            continue
        out[side] = {"n": n, "wins": w, "sum": round(sm or 0.0, 2), "avg": round((sm or 0.0) / n, 2), "worst": mn}
    out["ALL"] = {"n": out["SHORT"]["n"] + out["LONG"]["n"], "wins": out["SHORT"]["wins"] + out["LONG"]["wins"],
                  "sum": round(out["SHORT"]["sum"] + out["LONG"]["sum"], 2)}
    return out
