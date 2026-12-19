"""Fix 572 불변식: ① 체크 없으면 옛 판정과 같다 ② 체크는 사람·기존 방식·주 계정에서만 새로 연다 ③ 결과 문구의 수 합 = 대상 수."""
import re
from types import SimpleNamespace as NS
from unittest import mock

import pytest

pytest.importorskip("hypothesis")
from hypothesis import example, given  # noqa: E402
from hypothesis import strategies as st  # noqa: E402

from app.services import copy_orders as CO  # noqa: E402

ORIGIN = st.sampled_from(["manual", "auto", "copy", "MANUAL", " manual ", "", None])


@given(ORIGIN, st.sampled_from(["manual_modal", "pumpflip", "", None]), st.sampled_from(["legacy_manual", "obv_auto", "", None]),
       st.booleans(), st.booleans(), st.sampled_from([True, False, 1, "true", None]), st.booleans())
@example("manual", "manual_modal", "legacy_manual", True, False, True, True)
def test_eligibility(origin, eo, ep, primary, child, opt, switch):
    p = NS(id=1, entry_origin=eo, entry_profile=ep, copy_parent_id=9 if child else None, exchange_account_id=1 if primary else 2)
    from app.services import auto_trading_halt as H
    with mock.patch("app.services.primary_account.primary_account_id", lambda db: 1), mock.patch.object(CO, "mode_on", lambda db: switch):
        old = CO.eligible_parent(None, p, origin)
        new = CO.eligible_parent(None, p, origin, manual_opt_in=opt)
    human = H.is_manual_action(origin)
    assert old == (not child and origin != "copy" and not human and eo != "manual_modal" and primary and switch)
    opened = opt is True and human and eo == "manual_modal" and ep == "legacy_manual" and primary and not child and switch
    assert new == (old or opened)


@given(st.lists(st.sampled_from([(True, None), (False, "already"), (False, "capital"), (False, "RuntimeError")]), max_size=30))
def test_result_counts(kinds):
    rs = [{"account_id": i, "ok": ok, "why": why} for i, (ok, why) in enumerate(kinds)]
    t = CO.result_text(rs)
    n = {k: int(m.group(1)) if (m := re.search(rf"(\d+)곳 {k}", t)) else 0 for k in ("주문함", "이미 있음", "실패")}
    assert sum(n.values()) == len(rs) and n["실패"] == sum(1 for ok, why in kinds if not ok and why != "already")
    assert "RuntimeError" not in t
