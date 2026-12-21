"""🔗 Fix 590 (2026-12-22 사장님 「모니터링중인 심볼을 선택하면 https://www.binance.com/en/futures/ … 선택한 심볼코인 차트로 연결해줘」).
공용 bnFut(more-list.js) → 4H 전고점 돌파·힘 빠짐 감시 · 그림자 가족 진행 · 급등 정점 카드의 심볼이 바이낸스 선물 차트 새 탭 링크."""
import json
import shutil
import subprocess
from pathlib import Path

import pytest

JS = Path(__file__).resolve().parents[1] / "app" / "static" / "js"


def _node(src):
    node = shutil.which("node")
    if not node:
        pytest.skip("node 없음")
    r = subprocess.run([node, "-e", src], capture_output=True, text=True, encoding="utf-8", timeout=30)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout.strip().splitlines()[-1])


def _run(calls):
    lib = (JS / "more-list.js").read_text(encoding="utf-8")
    src = ("global.window = global; global.localStorage = {getItem(){return null}, setItem(){}};\n" + lib +
           f"\nconsole.log(JSON.stringify({calls}));")
    return _node(src)


def test_link_points_to_futures_chart_new_tab():
    out = _run("[bnFut('BTCUSDT'), bnFut('SKYAIUSDT', 'SKYAI'), bnFutUrl(' ethusdt ')]")
    a, b, url = out
    assert 'href="https://www.binance.com/en/futures/BTCUSDT"' in a and 'target="_blank"' in a and 'rel="noopener"' in a
    assert "event.stopPropagation()" in a and ">BTCUSDT</a>" in a
    assert 'href="https://www.binance.com/en/futures/SKYAIUSDT"' in b and ">SKYAI</a>" in b
    assert url == "https://www.binance.com/en/futures/ETHUSDT"


def test_escapes_and_empty():
    out = _run("[bnFut('A<b>\"USDT'), bnFut('', 'x<y'), bnFut('哈基米USDT')]")
    bad, empty, cn = out
    assert "<b>" not in bad and "&lt;b&gt;" in bad and "%3CB%3E" in bad      # 글자도 주소도 이스케이프
    assert empty == "x&lt;y"                                                  # 심볼 없으면 링크 없이 글자만
    assert "futures/%E5%93%88%E5%9F%BA%E7%B1%B3USDT" in cn


def test_cards_use_link():
    bd = (JS / "bdiv-watch.js").read_text(encoding="utf-8")
    pf = (JS / "pump-flip.js").read_text(encoding="utf-8")
    sa = (JS / "strategy-activity.js").read_text(encoding="utf-8")
    assert bd.count("fut(r.symbol") == 1 and bd.count("fut(o.symbol") == 1 and bd.count("fut(c.symbol") == 1
    assert pf.count("fut(t.symbol)") == 2 and pf.count("fut(w.symbol)") == 1
    assert "window.bnFut(r.symbol)" in sa
