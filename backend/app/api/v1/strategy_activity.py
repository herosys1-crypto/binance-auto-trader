"""📨 전략 인스턴스 줄 아래 「최근 텔레그램 · 진행」 + 그림자 가족 진행 (Fix 517 · 읽기 전용 · 주문 없음).

사장님 2026-12-07 「Fix 515 (급등 초입 LONG) 과 Fix 516 (진입 뒤 관리) 등 모든 전략이 진행되면 전략 인스턴스에
텔레그램에 전달할 내용과 진행되는 내용을 표시해줘 개별 인스턴스의 줄간을 늘려서라도 … 간략하게」.

  GET /strategy-activity?ids=1,2,3
    → notes: {인스턴스 id: [{at, title, line, ok}] 최근 3건(7일)} — notifications 표(텔레그램 보낸 기록) 그대로
      mgr:   급등 정점 관리 현황판(pumpmgr:board) 줄 — 화면이 실주문 인스턴스(가족 pumpflip)와 종목·방향으로 맞춘다
      shadow: 인스턴스가 없는 그림자 가족의 열린 가상 포지션 + 그 종목이 들어간 최근 그림자 알림 한 줄
"""
from __future__ import annotations

import json
import logging
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.deps import get_current_user_id, get_db

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/strategy-activity", tags=["strategy-activity"])

MAX_IDS = 300
NOTES_PER_ID = 2
NOTE_DAYS = 7
SHADOW_NOTE_HOURS = 72
LINE_MAX = 120

# 그림자 가족 이름 (pump_flip_trades.mode → 화면 이름). 추가 행(add/pyr/cut)은 1차 줄에 붙여 보여준다.
SHADOW_MODES = {
    "shadow": "급등 정점 4H", "shadow4x": "급등 정점 4H 완화", "shadow1h": "급등 정점 1H", "shadow1d": "급등 정점 일봉",
    "prepump": "급등 초입 LONG",
}
CHILD_MODES = {"add4h": ("shadow", "불리 추가"), "add4x": ("shadow4x", "불리 추가"),
               "pyr4h": ("shadow", "유리 추가"), "pyr4x": ("shadow4x", "유리 추가")}


def parse_ids(raw: str | None) -> list[int]:
    """"1,2,x,3" → [1, 2, 3] (숫자 아님·음수 버림 · 중복 제거 · 최대 MAX_IDS)."""
    out: list[int] = []
    for p in str(raw or "").split(","):
        p = p.strip()
        if p.isdigit() and int(p) > 0 and int(p) not in out:
            out.append(int(p))
        if len(out) >= MAX_IDS:
            break
    return out


def note_line(body: str | None, limit: int = LINE_MAX) -> str:
    """알림 본문 → 화면용 한 줄 (빈 줄·발송 오류 꼬리 빼고 첫 두 줄을 « · » 로 이음, 길면 자름)."""
    text = str(body or "").split("[send_error", 1)[0]
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    s = " · ".join(lines[:2])
    return s if len(s) <= limit else s[: limit - 1] + "…"


def symbol_line(body: str | None, symbol: str, limit: int = LINE_MAX) -> str | None:
    """그림자 알림(여러 종목 묶음)에서 그 종목이 들어간 첫 줄만."""
    for ln in str(body or "").split("[send_error", 1)[0].splitlines():
        if symbol and symbol in ln:
            s = ln.strip()
            return s if len(s) <= limit else s[: limit - 1] + "…"
    return None


def _iso(dt) -> str | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.isoformat()


def _f(x):
    return None if x is None else float(x)


def group_notes(rows, per_id: int = NOTES_PER_ID) -> dict[int, list[dict]]:
    """(id, title, body, created_at, status) 최신순 → id 별 최근 per_id 건."""
    out: dict[int, list[dict]] = {}
    for sid, title, body, at, status in rows:
        lst = out.setdefault(int(sid), [])
        if len(lst) < per_id:
            lst.append({"at": _iso(at), "title": note_line(title, 80), "line": note_line(body), "ok": status == "SENT"})
    return out


def _redis_json(r, key):
    try:
        v = r.get(key)
        return json.loads(v) if v else None
    except Exception:  # noqa: BLE001 — 화면이 죽지 않게
        return None


@router.get("")
def strategy_activity(ids: str | None = Query(None), db: Session = Depends(get_db),
                      user_id: int = Depends(get_current_user_id)) -> dict:
    from app.models.notification import Notification
    from app.models.pump_flip_trade import PumpFlipTrade
    from app.models.strategy_instance import StrategyInstance

    res: dict = {"notes": {}, "mgr": [], "shadow": [], "at": datetime.now(timezone.utc).isoformat()}
    want = parse_ids(ids)
    if want:
        own = [i for (i,) in db.execute(select(StrategyInstance.id).where(
            StrategyInstance.id.in_(want), StrategyInstance.user_id == user_id)).all()]
        if own:
            since = datetime.now(timezone.utc) - timedelta(days=NOTE_DAYS)
            # 인스턴스마다 최근 NOTES_PER_ID 건 (한 인스턴스 알림이 많아도 다른 인스턴스 줄이 비지 않게 · pair 검토)
            rn = func.row_number().over(partition_by=Notification.strategy_instance_id,
                                        order_by=(Notification.created_at.desc(), Notification.id.desc())).label("rn")
            sub = (select(Notification.strategy_instance_id.label("sid"), Notification.title, Notification.body,
                          Notification.created_at, Notification.send_status, rn)
                   .where(Notification.strategy_instance_id.in_(own), Notification.created_at >= since).subquery())
            rows = db.execute(select(sub.c.sid, sub.c.title, sub.c.body, sub.c.created_at, sub.c.send_status)
                              .where(sub.c.rn <= NOTES_PER_ID).order_by(sub.c.created_at.desc())).all()
            res["notes"] = {str(k): v for k, v in group_notes(rows).items()}

    r = None
    try:
        from app.core.redis_client import get_redis_client
        r = get_redis_client()
    except Exception:  # noqa: BLE001
        r = None
    board = _redis_json(r, "pumpmgr:board") if r is not None else None
    board = board if isinstance(board, dict) else {}                         # 깨진 값이면 빈 현황판 (pair 검토)
    rows_raw = board.get("rows")
    mgr_rows = [x for x in rows_raw if isinstance(x, dict)] if isinstance(rows_raw, list) else []
    res["mgr"] = [x for x in mgr_rows if x.get("mode") == "shadow"]          # 실주문과 같은 4H 판정 줄만 인스턴스에 붙인다

    # 그림자 가족 — 열린 가상 포지션 (인스턴스 없음)
    opens = db.execute(select(PumpFlipTrade).where(PumpFlipTrade.status == "OPEN",
                                                   PumpFlipTrade.mode.in_(list(SHADOW_MODES) + list(CHILD_MODES)))
                       .order_by(PumpFlipTrade.opened_at.desc())).scalars().all()   # 열린 가상 포지션 전부(수십 건) — 잘라서 빠지지 않게
    kids: dict[tuple, list[str]] = {}
    for t in opens:
        if t.mode in CHILD_MODES:
            base_mode, name = CHILD_MODES[t.mode]
            kids.setdefault((base_mode, t.symbol, t.side, int(t.signal_ts)), []).append(f"{name} {float(t.entry_price):.6g}")
    mgr_by = {(x.get("mode"), x.get("sym"), x.get("side")): x for x in mgr_rows}
    since = datetime.now(timezone.utc) - timedelta(hours=SHADOW_NOTE_HOURS)
    sys_notes = db.execute(select(Notification.title, Notification.body, Notification.created_at)
                           .where(Notification.strategy_instance_id.is_(None), Notification.created_at >= since,
                                  Notification.title.like("%그림자%"))
                           .order_by(Notification.created_at.desc()).limit(300)).all()
    for t in opens:
        if t.mode not in SHADOW_MODES:
            continue
        item = {"fam": SHADOW_MODES[t.mode], "mode": t.mode, "symbol": t.symbol, "side": t.side,
                "entry": _f(t.entry_price), "sl": _f(t.sl_price), "tp": _f(t.tp_price), "opened_at": _iso(t.opened_at),
                "kids": kids.get((t.mode, t.symbol, t.side, int(t.signal_ts)), []),
                "mgr": mgr_by.get((t.mode, t.symbol, t.side)), "note": None}
        for title, body, at in sys_notes:
            ln = symbol_line(body, t.symbol)
            if ln:
                item["note"] = {"at": _iso(at), "title": note_line(title, 80), "line": ln}
                break
        res["shadow"].append(item)
    return res
