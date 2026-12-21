"""🔻 Fix 586 4시간봉 약세 다이버전스 감시 목록 (화면 왼쪽 맨 위 카드 · 읽기 전용 · 주문 없음).

  GET /bdiv/watch → {"at": 표를 만든 시각(ms), "rows": [...], "last": 마지막 회차 요약, "shadow": Fix 587 가상 2단계 SHORT}
"""
from __future__ import annotations

import json
import logging

from fastapi import APIRouter, Depends

from app.api.deps import get_current_user_id

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/bdiv", tags=["bdiv"])


@router.get("/watch")
def bdiv_watch(user_id: int = Depends(get_current_user_id)) -> dict:
    res: dict = {"at": None, "rows": [], "last": None}
    try:
        from app.core.redis_client import get_redis_client
        r = get_redis_client()
        b = json.loads(r.get("bdiv:board") or "null") or {}
        last = json.loads(r.get("bdiv:last") or "null")
        json.dumps([b, last], allow_nan=False)                            # NaN·inf 가 섞인 옛 값이면 응답이 500 이 되지 않게 버림
        res["at"], res["rows"], res["last"] = b.get("at"), b.get("rows") or [], last
    except Exception as e:  # noqa: BLE001 — 화면이 죽지 않게
        logger.warning("[Fix586] 감시 목록 조회 실패: %s", type(e).__name__)
    res["shadow"] = _shadow()
    return res


def _shadow() -> dict:
    """Fix 587 가상 2단계 SHORT — 열린 가상 포지션(평가손익 포함) + 최근 마감 50개 + 전체 누계. 주문 없음.
    깨진 기록 하나는 그것만 건너뛴다 · 읽기 자체가 실패하면 빈 값(화면이 죽지 않게)."""
    out: dict = {"open": [], "closed": [], "sum": None}
    try:
        from app.core.redis_client import get_redis_client
        from app.services import bdiv_short as S
        r = get_redis_client()
        for k in sorted({(x.decode() if isinstance(x, bytes) else x) for x in r.scan_iter(S.POS_KEY + "*")}):
            try:
                pos = json.loads(r.get(k) or "null")
                if not isinstance(pos, dict) or not pos.get("legs"):
                    continue
                row = {"symbol": pos.get("symbol"), "t": pos.get("t"), "e": pos.get("e"), "stage2": len(pos["legs"]) == 2,
                       "avg": S.avg_price(pos["legs"]), "mark": pos.get("mark"), "upnl": S.unrealized(pos),
                       "margin": S.margin_of(pos), "bars": pos.get("k")}
                json.dumps(row, allow_nan=False)
                out["open"].append(row)
            except Exception:  # noqa: BLE001 — 이 기록만
                continue
        for x in r.lrange(S.CLOSED_KEY, 0, 49):
            try:
                c = json.loads(x)
                row = {k: c.get(k) for k in ("symbol", "t", "e", "exit", "exit_t", "why", "pnl", "stage2", "margin")}
                json.dumps(row, allow_nan=False)
                out["closed"].append(row)
            except Exception:  # noqa: BLE001 — 이 기록만
                continue
        try:
            h = {(k.decode() if isinstance(k, bytes) else k): (v.decode() if isinstance(v, bytes) else v) for k, v in (r.hgetall(S.SUM_KEY) or {}).items()}
            if h.get("n"):
                sm = {"n": int(h["n"]), "win": int(h.get("win") or 0), "pnl": round(float(h.get("pnl") or 0), 2)}
                json.dumps(sm, allow_nan=False)
                out["sum"] = sm
        except Exception:  # noqa: BLE001 — 누계만 빈 값(목록은 그대로)
            out["sum"] = None
        json.dumps(out, allow_nan=False)
    except Exception as e:  # noqa: BLE001 — 화면이 죽지 않게
        logger.warning("[Fix587] 가상 SHORT 조회 실패: %s", type(e).__name__)
        out = {"open": [], "closed": [], "sum": None}
    return out
