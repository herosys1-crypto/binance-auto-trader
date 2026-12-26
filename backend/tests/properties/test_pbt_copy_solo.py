"""👥 Fix 594 속성 — 서브만 진입의 관문은 이상한 입력에서 늘 닫힌다."""
from __future__ import annotations

import math
from types import SimpleNamespace

from hypothesis import given, strategies as st

from app.services import copy_solo as S

anyv = st.one_of(st.none(), st.text(max_size=8), st.floats(), st.integers(), st.booleans())


@given(anyv, anyv, anyv)
def test_limit_is_positive_finite_or_none(raw, fam, ratio):
    v = S.loss_limit(raw, fam, ratio)
    assert v is None or (math.isfinite(v) and v > 0)


@given(st.floats(1, 1e5), st.floats(0.01, 1), st.floats(1, 1e5))
def test_limit_default_scales_and_override_wins(fam, ratio, own):
    assert S.loss_limit("0", fam, ratio) == S.loss_limit(None, fam, ratio) == fam * ratio <= fam
    assert S.loss_limit(str(own), fam, ratio) == own


@given(st.sampled_from(["started", "stopped", "unconfirmed", ""]), st.one_of(st.none(), st.text(max_size=40), st.just("PreflightCheckFailed: x")))
def test_margin_short_only_when_stopped_for_margin(res, why):
    assert S.margin_short(res, why) == (res == "stopped" and (why or "").startswith("PreflightCheckFailed:"))


@given(st.one_of(st.none(), st.text(max_size=3), st.dictionaries(st.sampled_from(["solo", "x"]), anyv)))
def test_solo_mark_is_exactly_true(meta):
    assert S.is_solo(SimpleNamespace(entry_signal_meta=meta)) == (isinstance(meta, dict) and meta.get("solo") is True)
