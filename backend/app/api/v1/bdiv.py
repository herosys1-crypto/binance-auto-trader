"""🔻 Fix 586 4시간봉 약세 다이버전스 감시 목록 (화면 왼쪽 맨 위 카드 · 읽기 전용 · 주문 없음).

  GET /bdiv/watch → {"at": 표를 만든 시각(ms), "rows": [...], "last": 마지막 회차 요약}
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
    return res
