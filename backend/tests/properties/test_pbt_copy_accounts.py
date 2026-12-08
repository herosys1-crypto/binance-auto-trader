"""👥 다계정 2단계 — 복제 대상·복제 자본 불변식.

P1 결과의 모든 계정은 적격(주 계정 아님·실계정 binance·켜짐·양방향·copy_enabled·0<비율≤상한·KS 꺼짐)
P2 적격 계정은 빠짐없이 들어간다(완전성) — 오라클은 구현과 독립으로 계정별 「위반 플래그」에서 계산
P3 copy_capital(c, r) ≤ c × r, 차이 < 0.01, 소수 2자리, 결과 > 0 (아니면 None) · 대상 비율로 곱해도 ≤ c × 상한
P4 id 오름차순·중복 없음
P5 어떤 입력에도 예외 없음
"""
from __future__ import annotations

from decimal import Decimal
from types import SimpleNamespace as NS

from hypothesis import given
from hypothesis import strategies as st

from app.services.copy_accounts import copy_capital, copy_targets

PRIMARY = NS(id=1, exchange_name="binance", is_testnet=False, is_active=True, hedge_mode_enabled=True,
             copy_enabled=False, copy_capital_ratio=None)

FLAGS = ["testnet", "okx", "inactive", "oneway", "copy_off", "ratio_bad", "ks_on", "ks_err"]
BAD_RATIOS = [None, Decimal("0"), Decimal("-0.5"), Decimal("NaN"), Decimal("Infinity"), "x", Decimal("sNaN")]

acct_spec = st.tuples(
    st.integers(min_value=1, max_value=30),
    st.sets(st.sampled_from(FLAGS), max_size=3),
    st.decimals(min_value=Decimal("0.0001"), max_value=Decimal("3"), places=4),
    st.sampled_from(BAD_RATIOS),
)


def _build(specs, mx):
    accs, ks_on, ks_err, expect = [], set(), set(), {}
    for aid, flags, good_ratio, bad_ratio in specs:
        ratio = bad_ratio if "ratio_bad" in flags else good_ratio
        accs.append(NS(id=aid, exchange_name="okx" if "okx" in flags else "binance", is_testnet="testnet" in flags,
                       is_active="inactive" not in flags, hedge_mode_enabled="oneway" not in flags,
                       copy_enabled="copy_off" not in flags, copy_capital_ratio=ratio))
        if "ks_on" in flags:
            ks_on.add(aid)
        if "ks_err" in flags:
            ks_err.add(aid)
    # 오라클: id 별 첫 행부터 보고 적격이면 그 행 비율 (구현과 같은 「첫 적격 행」 규칙)
    for a, (aid, flags, good_ratio, _b) in zip(accs, specs):
        if aid == 1 or aid in expect:
            continue
        bad = flags & {"testnet", "okx", "inactive", "oneway", "copy_off", "ratio_bad"}
        if bad or good_ratio > mx or aid in ks_on or aid in ks_err:
            continue
        expect[aid] = good_ratio

    def ks(aid):
        if aid in ks_err:
            raise RuntimeError("ks")
        return aid in ks_on
    return accs, ks, expect


@given(st.lists(acct_spec, max_size=12), st.decimals(min_value=Decimal("0.01"), max_value=Decimal("10"), places=2))
def test_p1_p2_p4_sound_complete_sorted(specs, mx):
    accs, ks, expect = _build(specs, mx)
    out = copy_targets(PRIMARY, [PRIMARY, *accs], max_ratio=mx, kill_switch_on=ks)
    ids = [t.account_id for t in out]
    assert ids == sorted(set(ids))                                 # P4
    assert {t.account_id: t.ratio for t in out} == expect          # P1 + P2
    for t in out:
        assert Decimal("0") < t.ratio <= mx and t.account_id != PRIMARY.id


def _finite(lo, hi):
    return st.decimals(min_value=lo, max_value=hi, allow_nan=False, allow_infinity=False)


@given(_finite(Decimal("0.01"), Decimal("1e12")), _finite(Decimal("0.0001"), Decimal("10")))
def test_p3_copy_capital_floor(c, r):
    from decimal import localcontext
    v = copy_capital(c, r)
    with localcontext() as ctx:
        ctx.prec = 100
        exact = c * r          # 정확값 (비교·뺄셈도 이 정밀도 안에서 — 기본 28자리면 0.00999…가 0.01 로 반올림)
        if v is None:
            assert exact < Decimal("0.01")
        else:
            assert v.as_tuple().exponent == -2 and v > 0
            assert v <= exact and exact - v < Decimal("0.01")


@given(st.lists(acct_spec, max_size=8), st.decimals(min_value=Decimal("0.01"), max_value=Decimal("10"), places=2),
       _finite(Decimal("0.01"), Decimal("1e9")))
def test_p3_target_capital_never_exceeds_cap(specs, mx, cap):
    accs, ks, _ = _build(specs, mx)
    for t in copy_targets(PRIMARY, accs, max_ratio=mx, kill_switch_on=ks):
        v = copy_capital(cap, t.ratio)
        assert v is None or v <= cap * mx


ANY = st.one_of(st.none(), st.booleans(), st.integers(), st.floats(allow_nan=True), st.text(max_size=5),
                st.decimals(allow_nan=True, allow_infinity=True))


@given(ANY, ANY)
def test_p5_copy_capital_never_raises(c, r):
    v = copy_capital(c, r)
    assert v is None or (isinstance(v, Decimal) and v > 0)


@given(st.lists(st.builds(NS, id=ANY, exchange_name=st.sampled_from(["binance", None]), is_testnet=ANY,
                          is_active=ANY, hedge_mode_enabled=ANY, copy_enabled=ANY, copy_capital_ratio=ANY),
                max_size=6), ANY)
def test_p5_copy_targets_never_raises(accs, mx):
    out = copy_targets(PRIMARY, accs, max_ratio=mx, kill_switch_on=lambda a: False)
    assert all(isinstance(t.account_id, int) and t.account_id != 1 for t in out)
