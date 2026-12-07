"""📈 Fix 524 추세 반영 「30일 안에 어느 쪽에 먼저 닿나」 (표시 전용 · 주문 없음).

사장님 2026-12-07 「추세를 반영해서 알려줘 앞으로 진행중인 전략인스턴스는 추세를 반영한 분석도 같이 알려줘」·「여기도 추세를 반영한것도 같이 넣어줘」.

거리 공식(Fix 518 risk_for)은 추세를 안 본다 → 과거 실측 표로 보완한다.
  표 = scripts/entry_condition_study/trend_odds_table_build_2026_12_07.py 가 522종목·180일 1시간봉으로 만든 것
       (하루 1번 출발점 · 출발가 대비 유리 +u% / 불리 −d% 중 30일 안에 먼저 닿은 쪽, 같은 1시간 봉이면 불리 · 둘 다 아니면 미정).
  추세 상태 5칸(방향 기준 「유리」=1): 4H EMA20 · 4H EMA50 · 일봉 EMA20 · 일봉 EMA50 · 7일 변화 — state_bits() 하나를 연구와 서버가 같이 쓴다.
  조회 = 같은 5칸 → 4H·일봉 4칸 → 일봉 2칸 → 전체 순으로 표본이 MIN_N 이상인 첫 단계 · 격자 사이는 이중 선형 보간.
한계(화면에 적는다): 지금 상장된 종목만(상장폐지 없음 → 청산 쪽 과소) · 펀딩비 없음 · 30일 기한.
"""
from __future__ import annotations

import json
import os
from functools import lru_cache

FAV_GRID = (2, 4, 6, 8, 10, 12.5, 15, 17.5, 20, 25, 30, 35, 40, 45, 50, 60, 70, 80, 90, 100, 120, 140, 160, 200)
ADV_GRID = (5, 10, 15, 20, 25, 30, 35, 40, 45, 50, 55, 60, 65, 70, 75, 80, 85, 90, 95)
MIN_N = 300            # Claude가 정함 — 이보다 표본이 적은 단계는 건너뛰고 넓힌다
LEVELS = ("같은 추세", "비슷한 추세", "일봉 추세만", "추세 무시")
NAMES = {"LONG": ("4H EMA20 위", "4H EMA50 위", "일봉 EMA20 위", "일봉 EMA50 위", "7일 상승"),
         "SHORT": ("4H EMA20 아래", "4H EMA50 아래", "일봉 EMA20 아래", "일봉 EMA50 아래", "7일 하락")}
TABLE_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "trend_odds_table.json")


def _ema_last(xs: list[float], n: int) -> float | None:
    if len(xs) < n:
        return None
    a, e = 2 / (n + 1), None
    for x in xs:
        e = x if e is None else a * x + (1 - a) * e
    return e


def state_bits(px: float, c4: list[float], cd: list[float], c7: float | None, side: str) -> tuple[int, ...] | None:
    """px = 지금 가격 · c4 = 마감 4H 종가(시간순) · cd = 마감 일봉 종가 · c7 = 168시간 전 1H 종가.
    LONG 은 「위/상승」=1, SHORT 는 「아래/하락」=1. 자료가 모자라면 None."""
    e = (_ema_last(c4, 20), _ema_last(c4, 50), _ema_last(cd, 20), _ema_last(cd, 50))
    if None in e or not px or not c7 or px <= 0 or c7 <= 0:
        return None
    up = (px > e[0], px > e[1], px > e[2], px > e[3], px > c7)
    return tuple(int(u if side == "LONG" else not u) for u in up)


@lru_cache(maxsize=1)
def load_table(path: str = TABLE_PATH) -> dict | None:
    try:
        with open(path, encoding="utf-8") as f:
            t = json.load(f)
        if tuple(t.get("fav_grid") or ()) != FAV_GRID or tuple(t.get("adv_grid") or ()) != ADV_GRID:
            return None
        return t
    except Exception:  # noqa: BLE001 — 표시용 (표가 없으면 칸을 숨긴다)
        return None


def _key(s: tuple[int, ...]) -> str:
    return "".join(str(int(x)) for x in s)


def _counts(table: dict, side: str, states: list[str]) -> list | None:
    """여러 상태 칸의 [fav, adv, und] 격자를 더한다."""
    acc = None
    for k in states:
        g = (table.get(side) or {}).get(k)
        if g is None:
            continue
        if acc is None:
            acc = [[list(c) for c in row] for row in g]
        else:
            for i, row in enumerate(g):
                for j, c in enumerate(row):
                    for z in range(3):
                        acc[i][j][z] += c[z]
    return acc


def _bracket(grid: tuple, x: float) -> tuple[int, int, float, bool]:
    if x <= grid[0]:
        return 0, 0, 0.0, x < grid[0]
    if x >= grid[-1]:
        return len(grid) - 1, len(grid) - 1, 0.0, x > grid[-1]
    for i in range(len(grid) - 1):
        if grid[i] <= x <= grid[i + 1]:
            return i, i + 1, (x - grid[i]) / (grid[i + 1] - grid[i]), False
    return len(grid) - 1, len(grid) - 1, 0.0, True


def odds(side: str, state: tuple[int, ...] | None, fav_pct: float, adv_pct: float, table: dict | None = None) -> dict | None:
    """유리 거리 fav_pct(%)·불리 거리 adv_pct(%) → {fav, adv, und (30일 안 %), n, level, clamped}."""
    table = table if table is not None else load_table()
    side = (side or "").upper()
    if table is None or side not in ("LONG", "SHORT") or state is None or len(state) != 5:
        return None
    try:
        fav_pct, adv_pct = abs(float(fav_pct)), abs(float(adv_pct))
    except (TypeError, ValueError):
        return None
    if not (fav_pct == fav_pct and adv_pct == adv_pct) or fav_pct <= 0 or adv_pct <= 0:
        return None
    all_keys = list((table.get(side) or {}).keys())
    k = _key(state)
    groups = ([k], [x for x in all_keys if x[:4] == k[:4]], [x for x in all_keys if x[2:4] == k[2:4]], all_keys)
    i0, i1, fi, cf = _bracket(FAV_GRID, fav_pct)
    j0, j1, fj, ca = _bracket(ADV_GRID, adv_pct)
    for lvl, keys in enumerate(groups):
        g = _counts(table, side, keys)
        if g is None:
            continue
        cells = [g[i0][j0], g[i0][j1], g[i1][j0], g[i1][j1]]
        n = min(sum(c) for c in cells)
        if n < MIN_N and lvl < len(groups) - 1:
            continue
        if n <= 0:
            return None
        rate = lambda c, z: c[z] / sum(c)
        out = {}
        for z, name in enumerate(("fav", "adv", "und")):
            a = rate(g[i0][j0], z) * (1 - fj) + rate(g[i0][j1], z) * fj
            b = rate(g[i1][j0], z) * (1 - fj) + rate(g[i1][j1], z) * fj
            out[name] = round((a * (1 - fi) + b * fi) * 100, 1)
        out.update({"n": n, "level": LEVELS[lvl], "clamped": bool(cf or ca)})
        return out
    return None


def describe(side: str, state: tuple[int, ...] | None) -> list[list]:
    """화면용 [이름, 충족 여부] 목록."""
    if state is None:
        return []
    return [[nm, bool(v)] for nm, v in zip(NAMES.get((side or "").upper(), NAMES["LONG"]), state)]
