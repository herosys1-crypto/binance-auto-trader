"""Fix 529 — 실계정 여러 개여도 자동매매가 멈추지 않게 「주 계정」 한 곳 (다계정 A안 1단계)."""
import glob
import os
import re

import pytest

from app.services.primary_account import primary_account, primary_account_id

ROOT = os.path.join(os.path.dirname(__file__), "..")


@pytest.fixture
def db():
    from sqlalchemy import BigInteger, create_engine
    from sqlalchemy.ext.compiler import compiles
    from sqlalchemy.orm import sessionmaker
    from app.models.exchange_account import ExchangeAccount

    @compiles(BigInteger, "sqlite")
    def _bi(t, c, **kw):  # noqa: ANN001
        return "INTEGER"
    eng = create_engine("sqlite+pysqlite:///:memory:", future=True)
    ExchangeAccount.__table__.create(eng)
    s = sessionmaker(eng, future=True)()
    yield s
    s.close()


def add(db, id_, *, testnet=False, active=True, name="binance"):
    from app.models.exchange_account import ExchangeAccount
    db.add(ExchangeAccount(id=id_, user_id=1, exchange_name=name, market_type="usdm_futures", api_key_enc="k", api_secret_enc="s",
                           is_testnet=testnet, is_active=active, hedge_mode_enabled=True))
    db.commit()


def test_none_when_no_mainnet(db):
    assert primary_account(db) is None
    add(db, 2, testnet=True)
    assert primary_account(db) is None and primary_account_id(db) is None


def test_single_and_multi_pick_lowest_mainnet(db):
    add(db, 1)
    assert primary_account_id(db) == 1
    add(db, 5)
    add(db, 7)
    assert primary_account_id(db) == 1          # 서브계정을 더 등록해도 주 계정은 그대로 (예외 없음)


def test_inactive_primary_never_falls_back_to_sub(db):
    add(db, 1, active=False)
    add(db, 5)
    assert primary_account(db) is None          # 서브계정으로 넘어가지 않는다 (fail-closed)


def test_testnet_with_lower_id_ignored(db):
    add(db, 1, testnet=True)
    add(db, 3)
    assert primary_account_id(db) == 3


GUARD = re.compile(r"(?:select|query)\(\s*ExchangeAccount(?:\.id)?\s*\)(?P<body>.{0,500}?)\.(?:scalar_one_or_none\(\)|scalars\(\)\.first\(\)|first\(\)|one\(\))", re.S)


def test_guard_no_single_mainnet_picker_left():
    """실계정 하나를 is_testnet/is_active 조건만으로 고르는 코드가 다시 생기면 실패 — 주 계정은 primary_account 로만."""
    bad = []
    for f in glob.glob(os.path.join(ROOT, "app", "**", "*.py"), recursive=True):
        if f.replace("\\", "/").endswith("services/primary_account.py"):
            continue
        s = open(f, encoding="utf-8").read()
        for m in GUARD.finditer(s):
            body = m.group("body")
            if re.search(r"ExchangeAccount\.id\s*==|\.id\.in_|==\s*\w*account_id|user_id", body):
                continue                                    # id·사용자로 고르는 곳은 허용
            if re.search(r"is_testnet|is_active|exchange_name", body):
                bad.append(f"{os.path.relpath(f, ROOT)}:{s.count(chr(10), 0, m.start()) + 1}")
    assert not bad, f"주 계정은 app.services.primary_account 로 고른다: {bad}"


def test_guard_no_class_level_testnet_filter_left():
    """간접 형태(stmt 변수·별칭 select·.all()[0])까지 막는다 — ExchangeAccount.is_testnet 로 거르는 코드는 primary_account 에만.
    예외는 줄에 `primary-guard: ok` 표시(이유 함께)."""
    bad = []
    for f in glob.glob(os.path.join(ROOT, "app", "**", "*.py"), recursive=True):
        if f.replace("\\", "/").endswith("services/primary_account.py"):
            continue
        for i, line in enumerate(open(f, encoding="utf-8"), 1):
            if "ExchangeAccount.is_testnet" in line and "primary-guard: ok" not in line:
                bad.append(f"{os.path.relpath(f, ROOT)}:{i}")
    assert not bad, bad


def test_two_mainnet_accounts_callers_use_primary(db):
    """실계정 2개(서브 먼저 등록돼 rowid 가 앞서도) — 계정을 고르는 실제 함수들이 예외 없이 주 계정만 돌려준다."""
    add(db, 5)          # 서브계정이 먼저 들어간 행 순서
    add(db, 1)
    from app.services import pump_flip_live as PFL
    from app.workers import rule_family_worker as RF
    assert PFL._mainnet_account_id(db) == 1
    assert RF._account(db).id == 1


def test_primary_shift_rule():
    from app.api.v1.exchange_accounts import _primary_shift
    assert _primary_shift({1, 5}, 1, True) == (1, 5)       # 주 계정을 테스트넷으로 → 서브가 주 계정이 됨 = 거부
    assert _primary_shift({5}, 2, False) == (5, 2)          # 더 작은 id 테스트넷을 실계정으로 → 주 계정 바뀜 = 거부
    assert _primary_shift({1, 5}, 5, True) is None          # 서브를 테스트넷으로 → 주 계정 그대로
    assert _primary_shift({1}, 7, False) is None            # 더 큰 id 추가 → 그대로
    assert _primary_shift(set(), 3, False) is None          # 첫 실계정
    assert _primary_shift({1}, 1, True) is None             # 하나뿐인 주 계정을 빼면 주 계정 없음(fail-closed) — 이동 아님


def test_hardcoded_account_1_matches_primary_rule():
    """코드 곳곳의 exchange_account_id=1 하드코딩은 「실계정 중 최소 id」 = 1 일 때만 맞다 — 그 전제를 문서로 남긴다."""
    src = open(os.path.join(ROOT, "app", "services", "primary_account.py"), encoding="utf-8").read()
    assert "id 가장 작은 것" in src and "하드코딩" in src


# ── 등록 때 양방향(Hedge) 확인 ──────────────────────────────────────────
def _payload(testnet=False):
    from app.api.v1.exchange_accounts import ExchangeAccountCreate
    return ExchangeAccountCreate(api_key="k" * 20, api_secret="s" * 20, is_testnet=testnet)


class _FakeClient:
    answer = {"dualSidePosition": True}
    calls = []

    def __init__(self, **kw):
        _FakeClient.calls.append(kw.get("is_testnet"))

    def _request(self, method, path, signed=False, **kw):
        assert (method, path, signed) == ("GET", "/fapi/v1/positionSide/dual", True)
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer


@pytest.fixture
def fake(monkeypatch):
    import app.api.v1.exchange_accounts as EA
    _FakeClient.calls = []
    monkeypatch.setattr(EA, "BinanceClient", _FakeClient)
    return _FakeClient


def test_register_hedge_ok(fake):
    from app.api.v1.exchange_accounts import _require_hedge_mode
    fake.answer = {"dualSidePosition": True}
    _require_hedge_mode(_payload())
    assert fake.calls == [False]


@pytest.mark.parametrize("ans", [{"dualSidePosition": False}, {}, [], RuntimeError("401 key")])
def test_register_rejects_oneway_or_failure(fake, ans):
    from fastapi import HTTPException
    from app.api.v1.exchange_accounts import _require_hedge_mode
    fake.answer = ans
    with pytest.raises(HTTPException) as e:
        _require_hedge_mode(_payload())
    assert e.value.status_code == 400
    assert "k" * 20 not in str(e.value.detail) and "s" * 20 not in str(e.value.detail)   # 키가 응답에 섞이지 않는다


def test_register_testnet_skips_check(fake):
    from app.api.v1.exchange_accounts import _require_hedge_mode
    _require_hedge_mode(_payload(testnet=True))
    assert fake.calls == []


def test_create_endpoint_calls_hedge_check_first():
    import inspect
    from app.api.v1 import exchange_accounts as EA
    src = inspect.getsource(EA.create_exchange_account)
    assert src.index("_require_hedge_mode(payload)") < src.index("encrypt_text(payload.api_key)")


def test_query_orders_by_id_and_does_not_filter_active():
    """SQLite 는 정수 PK = rowid 라 정렬이 빠져도 id 순으로 나온다 → 실제 SQL 을 본다.
    Postgres 는 행 순서 보장이 없으므로 ORDER BY id 가 반드시 있어야 하고, is_active 를 WHERE 에 넣으면
    꺼진 주 계정 대신 서브계정이 골라진다(자동 대체) — 둘 다 막는다."""
    seen = []

    class _R:
        def scalars(self):
            return self

        def first(self):
            return None

    class _DB:
        def execute(self, stmt):
            seen.append(str(stmt))
            return _R()
    assert primary_account(_DB()) is None
    sql = seen[0].upper().replace("\n", " ")
    assert "ORDER BY EXCHANGE_ACCOUNTS.ID ASC" in sql and "LIMIT" in sql
    assert "IS_ACTIVE" not in sql.split("WHERE", 1)[1]
