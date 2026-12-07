"""Fix 522 — 포지션 위험 칸 카드 모양(휴대폰 대응) · 사장님 「보기 좋고 한눈에 파악할수 있게 정리해줘 휴대폰에서 볼때도 잘 볼수 있게 해줘」."""
import json
import shutil
import subprocess
from pathlib import Path

import pytest

JS = Path(__file__).resolve().parents[1] / "app" / "static" / "js" / "strategy-activity.js"
K = {"_sid": "7", "px": 0.0131, "roi": -79.1,
     "risk": {"danger": "위험", "p_fav": 51.1, "p_adv": 48.9, "fav": {"name": "TP1 <b>"}, "adv": {"name": "강제청산"}, "lo": 28.8, "hi": 66.9},
     "levels": [{"kind": "adv", "name": "강제청산", "price": 0.0065, "dist": -50.1}], "force_sl_off": True,
     "chart": {"bull": ["일봉 돌파"], "bear": ["4H EMA20 아래"], "chg24": 9.9, "chg7d": -17.8},
     "scen": [{"add": 0, "avg": 0.0217, "be_pct": 65.6, "p_be": [57.9, 35.6, 73.7], "tp1_pct": 94.4, "liq_pct": -50.1, "risk_margin": 25872},
              {"add": 2000, "avg": 0.0204, "be_pct": 55.7, "p_be": [61.1, 38.8, 76.9], "tp1_pct": 82.8, "liq_pct": -50.1, "risk_margin": 27872}]}


def _run(k, extra=""):
    node = shutil.which("node")
    if not node:
        pytest.skip("node 없음")
    src = f"const m=require({json.dumps(str(JS))});process.stdout.write(m.riskHtml({json.dumps(k)},{json.dumps(extra)}))"
    return subprocess.run([node, "-e", src], capture_output=True, text=True, encoding="utf-8", check=True).stdout


def test_card_parts():
    h = _run(K, '<div class="pr-note">x</div>')
    assert h.startswith('<div class="pr-card" style="--pr-c:#ef4444">')
    for s in ("pr-badge", "pr-bar", "pr-tiles", "pr-chip pr-up", "pr-chip pr-dn", "pr-warn", "pr-t", "pr-note"):
        assert s in h
    # 휴대폰에서 열 이름 대신 쓰는 라벨
    for lab in ("평단", "본전까지", "본전 먼저", "청산까지", "청산되면 잃음"):
        assert f'data-l="{lab}"' in h
    assert "25,872" in h and "+2,000" in h
    assert 'data-l="📈 성공 확률(추세·30일)"' in h       # Fix 524 열 → Fix 525 성공 확률


def test_trend_block():
    k = dict(K, trend={"state": [["4H EMA20 위", True], ["7일 상승", False]],
                       "bar": {"fav": 10.3, "adv": 4.4, "und": 85.3, "n": 2524, "level": "같은 추세", "clamped": False}})
    k["scen"] = [dict(K["scen"][0], t30={"fav": 52.2, "adv": 3.9, "und": 43.9})]
    h = _run(k)
    assert "📈 추세 반영 · 30일 안" in h and "둘 다 안 닿음 85.3%" in h and "본전 52.2%" in h and "청산 3.9%" in h
    assert "pr-chip pr-up" in h and "✖ 7일 상승" in h


def test_escape_and_empty():
    h = _run(K)
    assert "TP1 &lt;b&gt;" in h and "TP1 <b>" not in h
    assert _run(None) == ""


def test_mobile_css_beats_page_table_rule():
    s = JS.read_text(encoding="utf-8")
    # index.html 모바일 규칙 `.strategies-table-wrap table { min-width: 520px !important }` 보다 구체적이어야 표가 카드 안에 들어온다
    assert ".pr-card table.pr-t{width:100% !important;min-width:0 !important}" in s
    assert "@media (max-width:767px)" in s and "position:sticky;left:0" in s
