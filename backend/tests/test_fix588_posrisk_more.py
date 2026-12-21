"""Fix 588 — 포지션 위험 카드: 현재가·ROI·막대(+오른쪽 추세 30일)만 늘 보이고 나머지는 「더보기」 · 사장님 「위에 선택한 부분만 노출하고 아래선택한건 더보기 기능으로 감춰줘」."""
import json
import shutil
import subprocess
from pathlib import Path

import pytest

from tests.test_fix522_posrisk_card import K

JS = Path(__file__).resolve().parents[1] / "app" / "static" / "js" / "strategy-activity.js"


def _node(src):
    node = shutil.which("node")
    if not node:
        pytest.skip("node 없음")
    head = f"const m=require({json.dumps(str(JS))});"
    return subprocess.run([node, "-e", head + src], capture_output=True, text=True, encoding="utf-8", check=True).stdout


def _split(h):
    top, sep, rest = h.partition('<details class="pr-more"')
    assert sep, "더보기 없음"
    return top, rest


def test_top_shows_only_price_roi_bar():
    k = dict(K, trend={"state": [["4H EMA20 위", True]], "bar": {"fav": 10, "adv": 5, "und": 85, "n": 100, "level": "같은 추세", "clamped": False}})
    h = _node(f"process.stdout.write(m.riskHtml({json.dumps(k)},'<div class=\"pr-note\">x</div>'))")
    top, rest = _split(h)
    for s in ("pr-badge", "ROI", "pr-bar", "pr-ends", "pr-trend", "지금 추세"):
        assert s in top
    # 막대 오른쪽에 추세 30일 (사장님 「지금 선택한 이미지는 가로막대 오른쪽에 넣어줘」)
    assert '<div class="pr-row"><div class="pr-l"><div class="pr-bar"' in top and top.index("pr-ends") < top.index("pr-trend")
    for s in ("pr-tiles", "pr-warn", "▼ 4H", "pr-scen", "pr-note"):
        assert s not in top and s in rest
    assert "<summary" in rest and "더보기" in rest and " open" not in rest.split(">", 1)[0]


def test_open_state_kept_across_redraw():
    # 목록이 다시 그려져도 펼친 카드는 펼친 채로 (sid 로 기억)
    src = f"""
const k={json.dumps(K)};
const a=m.riskHtml(k,''); m.posriskMore(7,true); const b=m.riskHtml(k,''); m.posriskMore(7,false); const c=m.riskHtml(k,'');
const o=h=>/<details class="pr-more" open/.test(h);
process.stdout.write([o(a),o(b),o(c)].join(','));"""
    assert _node(src) == "false,true,false"


def test_nothing_to_fold():
    h = _node("process.stdout.write(m.riskHtml({_sid:'3',px:1,roi:2},''))")
    assert "pr-more" not in h and "ROI" in h
