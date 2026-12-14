"""Fix 545 (12/14 사장님 「화면 배치 오류 고치고」) — 관제실 한 줄은 6칸 격자. 배지가 늘어도 한 칸만 쓴다."""
import re
from pathlib import Path

STATIC = Path(__file__).resolve().parents[1] / "app/static"


def test_line_children_match_grid_columns():
    js = (STATIC / "js/auto-control.js").read_text(encoding="utf-8")
    html = (STATIC / "auto-control.html").read_text(encoding="utf-8")
    body = js[js.index("function item(p)"):js.index('<div class="drop">', js.index("function item(p)"))]
    order = [body.index(f'class="{c}"') for c in ("no", "badges", "name", "mini", "quick", "arrow")]
    assert order == sorted(order)
    inner = body[body.index('<span class="badges">'):body.index('<span class="name"')]
    assert "stateBadge(p)" in inner and "legacy_hidden" in inner and "손실 차단" in inner
    assert inner.count("<span") == inner.count("</span>")              # 배지 묶음이 이름 앞에서 닫힌다
    cols = re.search(r"\.line \{ display: grid; grid-template-columns: ([^;]+);", html).group(1).split()
    assert len(cols) == 6 and ".badges {" in html
    assert "/static/js/auto-control.js?v=" in html
