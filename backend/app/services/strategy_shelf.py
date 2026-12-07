"""🗄 Fix 528 (2026-12-08 사장님) — 자동매매 「사용 안 함(보관)」 전략 칸.

사장님 verbatim: "사용하지 않을 전략은 완전히 off 상태로 별도로 관리하고 사용가능한 전략만 자동매매 전략에 남겨두고
전체사용유무를 관리 할수 있게 해주고 자동매매에서도 개별적으로 사용유무를 관리 할수 있게 해줘
모두 사용으로 on을 해도 개별적으로 off 해서 관리할수 있어야 해"

세 층 (실효 = 셋 다 통과해야 주문):
  ① 전체 사용   = auto_trading_halt (기존 Fix 371 · 화면 이름만 「전체 사용」) — 켜도 아래 ②③ 은 그대로
  ② 개별 사용   = 줄마다 켜기 칸(기존 gate: mode3 off|shadow|on · switch 0|1) — 전체를 켜도 끈 줄은 꺼진 채
  ③ 보관(이 모듈) = 줄을 관제실 목록에서 「🗄 사용 안 함」 칸으로 옮긴다
       · 보관할 때 켜기 칸을 끔으로 쓴다(그림자 기록도 멈춤 = 완전히 off)
       · 보관된 줄의 켜기 칸은 관제실 저장·일괄로 바꿀 수 없다(먼저 「다시 사용」)
       · 자동 가족이면 전략 생성 관문(auto_family_registry.check)이 보관을 보고 막는다 — 켜기 칸이 없는 가족(게이트만)도 막힌다
       · 「다시 사용」은 목록에서만 뺀다 — 켜기 칸은 끔 그대로(켜는 것은 사장님이 줄에서 따로, CLAUDE.md 2)

설정 키 auto_strategy_shelf = 줄 id JSON 배열 (줄 id = auto_control.line_id: 가족키 또는 켜기 칸 키).
남는 위험(감사 지적, 받아들임): 관제실 저장(apply)이 보관 목록을 읽은 직후 같은 줄을 다른 창에서 보관하면 저장이 끈 칸을 다시 쓸 수 있다
  — 1인 화면이라 드물고, 가족이 있는 줄은 생성 관문이 보관을 다시 보고 막는다.
이미 열린 포지션은 건드리지 않는다(청산·TP·손절·다음 단계는 그대로) — 막는 것은 새 전략 생성뿐.
"""
from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from typing import Any

logger = logging.getLogger(__name__)

FIX = "Fix528"
KEY = "auto_strategy_shelf"
MAX_IDS = 200
MAX_LEN = 80
OFF_WORDS = ("0", "off", "false", "no")


def parse(raw: Any) -> list[str]:
    """설정 문자열 → 정렬·중복 없는 id 목록. 행 없음/빈 값 = []. 손상(JSON 아님·배열 아님) = ValueError."""
    if raw is None or not str(raw).strip():
        return []
    v = json.loads(str(raw))
    if not isinstance(v, list):
        raise ValueError(f"{KEY}: JSON 배열이 아닙니다")
    return normalize(v)


def normalize(ids) -> list[str]:
    out = sorted({str(x).strip() for x in ids if isinstance(x, str) and str(x).strip() and len(str(x).strip()) <= MAX_LEN})
    if len(out) > MAX_IDS:
        raise ValueError(f"{KEY}: {MAX_IDS}개를 넘습니다")
    return out


def _raw(db) -> str | None:
    from app.models.system_setting import SystemSetting
    row = db.get(SystemSetting, KEY)
    return None if row is None else row.value


def read(db) -> set[str]:
    """보관된 줄 id. 손상·읽기 실패는 예외 — 호출자가 판단한다."""
    return set(parse(_raw(db)))


def is_shelved(db, line: str | None) -> bool:
    """이 줄(가족키)이 보관됐나. 읽기 실패·손상 = True (막음, fail-closed — 자본이 나가는 판정)."""
    if not line:
        return False
    try:
        return str(line) in read(db)
    except Exception as e:  # noqa: BLE001
        logger.warning("[%s] %s 읽기 실패 = 보관으로 봄(막음): %s", FIX, KEY, e)
        return True


def gate_off_value(kind: str) -> str | None:
    """켜기 칸을 끄는 값. 끌 수 없는 칸(gate3 = 차트 게이트, 없음) = None — 가족 관문이 막는다."""
    return "off" if kind == "mode3" else ("0" if kind == "switch" else None)


def gate_is_off(kind: str, value: Any) -> bool:
    v = str(value if value is not None else "").strip().lower()
    return v == "off" if kind == "mode3" else (v in OFF_WORDS if kind == "switch" else False)


def _lines() -> dict:
    from app.services.auto_control import line_id, panels
    return {line_id(p): p for p in panels()}


def _put(db, key: str, value: str, user_id: int | None, desc: str) -> None:
    """commit 없이 한 칸 쓰기 (호출자가 한 번에 commit)."""
    from app.models.system_setting import SystemSetting
    row = db.get(SystemSetting, key)
    if row is None:
        db.add(SystemSetting(key=key, value=value, updated_by=user_id, description=desc))
    else:
        row.value = value
        row.updated_at = datetime.now(timezone.utc)
        if user_id is not None:
            row.updated_by = user_id
        row.description = desc


def _lock(db) -> None:
    """보관 목록 갱신 직렬화 — Postgres 트랜잭션 잠금(commit 까지). 다른 DB(시험)는 잠금 없이."""
    try:
        bind = db.get_bind()
        if getattr(getattr(bind, "dialect", None), "name", "") == "postgresql":
            from sqlalchemy import text
            db.execute(text("SELECT pg_advisory_xact_lock(:k)"), {"k": 528_000_528})
    except Exception as e:  # noqa: BLE001
        logger.warning("[%s] 잠금 실패 — 진행하지 않음: %s", FIX, type(e).__name__)
        raise


def _commit_or_rollback(db) -> None:
    try:
        db.commit()
    except Exception:
        db.rollback()
        raise


def archive(db, line: str, user_id: int | None = None) -> dict:
    """줄 하나 보관 — 켜기 칸 끔 + 목록 추가를 한 번에(commit 하나). 모르는 줄 = ValueError."""
    return archive_many(db, [line], user_id)


def archive_many(db, lines: list[str], user_id: int | None = None) -> dict:
    known = _lines()
    bad = [x for x in lines if x not in known]
    if bad:
        raise ValueError(f"모르는 전략 줄입니다: {', '.join(bad[:5])}")
    _lock(db)                                          # 동시 보관끼리 목록 유실 방지 (교차 감사)
    cur = read(db)                                     # 손상이면 여기서 ValueError — 덮어쓰지 않는다
    desc = f"자동매매 관제실 보관 ({FIX})"
    turned_off = []
    try:
        for x in lines:
            g = known[x].gate
            off = gate_off_value(g.kind) if g is not None else None
            if off is not None:
                _put(db, g.key, off, user_id, desc)
                turned_off.append(g.key)
        new = normalize(sorted(cur | set(lines)))
        _put(db, KEY, json.dumps(new, ensure_ascii=False), user_id, desc)
        _commit_or_rollback(db)
    except Exception:
        try:
            db.rollback()
        except Exception:  # noqa: BLE001
            pass
        raise
    logger.warning("[%s] 보관 %s (켜기 칸 끔 %s · user=%s)", FIX, lines, turned_off, user_id)
    return {"archived": sorted(set(lines)), "gates_off": turned_off, "shelf": new}


def restore(db, line: str, user_id: int | None = None) -> dict:
    """목록에서만 뺀다 — 켜기 칸은 끔 그대로."""
    _lock(db)
    cur = read(db)
    if line not in cur:
        raise ValueError(f"보관돼 있지 않은 줄입니다: {line}")
    new = normalize(sorted(cur - {line}))
    _put(db, KEY, json.dumps(new, ensure_ascii=False), user_id, f"자동매매 관제실 다시 사용 ({FIX})")
    _commit_or_rollback(db)
    logger.warning("[%s] 다시 사용 %s (켜기 칸은 끔 그대로 · user=%s)", FIX, line, user_id)
    return {"restored": line, "shelf": new}


def off_lines(db) -> list[str]:
    """지금 켜기 칸이 꺼진 줄(mode3 off · switch 0, 행 없으면 기본값으로 판단) 중 아직 보관 안 된 것."""
    from app.services.auto_control_state import _rows
    known = _lines()
    vals = _rows(db, [p.gate.key for p in known.values() if p.gate is not None])
    cur = read(db)
    out = []
    for lid, p in known.items():
        g = p.gate
        if lid in cur or g is None or g.kind not in ("mode3", "switch"):
            continue
        v = vals.get(g.key)
        if gate_is_off(g.kind, g.default if v in (None, "") else v):
            out.append(lid)
    return sorted(out)


def archive_off(db, user_id: int | None = None) -> dict:
    """꺼진 줄만 한꺼번에 보관 (켜진·그림자 줄은 건드리지 않는다)."""
    lines = off_lines(db)
    if not lines:
        return {"archived": [], "gates_off": [], "shelf": sorted(read(db))}
    return archive_many(db, lines, user_id)


def shelved_gate_keys(db) -> dict[str, str]:
    """보관된 줄의 켜기 칸 키 → 줄 id (저장·일괄 거부용). 읽기 실패는 예외."""
    cur = read(db)
    return {p.gate.key: lid for lid, p in _lines().items() if lid in cur and p.gate is not None}
