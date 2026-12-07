"""🗄 Fix 528 — 자동매매 「사용 안 함(보관)」 전략 칸."""
from __future__ import annotations

import json

import pytest
from fastapi import HTTPException

from app.services import auto_control as AC
from app.services import auto_family_registry as AFR
from app.services import strategy_shelf as S


@pytest.fixture()
def db():
    from sqlalchemy import BigInteger, create_engine
    from sqlalchemy.ext.compiler import compiles
    from sqlalchemy.orm import sessionmaker
    from app.models.system_setting import SystemSetting

    @compiles(BigInteger, "sqlite")
    def _bi(t, c, **kw):   # noqa: ANN001
        return "INTEGER"
    eng = create_engine("sqlite+pysqlite:///:memory:", future=True)
    SystemSetting.__table__.create(eng)
    with sessionmaker(eng, future=True)() as s:
        yield s


def _val(db, key):
    from app.models.system_setting import SystemSetting
    r = db.get(SystemSetting, key)
    return None if r is None else r.value


def _set(db, key, v):
    from app.services.system_settings_service import SystemSettingsService
    SystemSettingsService(db).set(key, v)


LINES = {AC.line_id(p): p for p in AC.panels()}
MODE3 = next(i for i, p in LINES.items() if p.gate and p.gate.kind == "mode3" and p.fam)
SWITCH = next(i for i, p in LINES.items() if p.gate and p.gate.kind == "switch" and p.fam)
GATE3 = next(i for i, p in LINES.items() if p.gate and p.gate.kind == "gate3")


def test_parse_normalize_and_corrupt():
    assert S.parse(None) == [] and S.parse(" ") == []
    assert S.parse('["b","a","a",3," c "]') == ["a", "b", "c"]
    with pytest.raises(ValueError):
        S.parse('{"a":1}')
    with pytest.raises(ValueError):
        S.parse("not json")
    with pytest.raises(ValueError):
        S.normalize([f"x{i}" for i in range(201)])


def test_is_shelved_fail_closed(db):
    assert S.is_shelved(db, "pumpflip") is False and S.is_shelved(db, None) is False
    _set(db, S.KEY, "{broken")
    assert S.is_shelved(db, "pumpflip") is True                  # 손상 = 막음


def test_archive_turns_gate_off_and_registry_blocks(db, monkeypatch):
    p = LINES[MODE3]
    _set(db, p.gate.key, "on")
    out = S.archive(db, MODE3, user_id=1)
    assert _val(db, p.gate.key) == "off" and MODE3 in json.loads(_val(db, S.KEY)) and out["gates_off"] == [p.gate.key]
    sw = LINES[SWITCH]
    S.archive(db, SWITCH)
    assert _val(db, sw.gate.key) == "0"
    monkeypatch.setattr(AFR, "family_for", lambda **kw: AFR.AutoFamily(MODE3, "가족", "x"))
    monkeypatch.setattr(AFR, "count_today", lambda *a, **k: 0)
    _set(db, "auto_daily_limit_enabled", "0")                    # 한도를 꺼도 보관은 막는다
    with pytest.raises(ValueError, match="보관") as e:
        AFR.check(db, strategy_type="x", template_name=None, entry_origin=None)
    assert AFR.is_limit_error(e.value)
    monkeypatch.setattr(AFR, "family_for", lambda **kw: None)     # 사람 전략 = 통과
    assert AFR.check(db, strategy_type="x", template_name=None, entry_origin=None) is None


def test_gate_only_line_archived_blocks_family_without_writing_gate(db, monkeypatch):
    p = LINES[GATE3]
    S.archive(db, GATE3)
    assert _val(db, p.gate.key) is None                          # 차트 게이트는 건드리지 않음
    monkeypatch.setattr(AFR, "family_for", lambda **kw: AFR.AutoFamily(GATE3, "가족", "x"))
    with pytest.raises(ValueError, match="보관"):
        AFR.check(db, strategy_type="x", template_name=None, entry_origin=None)


def test_restore_never_turns_on(db):
    p = LINES[MODE3]
    _set(db, p.gate.key, "on")
    S.archive(db, MODE3)
    S.restore(db, MODE3)
    assert _val(db, p.gate.key) == "off" and json.loads(_val(db, S.KEY)) == []
    with pytest.raises(ValueError):
        S.restore(db, MODE3)
    with pytest.raises(ValueError):
        S.archive(db, "no_such_line")


def test_archive_atomic_on_failure(db, monkeypatch):
    p = LINES[MODE3]
    _set(db, p.gate.key, "on")
    orig = S._put
    calls = []

    def boom(db_, key, value, uid, desc):
        calls.append(key)
        if key == S.KEY:
            raise RuntimeError("write failed")
        orig(db_, key, value, uid, desc)
    monkeypatch.setattr(S, "_put", boom)
    with pytest.raises(RuntimeError):
        S.archive(db, MODE3)
    assert _val(db, p.gate.key) == "on" and _val(db, S.KEY) is None   # 둘 다 안 바뀜


def test_archive_corrupt_list_refuses(db):
    _set(db, S.KEY, "[broken")
    with pytest.raises(Exception):
        S.archive(db, MODE3)
    assert _val(db, S.KEY) == "[broken"


def test_archive_off_only_off_lines(db):
    on_line = MODE3
    _set(db, LINES[on_line].gate.key, "shadow")
    out = S.archive_off(db)
    assert on_line not in out["archived"]
    for lid in out["archived"]:
        g = LINES[lid].gate
        assert g.kind in ("mode3", "switch") and S.gate_is_off(g.kind, _val(db, g.key))
    assert _val(db, LINES[on_line].gate.key) == "shadow"


def test_apply_rejects_shelved_gate_and_build_marks(db):
    from app.services import auto_control_state as ST
    S.archive(db, MODE3)
    with pytest.raises(ValueError, match="다시 사용"):
        ST.apply(db, {LINES[MODE3].gate.key: "on"})
    b = ST.build(db)
    row = next(p for p in b["panels"] if p["id"] == MODE3)
    assert row["shelved"] is True and MODE3 in b["shelf"] and b["summary"]["shelved"] == 1
    assert b["summary"]["total"] == len(b["panels"]) - 1


def test_bulk_skips_shelved(db):
    from app.api.v1 import auto_control as API
    S.archive(db, MODE3)
    out = API.bulk({"target": "shadow"}, db=db, user_id=1)
    assert _val(db, LINES[MODE3].gate.key) == "off"
    assert out["changed"] >= 1


def test_shelf_api(db):
    from app.api.v1 import auto_control as API
    assert API.shelf({"id": MODE3, "action": "archive"}, db=db, user_id=1)["archived"] == [MODE3]
    assert API.shelf({"id": MODE3, "action": "restore"}, db=db, user_id=1)["restored"] == MODE3
    with pytest.raises(HTTPException):
        API.shelf({"id": MODE3, "action": "on"}, db=db, user_id=1)
    with pytest.raises(HTTPException):
        API.shelf({"id": "zzz", "action": "archive"}, db=db, user_id=1)


def test_page_has_shelf_ui():
    from pathlib import Path
    js = (Path(__file__).resolve().parents[1] / "app/static/js/auto-control.js").read_text(encoding="utf-8")
    for s in ("shelfItems", "/auto-control/shelf", "shelf/archive-off", "!p.shelved", "전체 사용"):
        assert s in js
