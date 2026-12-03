"""Fix 510 — Fix 508 에서 주석이 `.scalars().all()` 을 먹어 실주문 경로 _active 가 결과 객체를 돌려주던 결함.

증상(12/03 12:01 UTC MEMEUSDT): pump_flip_live.open_live → len(active) TypeError → 4H 회차 전체 중단.
pump_dump_short_live._active 도 같은 줄(행 객체에 .entry_signal_meta 없음).
"""
import pathlib
import re

from app.services import pump_dump_short_live as PDS
from app.services import pump_flip_live as PL


class _Res:
    """SQLAlchemy Result 흉내 — len() 없음, scalars().all() 만 목록."""

    def __init__(self, items):
        self._items = items

    def scalars(self):
        return self

    def all(self):
        return list(self._items)


class _SI:
    def __init__(self, meta=None):
        self.symbol, self.entry_signal_meta = "XUSDT", meta


class _DB:
    def __init__(self, items):
        self.items = items

    def execute(self, _stmt):
        return _Res(self.items)


def test_pump_flip_active_returns_list():
    got = PL._active(_DB([_SI(), _SI()]))
    assert isinstance(got, list) and len(got) == 2


def test_pump_dump_active_returns_list_and_filters_exit_done():
    got = PDS._active(_DB([_SI(), _SI({"exit_done": True})]))
    assert isinstance(got, list) and len(got) == 1


def test_no_query_call_swallowed_by_comment():
    """코드 줄 끝 `)` 뒤 주석 안에 `.scalars()`/`.all()` 등이 붙어 있으면 실행되지 않는다 — 앱 전체 검사."""
    root = pathlib.Path(__file__).resolve().parents[1] / "app"
    pat = re.compile(r"\)\s+#[^\n]*\)\.(scalars|all|first|one|scalar_one_or_none|scalar)\(\)\s*$")
    bad = [f"{p.relative_to(root)}:{i}" for p in root.rglob("*.py")
           for i, ln in enumerate(p.read_text(encoding="utf-8").splitlines(), 1) if pat.search(ln)]
    assert bad == []
