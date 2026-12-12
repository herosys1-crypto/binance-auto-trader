"""👥 3b 속성 — 복제 자식의 돈 칸은 부모 × 비율을 넘지 않고, 정체 칸은 새로 시작한다.

  P1 자식 단계 계획 자본·수량·추가 증거금 ≤ 부모 값 × 비율 (내림) · 음수 아님(부모가 음수 아니면)
  P2 자식 = WAITING · 단계 0 · 손익 0 상태 · 계정 = 대상 · 부모 id 기록 · 키 칸은 부모와 무관
  P3 스위치 값은 정확히 "on"(대소문자·공백 무시)일 때만 켜짐
"""
from __future__ import annotations

from decimal import Decimal
from types import SimpleNamespace

from hypothesis import given, strategies as st

from app.models.strategy_instance import StrategyInstance
from app.models.strategy_stage_plan import StrategyStagePlan
from app.services import copy_orders as CO

money = st.decimals(min_value=Decimal("0"), max_value=Decimal("100000"), places=8, allow_nan=False, allow_infinity=False)
ratio = st.decimals(min_value=Decimal("0.0001"), max_value=Decimal("1"), places=4, allow_nan=False, allow_infinity=False)


def _parent(caps):
    p = StrategyInstance(id=7, user_id=1, exchange_account_id=1, symbol_id=1, strategy_template_id=1, symbol="AUSDT",
                         side="SHORT", total_capital=Decimal("100"), status="STAGE2_OPEN", current_stage=2,
                         avg_entry_price=Decimal("3"), current_position_qty=Decimal("9"), realized_pnl=Decimal("5"),
                         entry_origin="pumpflip")
    for i, (c, q, m) in enumerate(caps, 1):
        p.stage_plans.append(StrategyStagePlan(stage_no=i, side="SHORT", trigger_mode="IMMEDIATE",
                                               planned_capital=c, planned_qty=q, additional_margin_usdt=m))
    return p


@given(st.lists(st.tuples(money, st.one_of(st.none(), money), st.one_of(st.none(), money)), min_size=1, max_size=4), ratio)
def test_p1_plans_never_exceed_parent_times_ratio(caps, r):
    child = CO.build_child(_parent(caps), account_id=5, ratio=r, capital=Decimal("1"))
    for (c, q, m), sp in zip(caps, child.stage_plans):
        assert Decimal("0") <= sp.planned_capital <= c * r
        assert (sp.planned_qty is None) == (q is None) and (q is None or Decimal("0") <= sp.planned_qty <= q * r)
        assert (sp.additional_margin_usdt is None) == (m is None) and (m is None or sp.additional_margin_usdt <= m * r)


@given(ratio, st.integers(min_value=2, max_value=10**6))
def test_p2_child_identity_and_fresh_state(r, acc):
    child = CO.build_child(_parent([(Decimal("10"), None, None)]), account_id=acc, ratio=r, capital=Decimal("3"))
    assert child.exchange_account_id == acc and child.copy_parent_id == 7 and child.id is None
    assert child.status == "WAITING" and child.current_stage == 0 and child.total_capital == Decimal("3")
    assert child.avg_entry_price is None and child.current_position_qty is None and child.realized_pnl in (None, 0)
    assert child.symbol == "AUSDT" and child.side == "SHORT" and child.entry_origin == "pumpflip"


@given(st.text(max_size=8))
def test_p3_mode_only_exact_on(v):
    class _DB:
        def get(self, _m, _k):
            return SimpleNamespace(value=v)
    assert CO.mode_on(_DB()) == (v.strip().lower() == "on")


@given(st.lists(money, min_size=1, max_size=4), ratio)
def test_p4_plan_sum_never_exceeds_child_capital(caps, r):
    from app.services.copy_accounts import copy_capital
    total = sum(caps)
    if total <= 0:
        return
    parent = _parent([(c, None, None) for c in caps])
    parent.total_capital = total                       # 부모 계획 합 = 부모 자본 (가장 빡빡한 경우)
    cap = copy_capital(total, r)
    if cap is None:
        return
    child = CO.build_child(parent, account_id=5, ratio=r, capital=cap)
    assert sum(sp.planned_capital for sp in child.stage_plans) <= child.total_capital


@given(st.decimals(min_value=Decimal("0"), max_value=Decimal("1000000"), places=3, allow_nan=False, allow_infinity=False), ratio,
       st.sampled_from(["1", "0.1", "0.001", "10", "1.000000000000"]))
def test_p5_child_qty_is_multiple_of_step(q, r, step):
    """Fix 540: 자식 수량 = step_size 배수 · 부모 × 비율 이하 · 버린 양 < 한 단위(+8자리 내림)."""
    sp = CO.build_child(_parent([(Decimal("10"), q, None)]), account_id=5, ratio=r, capital=Decimal("3"), step_size=Decimal(step)).stage_plans[0]
    s = Decimal(step)
    assert sp.planned_qty % s == 0 and Decimal("0") <= sp.planned_qty <= q * r
    assert q * r - sp.planned_qty < s + Decimal("0.00000001")


@given(st.lists(st.tuples(money, st.one_of(st.none(), money), st.one_of(st.none(), money)), min_size=1, max_size=4), ratio, ratio,
       st.sampled_from([None, "1", "0.1", "0.001"]))
def test_p6_rescale_equals_fresh_child(caps, r_old, r_new, step):
    """Fix 541: 옛 비율로 만든 자식을 지금 비율로 다시 맞추면 = 지금 비율로 새로 만든 자식 (비율이 겹쳐 곱해지지 않음)."""
    parent = _parent(caps)
    old = CO.build_child(parent, account_id=5, ratio=r_old, capital=Decimal("1"), step_size=step)
    CO.scale_plans(old, parent, ratio=r_new, step_size=step)
    new = CO.build_child(parent, account_id=5, ratio=r_new, capital=Decimal("1"), step_size=step)
    for a, b in zip(old.stage_plans, new.stage_plans, strict=True):
        assert (a.planned_capital, a.planned_qty, a.additional_margin_usdt) == (b.planned_capital, b.planned_qty, b.additional_margin_usdt)
