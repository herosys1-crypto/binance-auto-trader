"""👥 다계정 2단계 — 복제 대상 판정 · 복제 자본 · 설정 상한 · 복제 설정 API · 하드코딩 1 교체."""
from __future__ import annotations

import ast
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace as NS

import pytest
from fastapi import HTTPException

from app.services import copy_accounts as C

ROOT = Path(__file__).resolve().parents[1]


def _acc(id, **kw):
    base = dict(id=id, exchange_name="binance", is_testnet=False, is_active=True, hedge_mode_enabled=True,
                copy_enabled=True, copy_capital_ratio=Decimal("0.5"), label=None)
    base.update(kw)
    return NS(**base)


PRIMARY = _acc(1, copy_enabled=False, copy_capital_ratio=None)
NO_KS = lambda aid: False  # noqa: E731


# ── copy_targets: 조건 하나씩 어긴 계정은 빠진다 (독립 예시) ──────────────────
@pytest.mark.parametrize("kw", [
    dict(is_testnet=True), dict(exchange_name="okx"), dict(is_active=False), dict(hedge_mode_enabled=False),
    dict(copy_enabled=False), dict(copy_capital_ratio=None), dict(copy_capital_ratio=Decimal("0")),
    dict(copy_capital_ratio=Decimal("-1")), dict(copy_capital_ratio=Decimal("1.0001")),
    dict(copy_capital_ratio="abc"), dict(copy_capital_ratio=Decimal("NaN")), dict(copy_capital_ratio=Decimal("Infinity")),
    dict(is_active=1), dict(copy_enabled="yes"),
])
def test_each_violation_excluded(kw):
    assert C.copy_targets(PRIMARY, [PRIMARY, _acc(2, **kw)], max_ratio="1.0", kill_switch_on=NO_KS) == []


def test_eligible_included_sorted_dedup_primary_excluded():
    accs = [_acc(5, copy_capital_ratio=Decimal("1.0")), PRIMARY, _acc(3), _acc(3, copy_enabled=False), _acc(2)]
    out = C.copy_targets(PRIMARY, accs, max_ratio=Decimal("1.0"), kill_switch_on=NO_KS)
    assert [t.account_id for t in out] == [2, 3, 5]
    assert out[2].ratio == Decimal("1.0")   # 상한과 같으면 포함


def test_kill_switch_on_or_error_excludes_only_that_account():
    def ks(aid):
        if aid == 3:
            raise RuntimeError("db")
        return aid == 4
    out = C.copy_targets(PRIMARY, [_acc(2), _acc(3), _acc(4), _acc(5)], max_ratio="1", kill_switch_on=ks)
    assert [t.account_id for t in out] == [2, 5]


@pytest.mark.parametrize("primary", [None, _acc(1, is_testnet=True), _acc(1, exchange_name="okx")])
def test_no_or_testnet_primary_means_no_copy(primary):
    assert C.copy_targets(primary, [_acc(2)], max_ratio="1", kill_switch_on=NO_KS) == []


@pytest.mark.parametrize("mx", [0, "0", -1, None, "x", Decimal("NaN")])
def test_bad_max_ratio_excludes_all(mx):
    assert C.copy_targets(PRIMARY, [_acc(2)], max_ratio=mx, kill_switch_on=NO_KS) == []


def test_garbage_accounts_never_raise():
    class Boom:
        @property
        def id(self):
            raise RuntimeError
    out = C.copy_targets(PRIMARY, [Boom(), None, 7, _acc(True), _acc(2)], max_ratio="1", kill_switch_on=NO_KS)
    assert [t.account_id for t in out] == [2]
    assert C.copy_targets(PRIMARY, None, max_ratio="1", kill_switch_on=NO_KS) == []


# ── copy_capital ─────────────────────────────────────────────────────────
@pytest.mark.parametrize("cap,ratio,exp", [
    ("1000", "0.5", Decimal("500.00")), ("333.33", "0.3333", Decimal("111.09")), ("0.02", "0.4", None),
    ("100", "0", None), ("0", "1", None), ("-5", "1", None), ("NaN", "1", None), ("1", "Infinity", None),
    (None, "1", None), ("abc", "1", None), (True, "1", None), ("1E+20", "1", None),
])
def test_copy_capital(cap, ratio, exp):
    assert C.copy_capital(cap, ratio) == exp


def test_copy_capital_exact_with_long_digits():
    # 기본 정밀도(28)면 곱셈 반올림으로 x.xx999…→ 올림될 수 있는 값
    c = Decimal("999999999999.99999999999999999999")
    assert C.copy_capital(c, Decimal("1")) == Decimal("999999999999.99")


# ── ratio_max (설정 copy_ratio_max) ──────────────────────────────────────
class _SetDB:
    def __init__(self, value=None, boom=False):
        self.value, self.boom = value, boom

    def get(self, model, key):
        assert key == "copy_ratio_max"
        if self.boom:
            raise RuntimeError("db down")
        return None if self.value is None else NS(value=self.value)


@pytest.mark.parametrize("db,exp", [
    (_SetDB(), Decimal("1.0")), (_SetDB("0.5"), Decimal("0.5")), (_SetDB("25"), Decimal("10")),
    (_SetDB("0"), Decimal("0")), (_SetDB("-1"), Decimal("0")), (_SetDB("abc"), Decimal("0")),
    (_SetDB("NaN"), Decimal("0")), (_SetDB(boom=True), Decimal("0")),
])
def test_ratio_max(db, exp):
    assert C.ratio_max(db) == exp


# ── PATCH /{id}/copy-settings ────────────────────────────────────────────
class _Res:
    def __init__(self, v):
        self.v = v

    def scalar_one_or_none(self):
        return self.v


class _ApiDB:
    def __init__(self, account):
        self.account, self.added, self.commits = account, [], 0

    def execute(self, stmt):
        return _Res(self.account)

    def add(self, x):
        self.added.append(x)

    def commit(self):
        self.commits += 1

    def refresh(self, x):
        pass


def _api_acc(id=2, **kw):
    base = dict(id=id, user_id=1, exchange_name="binance", market_type="futures", is_testnet=False,
                hedge_mode_enabled=True, is_active=True, daily_loss_limit_usdt=None,
                copy_enabled=False, copy_capital_ratio=None, label=None)
    base.update(kw)
    return NS(**base)


@pytest.fixture
def api(monkeypatch):
    from app.api.v1 import exchange_accounts as E
    from app.services import primary_account as PA
    monkeypatch.setattr(PA, "primary_account_id", lambda db: 1)
    monkeypatch.setattr(C, "ratio_max", lambda db: Decimal("1.0"))
    return E


def _patch(E, db, **body):
    return E.update_copy_settings(2 if db.account is None else db.account.id,
                                  E.ExchangeAccountCopySettingsUpdate(**body), db=db, user_id=1)


def test_api_enable_sub_ok_and_audited(api):
    db = _ApiDB(_api_acc())
    r = _patch(api, db, copy_enabled=True, copy_capital_ratio="0.5", label="  서브 A  ")
    assert r.copy_enabled is True and r.copy_capital_ratio == Decimal("0.5") and r.label == "서브 A"
    assert r.is_primary is False and db.commits == 1
    ev = [x for x in db.added if getattr(x, "event_type", None) == "COPY_SETTINGS_CHANGED"]
    assert len(ev) == 1
    txt = repr(ev[0].event_payload) + str(ev[0].message)
    assert "api_key" not in txt and "secret" not in txt


def test_api_not_found_404(api):
    with pytest.raises(HTTPException) as e:
        _patch(api, _ApiDB(None), copy_enabled=False)
    assert e.value.status_code == 404


@pytest.mark.parametrize("acc,body", [
    (_api_acc(id=1), dict(copy_enabled=True, copy_capital_ratio="0.5")),                 # 주 계정
    (_api_acc(is_testnet=True), dict(copy_enabled=True, copy_capital_ratio="0.5")),       # 테스트넷
    (_api_acc(), dict(copy_enabled=True)),                                                # 비율 없음
    (_api_acc(), dict(copy_enabled=True, copy_capital_ratio="1.5")),                      # 상한 초과
])
def test_api_rejects_400_and_writes_nothing(api, acc, body):
    db = _ApiDB(acc)
    with pytest.raises(HTTPException) as e:
        _patch(api, db, **body)
    assert e.value.status_code == 400
    assert db.commits == 0 and db.added == [] and acc.copy_enabled is False


def test_api_disable_always_allowed_even_primary(api):
    db = _ApiDB(_api_acc(id=1, copy_enabled=True, copy_capital_ratio=Decimal("0.5")))
    r = _patch(api, db, copy_enabled=False, copy_capital_ratio="0.5", label="")
    assert r.copy_enabled is False and r.label is None and r.is_primary is True


@pytest.mark.parametrize("body", [
    dict(copy_enabled=True, copy_capital_ratio="0"), dict(copy_enabled=True, copy_capital_ratio="11"),
    dict(copy_enabled=True, copy_capital_ratio="0.12345"), dict(copy_enabled=False, label="x" * 41),
])
def test_api_schema_rejects(api, body):
    from pydantic import ValidationError
    with pytest.raises(ValidationError):
        api.ExchangeAccountCopySettingsUpdate(**body)


# ── 하드코딩 1 교체 ──────────────────────────────────────────────────────
FILES = ["app/services/pump_dump_short_live.py", "app/workers/auto_bb_breakdown_worker.py",
         "app/workers/realtime_reentry_worker.py"]


@pytest.mark.parametrize("rel", FILES)
def test_no_hardcoded_account_1(rel):
    tree = ast.parse((ROOT / rel).read_text(encoding="utf-8"))
    for n in ast.walk(tree):
        if isinstance(n, ast.keyword) and n.arg == "exchange_account_id":
            assert not (isinstance(n.value, ast.Constant) and n.value.value == 1), rel
        if isinstance(n, ast.Compare) and isinstance(n.left, ast.Attribute) and n.left.attr == "exchange_account_id":
            for comp in n.comparators:
                assert not (isinstance(comp, ast.Constant) and comp.value == 1), rel


def test_pds_no_primary_skips_all(monkeypatch):
    from app.services import pump_dump_short_live as L
    monkeypatch.setattr(L, "_primary_id", lambda db: None)

    class Svc:
        def __init__(self, db):
            raise AssertionError("주 계정 없으면 인스턴스를 만들면 안 된다")
    p = {"mode": "on", "plan": next(iter(L.P.PLANS)), "max_concurrent": 3, "lev": 1, "hold_days": 3, "scale": 1}
    st = L.open_positions(object(), [{"symbol": "AUSDT"}], p, svc_factory=Svc, active_fn=lambda db: [])
    assert st["skipped"] == {"주 계정 없음": 1} and st["opened"] == []
