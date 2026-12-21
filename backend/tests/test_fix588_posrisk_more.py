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
    top, sep, rest = h.partition('<div class="pr-more"')
    assert sep, "더보기 없음"
    return top, rest


def test_top_shows_only_price_roi_bar():
    k = dict(K, trend={"state": [["4H EMA20 위", True]], "bar": {"fav": 10, "adv": 5, "und": 85, "n": 100, "level": "같은 추세", "clamped": False}})
    h = _node(f"process.stdout.write(m.riskHtml({json.dumps(k)},'<div class=\"pr-note\">x</div>'))")
    top, rest = _split(h)
    for s in ("pr-badge", "ROI", "pr-bar", "pr-ends", "pr-trend", "지금 추세"):
        assert s in top
    # 막대 오른쪽에 추세 30일 (사장님 「지금 선택한 이미지는 가로막대 오른쪽에 넣어줘」)
    # 588d 한 줄: 막대 양옆에 확률 (TP1 % | 막대 | % 강제청산)
    assert '<div class="pr-l"><div class="pr-ends"' in top and top.index("pr-ends") < top.index("pr-bar") < top.index("pr-trend")
    for s in ("pr-tiles", "pr-warn", "▼ 4H", "pr-scen", "pr-note"):
        assert s not in top and s in rest
    # 더보기 버튼은 추세 칸 오른쪽(같은 줄 끝) · 사장님 「더보기를 오른쪽 빈칸에 넣어줘」
    assert top.index("pr-trend") < top.index('class="pr-mbtn"') and "▼ 더보기" in top
    assert rest.startswith(" hidden>")


def test_open_state_kept_across_redraw():
    # 목록이 다시 그려져도 펼친 카드는 펼친 채로 (sid 로 기억)
    src = f"""
const k={json.dumps(K)};
const a=m.riskHtml(k,''); m.posriskMore(7,true); const b=m.riskHtml(k,''); m.posriskMore(7,false); const c=m.riskHtml(k,'');
const o=h=>h.includes('<div class="pr-more">') && h.includes('▲ 접기');
process.stdout.write([o(a),o(b),o(c)].join(','));"""
    assert _node(src) == "false,true,false"


def test_nothing_to_fold():
    h = _node("process.stdout.write(m.riskHtml({_sid:'3',px:1,roi:2},''))")
    assert "pr-more" not in h and "ROI" in h


def test_button_toggles_box_in_place():
    # 버튼을 누르면 다시 그리기 전에도 그 카드 칸이 바로 열리고 닫힌다
    src = """
const box={hidden:true}, card={querySelector:()=>box}, btn={innerHTML:'',closest:()=>card};
m.posriskMore(9,btn); const a=[box.hidden,btn.innerHTML.includes('접기')];
m.posriskMore(9,btn); const b=[box.hidden,btn.innerHTML.includes('더보기')];
process.stdout.write(JSON.stringify([a,b]));"""
    assert _node(src) == "[[false,true],[true,true]]"


def test_trend_beside_bar_stays_two_lines():
    # 사장님 「2-3줄은 세로간이 늘어나지 않을 만큼만 노출해줘」 — 막대 옆 추세 칸은 줄바꿈 없이 자르고, 전체는 마우스 올리면
    s = JS.read_text(encoding="utf-8")
    assert ".pr-row>.pr-trend{white-space:nowrap;overflow:hidden;text-overflow:ellipsis}" in s
    assert ".pr-row>.pr-trend .pr-chips{flex-wrap:nowrap}" in s
    k = dict(K, trend={"state": [["7일 상승", False]], "bar": {"fav": 10, "adv": 5, "und": 85, "n": 100, "level": "같은 추세", "clamped": False}})
    h = _node(f"process.stdout.write(m.riskHtml({json.dumps(k)},''))")
    title = h.split('class="pr-trend" title="', 1)[1].split('"', 1)[0]
    assert "둘 다 안 닿음 85%" in title and "✖ 7일 상승" in title and "<" not in title


def test_card_is_one_row_info_bar_trend_button():
    # 588c 사장님 「가능하면 전략 인스턴스 심볼 진입한 포지션이 많이 한화면에 나와야해」 — 현재가·ROI 칸 | 막대 | 추세 | 더보기 한 줄
    k = dict(K, trend={"state": [["7일 상승", False]], "bar": {"fav": 10, "adv": 5, "und": 85, "n": 100, "level": "같은 추세", "clamped": False}})
    h = _node(f"process.stdout.write(m.riskHtml({json.dumps(k)},''))")
    top = h.split('<div class="pr-more"', 1)[0]
    assert top.count('class="pr-row"') == 1 and 'class="pr-top"' not in top
    i = [top.index(x) for x in ('class="pr-info"', 'class="pr-l"', 'class="pr-trend"', 'class="pr-mbtn"')]
    assert i == sorted(i)
    # 막대·추세 자료가 없어도 현재가·ROI 는 보인다
    h2 = _node("process.stdout.write(m.riskHtml({_sid:'3',px:1,roi:2},''))")
    assert 'class="pr-info"' in h2 and "ROI +2.0%" in h2


def test_one_line_css():
    # 588d 사장님 「가능하면 한화면에 많은 전략을 볼수 있길 바라는거야」 — 카드 한 줄: 추세 칸은 칩까지 한 줄에, 넘치면 자름
    s = JS.read_text(encoding="utf-8")
    assert ".pr-row>.pr-trend .pr-chips{display:inline;" in s
    assert ".pr-row>.pr-trend .pr-hm,.pr-row>.pr-trend .pr-und,.pr-row>.pr-trend .pr-tt{display:none}" in s
    h = _node(f"process.stdout.write(m.riskHtml({json.dumps(K)},''))")
    assert 'class="pr-info"><span class="pr-badge">' in h       # 현재가·ROI 한 줄
