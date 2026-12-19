"""Fix 570 — 새 전략 심볼 자동완성: 브라우저 기본 목록 대신 직접 그린 목록(모바일에서 눌러 선택)."""
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

STATIC = Path(__file__).resolve().parent.parent / "app" / "static"
HTML = (STATIC / "index.html").read_text(encoding="utf-8")
JS = STATIC / "js" / "symbol-picker.js"


def test_inputs_do_not_use_browser_datalist():
    for i in ("cm-symbol", "cm-multi-add-input"):
        tag = re.search(rf'<input id="{i}"[^>]*>', HTML, re.S).group(0)
        assert " list=" not in tag and 'autocomplete="off"' in tag
    assert '<datalist id="cm-symbol-list"></datalist>' in HTML      # 자료는 그대로(시세 쪽 완성 심볼 확인이 같이 씀)
    assert HTML.count("/static/js/symbol-picker.js") == 1
    assert ".toast { pointer-events: none;" in HTML                  # 알림이 목록 위에 떠도 눌림은 목록으로


@pytest.mark.skipif(not shutil.which("node"), reason="node 없음")
def test_match_order_and_limit():
    code = f"""
const {{ matchSymbols: m }} = require({json.dumps(str(JS))});
const o = ['1000USELESSUSDT','BTCUSDT','USELESSUSDT','USDCUSDT'].map(v => ({{value: v}}));
const v = (q, n) => m(o, q, n).map(x => x.value);
console.log(JSON.stringify([v('useless'), v(' btc '), v(''), v('zzz'), v('usdt', 2), v('.*')]));
"""
    out = subprocess.run(["node", "-e", code], capture_output=True, text=True, encoding="utf-8", check=True).stdout
    assert json.loads(out) == [["USELESSUSDT", "1000USELESSUSDT"], ["BTCUSDT"], [], [], ["1000USELESSUSDT", "BTCUSDT"], []]


def test_fix571_obv_text_matches_live_behavior():
    """OBV 창 안내문 = 운영 동작(probe). 손절·TP1 기본값이 바뀌면 글도 같이 고치게 묶는다."""
    from app.core.risk_constants import FORCE_SL_ROI_NEW_DEFAULT, TRAILING_RETRACE_PCT
    js = (Path(__file__).resolve().parent.parent / "app/static/js/cm-open-modal.js").read_text(encoding="utf-8")
    assert f"손실 ROI −{int(FORCE_SL_ROI_NEW_DEFAULT)}% = 전량 청산" in js
    assert f"최고 ROI 에서 {int(TRAILING_RETRACE_PCT)}%p" in js
    assert "2~N단계 = 트리거" not in js
