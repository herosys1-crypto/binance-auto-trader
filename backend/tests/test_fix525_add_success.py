"""Fix 525 — 추가하면 성공 확률 (사장님 「이렇게 추가 했을때 성공확율을 분석해서 표현해줘」).
줄마다 같은 추세 30일: 본전 먼저·청산 먼저·미정 막대 + TP1 먼저 + 결판 나면 본전 비율, 표 아래 한 줄 요약."""
import json
import shutil
import subprocess
from pathlib import Path

import pytest

from app.api.v1 import strategy_activity as SA

JS = Path(__file__).resolve().parents[1] / "app" / "static" / "js" / "strategy-activity.js"


def test_scen_odds_tp1_and_win():
    st = (0, 0, 0, 0, 0)
    o = SA.scen_odds("LONG", st, {"be_pct": 22.9, "liq_pct": -49.6, "tp1_pct": 44.3})
    assert o["tp1"] is not None and o["win"] is not None
    # TP1 은 본전보다 멀다 → TP1 먼저 ≤ 본전 먼저
    assert o["tp1"]["fav"] <= o["fav"] + 0.5
    assert abs(o["win"] - o["fav"] / (o["fav"] + o["adv"]) * 100) < 0.1
    # TP1 정보 없음 → tp1 None, 본전은 그대로
    o2 = SA.scen_odds("LONG", st, {"be_pct": 22.9, "liq_pct": -49.6})
    assert o2["tp1"] is None and o2["fav"] == o["fav"]
    # SHORT 방향: 본전·TP1 은 아래(음수)
    o3 = SA.scen_odds("SHORT", st, {"be_pct": -10.0, "liq_pct": 40.0, "tp1_pct": -20.0})
    assert o3 and o3["tp1"] and o3["tp1"]["fav"] <= o3["fav"] + 0.5
    assert SA._win({"fav": 0, "adv": 0}) is None


def test_more_add_more_success_monotone_in_distance():
    st = (0, 0, 0, 0, 0)
    a = SA.scen_odds("LONG", st, {"be_pct": 86.3, "liq_pct": -48.7, "tp1_pct": 118.7})
    b = SA.scen_odds("LONG", st, {"be_pct": 22.9, "liq_pct": -49.6, "tp1_pct": 44.3})
    assert b["fav"] > a["fav"]          # 본전이 가까울수록 30일 안 본전 확률이 높다


def _run(k):
    node = shutil.which("node")
    if not node:
        pytest.skip("node 없음")
    src = f"const m=require({json.dumps(str(JS))});process.stdout.write(m.riskHtml({json.dumps(k)},''))"
    return subprocess.run([node, "-e", src], capture_output=True, text=True, encoding="utf-8", check=True).stdout


def test_render_bar_and_summary():
    t0 = {"fav": 9.2, "adv": 5.7, "und": 85.1, "win": 61.7, "tp1": {"fav": 5.9, "adv": 5.9, "und": 88.2, "win": 50.0}}
    t1 = {"fav": 50.3, "adv": 4.4, "und": 45.3, "win": 92.0, "tp1": {"fav": 31.0, "adv": 4.6, "und": 64.4, "win": 87.1}}
    k = {"_sid": "1", "px": 0.0103, "roi": -92.5,
         "scen": [{"add": 0, "avg": 0.019, "be_pct": 86.3, "tp1_pct": 118.7, "liq_pct": -48.7, "risk_margin": 9713, "t30": t0},
                  {"add": 10000, "avg": 0.0126, "be_pct": 22.9, "tp1_pct": 44.3, "liq_pct": -49.6, "risk_margin": 19713, "t30": t1},
                  {"add": 2000, "avg": 0.016, "be_pct": 55.5, "tp1_pct": 82.6, "liq_pct": -49.1, "risk_margin": 11713, "t30": None}]}
    h = _run(k)
    assert h.count("pr-okbar") == 2 and "본전 50.3%" in h and "청산 4.4%" in h and "미정 45%" in h
    assert "🎯 TP1 31%" in h and "결판 나면 본전 <b" in h and "92%" in h
    assert "pr-oksum" in h and "9.2% → 50.3%" in h and "+41.1%p" in h and "9,713 → 19,713" in h
    assert '<span class="pr-mut">—</span>' in h          # t30 없는 줄


def test_summary_absent_without_base():
    k = {"_sid": "1", "px": 1, "roi": 0, "scen": [{"add": 0, "avg": 1, "be_pct": -1, "tp1_pct": 5, "liq_pct": -50, "risk_margin": 10, "t30": None}]}
    assert "pr-oksum" not in _run(k)
