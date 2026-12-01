"""Fix 500 — 그림자 현황 카드 (요약 함수 · 화면 연결)."""
from pathlib import Path

from app.api.v1 import pump_flip as A

ROOT = Path(__file__).resolve().parents[1]


def test_summarize_agg_by_side():
    s = A.summarize_agg([("SHORT", 2, -15.4, 1, -40.2), ("LONG", 1, 49.8, 1, 49.8), ("X", 3, 1.0, 1, 0.0)])
    assert s["SHORT"] == {"n": 2, "wins": 1, "sum": -15.4, "avg": -7.7, "worst": -40.2}
    assert s["LONG"]["n"] == 1 and s["ALL"] == {"n": 3, "wins": 2, "sum": 34.4}
    e = A.summarize_agg([])
    assert e["SHORT"]["avg"] is None and e["ALL"]["n"] == 0


def test_card_wired_and_not_legacy():
    html = (ROOT / "app/static/index.html").read_text(encoding="utf-8")
    assert 'id="pump-flip-card" class="card' in html and 'id="pump-flip-card" data-legacy' not in html
    assert "/static/js/pump-flip.js" in html
    router = (ROOT / "app/api/router.py").read_text(encoding="utf-8")
    assert "include_router(pump_flip_router)" in router


def test_route_registered():
    from app.api.router import api_router
    assert any(getattr(r, "path", "").endswith("/pump-flip/status") for r in api_router.routes)
