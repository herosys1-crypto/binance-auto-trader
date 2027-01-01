"""🧭 Fix 608 기간별 팀 가상 계좌 — 시간마다 잔액 한 줄 기록(Redis). 🚫 주문 없음 · DB 쓰기 없음. 계산 = services/horizon_team.py.

기록이 있어야 하루 안의 낙폭과 총 손실 한도를 볼 수 있다. 기록이 없어져도 확정 잔액은 DB 기록에서 그대로 다시 나온다.
"""
from __future__ import annotations

import json
import time

from app.core.database import SessionLocal
from app.core.redis_client import get_redis_client
from app.services import horizon_team as T

H1 = 3_600_000


def run_horizon_team_once(now: int | None = None) -> dict:
    now = int(time.time() * 1000) if now is None else now
    if now < T.START:
        return {"skipped": "시작 전"}
    r = get_redis_client()
    with SessionLocal() as db:
        if not T.load_config(db)["on"]:
            return {"skipped": "off"}
        b = T.board(db, r, now)
    r.hset(T.snap_key(b["cfg"]), str(now // H1 * H1), json.dumps({"at": now, "eq": round(b["equity"], 6), "cash": round(b["cash"], 6), "miss": len(b["no_price"])}))
    return {"skipped": None, "equity": b["equity"]}
