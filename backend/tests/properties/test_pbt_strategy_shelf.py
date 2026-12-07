"""Fix 528 보관(사용 안 함) 불변식 (Hypothesis).

S1 보관된 줄의 켜기 칸(mode3·switch)은 늘 꺼져 있다.
S2 다시 사용(restore)은 어떤 켜기 칸도 켜지 않는다(값이 바뀌지 않는다).
S3 보관 목록은 늘 정렬·중복 없음.
S4 보관 연산(archive·archive_off·restore)은 어떤 켜기 칸도 on/shadow/1 로 새로 쓰지 않는다.
S5 보관된 줄을 관제실 저장(ST.apply)으로 켜거나 그림자로 바꾸려 하면 거부되고 어떤 설정도 바뀌지 않는다 (Gemini 심판 지적).
"""
import json

import pytest

hyp = pytest.importorskip("hypothesis")
from hypothesis import HealthCheck, given, settings  # noqa: E402
from hypothesis import strategies as st  # noqa: E402

from app.services import auto_control as AC  # noqa: E402
from app.services import strategy_shelf as S  # noqa: E402
from app.services import auto_control_state as ST  # noqa: E402

LINES = {AC.line_id(p): p for p in AC.panels()}
IDS = sorted(i for i, p in LINES.items() if p.gate is not None)[:12]
OP = st.tuples(st.sampled_from(["archive", "restore", "archive_off", "turn_on", "turn_shadow"]), st.sampled_from(IDS))


def _db():
    from sqlalchemy import BigInteger, create_engine
    from sqlalchemy.ext.compiler import compiles
    from sqlalchemy.orm import sessionmaker
    from app.models.system_setting import SystemSetting

    @compiles(BigInteger, "sqlite")
    def _bi(t, c, **kw):   # noqa: ANN001
        return "INTEGER"
    eng = create_engine("sqlite+pysqlite:///:memory:", future=True)
    SystemSetting.__table__.create(eng)
    return sessionmaker(eng, future=True)()


def _vals(db):
    from app.models.system_setting import SystemSetting
    return {r.key: r.value for r in db.query(SystemSetting).all()}


@settings(max_examples=60, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(st.lists(OP, min_size=1, max_size=15))
def test_shelf_invariants(ops):
    db = _db()
    try:
        for op, lid in ops:
            before = _vals(db)
            g = LINES[lid].gate
            if op == "archive":
                S.archive(db, lid)
            elif op == "restore":
                if lid in S.read(db):
                    S.restore(db, lid)
                    after = _vals(db)
                    assert {k: v for k, v in after.items() if k != S.KEY} == {k: v for k, v in before.items() if k != S.KEY}   # S2
            elif op == "archive_off":
                S.archive_off(db)
            if op not in ("turn_on", "turn_shadow"):                                                                # S4
                after = _vals(db)
                for k, v in after.items():
                    if k != S.KEY and before.get(k) != v:
                        assert str(v).lower() in ("off", "0"), (op, k, v)
            if op in ("turn_on", "turn_shadow") and g.kind in ("mode3", "switch"):           # S5 — 관제실 저장(ST.apply) 경로로 켜기
                want = ("on" if op == "turn_on" else "shadow") if g.kind == "mode3" else "1"
                if lid in S.read(db):                                                          # 보관된 줄을 켜려는 시도 = 반드시 거부·무변경
                    with pytest.raises(ValueError):
                        ST.apply(db, {g.key: want})
                    assert _vals(db) == before, (op, lid)
                else:
                    ST.apply(db, {g.key: want})                                                # 사용 줄은 사람이 켤 수 있다
            raw = _vals(db).get(S.KEY)
            lst = json.loads(raw) if raw else []
            assert lst == sorted(set(lst))                                                     # S3
            vals = _vals(db)
            for x in lst:                                                                      # S1
                gx = LINES[x].gate
                if gx is not None and gx.kind in ("mode3", "switch"):
                    assert S.gate_is_off(gx.kind, vals.get(gx.key, gx.default))
    finally:
        db.close()
