"""Fix 529 주 계정 불변식 (Hypothesis).

P1 결과는 None 이거나 「실계정(binance·mainnet) 중 최소 id」 이고, 그 계정은 켜져 있다.
P2 더 큰 id 의 계정을 몇 개 더 등록해도(서브계정 추가) 결과는 바뀌지 않는다.
P3 주 계정이 꺼져 있으면 None — 다른 실계정으로 넘어가지 않는다.
P4 행을 넣는 순서(rowid)와 무관하다 — order_by 가 빠지면 잡힌다.
"""
import pytest

hyp = pytest.importorskip("hypothesis")
from hypothesis import HealthCheck, given, settings  # noqa: E402
from hypothesis import strategies as st  # noqa: E402

from app.services.primary_account import primary_account_id  # noqa: E402

ACC = st.tuples(st.booleans(), st.booleans(), st.sampled_from(["binance", "binance", "other"]))   # (testnet, active, name)


def _db():
    from sqlalchemy import BigInteger, create_engine
    from sqlalchemy.ext.compiler import compiles
    from sqlalchemy.orm import sessionmaker
    from app.models.exchange_account import ExchangeAccount

    @compiles(BigInteger, "sqlite")
    def _bi(t, c, **kw):  # noqa: ANN001
        return "INTEGER"
    eng = create_engine("sqlite+pysqlite:///:memory:", future=True)
    ExchangeAccount.__table__.create(eng)
    return sessionmaker(eng, future=True)()


def _add(db, rows, start, order=None):
    from app.models.exchange_account import ExchangeAccount
    idx = list(range(len(rows))) if order is None else order
    for k in idx:
        tn, ac, nm = rows[k]
        db.add(ExchangeAccount(id=start + k, user_id=1, exchange_name=nm, market_type="usdm_futures", api_key_enc="k",
                               api_secret_enc="s", is_testnet=tn, is_active=ac, hedge_mode_enabled=True))
    db.commit()


def _expect(rows):
    main = [(i + 1, ac) for i, (tn, ac, nm) in enumerate(rows) if not tn and nm == "binance"]
    if not main:
        return None
    i, ac = main[0]
    return i if ac else None                                               # P3


@settings(max_examples=80, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(st.lists(ACC, max_size=8), st.lists(ACC, max_size=4), st.data())
def test_primary_invariants(rows, extra, data):
    db = _db()
    try:
        _add(db, rows, 1, order=data.draw(st.permutations(list(range(len(rows))))))   # P4
        got = primary_account_id(db)
        assert got == _expect(rows)                                        # P1·P3
        _add(db, extra, len(rows) + 1)
        if _expect(rows) is not None or not any(not tn and nm == "binance" for tn, _, nm in rows):
            # 앞에 실계정이 있었으면 뒤에 더해도 불변(P2). 없었으면 새 최소 실계정 규칙을 따른다.
            assert primary_account_id(db) == _expect(rows + extra)
        else:
            assert primary_account_id(db) is None                          # 꺼진 주 계정 뒤에 더해도 넘어가지 않음
    finally:
        db.close()
