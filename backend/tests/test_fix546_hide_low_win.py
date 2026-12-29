"""Fix 546 (12/14 사장님 「승율이 90%이하는 모두 자동매매에서 숨김으로」) — 관제실 기본 화면에서만 숨긴다. 실주문 ON·보유 중인 줄은 숨기지 않는다."""
import json
import shutil
import subprocess
from pathlib import Path

import pytest

from app.services import auto_control as AC

JS = (Path(__file__).resolve().parents[1] / "app/static/js/auto-control.js").read_text(encoding="utf-8")


def test_allow_list_is_real_lines():
    ids = {AC.line_id(p) for p in AC.panels()}
    assert set(AC.WIN_OVER_90) <= ids and set(AC.WIN_OVER_90) == {"pumpflip", "pumpflipi4", "npl", "bundle_mode"}
    src = (Path(__file__).resolve().parents[1] / "app/services/auto_control_state.py").read_text(encoding="utf-8")
    assert '"win_note": WIN_OVER_90.get(line_id(p))' in src


@pytest.mark.skipif(shutil.which("node") is None, reason="node 없음")
def test_hide_rule_runs():
    fn = JS[JS.index("function canOrder(p)"):JS.index("function toggleLow()")]
    P = {"on": dict(state="on", halt_exempt=True), "live": dict(state="off", live=2), "wait": dict(state="on", halt_exempt=False), "legacy": dict(state="on", legacy_hidden=True, halt_exempt=True), "good": dict(state="shadow", win_note="x"), "low": dict(state="shadow", live=0),
         "off": dict(state="off"), "gate": dict(state="gate_only"), "edit": dict(state="off", gate=dict(key="k")), "edit2": dict(state="off", ctls=[dict(key="z"), dict(key="k", label="L")]), "shelf": dict(state="off", shelved=True)}
    code = "let SHOW_LOW=false; const STATE={halted:true}; const CHANGES={k:'on'};" + fn + f"const P={json.dumps(P)};" + \
        "const f=q=>Object.keys(P).filter(k=>isHidden(P[k],q)); const a=f(''), b=f('x'); STATE.halted=false; const c=f(''); SHOW_LOW=true; console.log(JSON.stringify([a,b,f(''),c]))"
    out = subprocess.run(["node", "-e", code], capture_output=True, text=True, encoding="utf-8", check=True).stdout
    assert json.loads(out) == [["wait", "legacy", "low", "off", "gate"], [], [], ["legacy", "low", "off", "gate"]]


def test_bulk_buttons_touch_only_visible_lines():
    """목록과 같은 조건(숨김·켜진 것만·검색)을 쓴다 (교차 감사)."""
    i = JS.index("function sectionSet("); j = JS.index("list.forEach", i)
    assert "isVisible(p, q, onlyOn)" in JS[i:j] and "const match = p => isVisible(p, q, onlyOn)" in JS
