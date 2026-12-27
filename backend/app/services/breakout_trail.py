"""🧪 Fix 596 일봉 돌파 진입 + 따라가는 손절 (LONG·SHORT) — 순수 판정 (2026-12-27 사장님 「응, 그림자로 개발하고 시험해줘」).

주문·DB·네트워크·시계 없음. 근거: scripts/entry_condition_study/breakout_trail_study_2026_12_27.py (D-244).
  2021~2026-10 연 +13%·낙폭 14%·사전등록 6/7. 🚨 2024 이후는 0 과 구별 안 됨 → 그림자로 새 자료를 쌓아 판정한다.
숫자는 모두 Claude가 정함(터틀 규칙의 흔한 값). 결과를 보고 바꾸지 않는다 — 바꾸면 새 갈래(mode)로 따로 센다.

사전등록 판정 (2026-12-27 고정): 중간 점검 2027-03-31(판정 아님) · 판정 = 닫힌 거래 150건 또는 2027-08-31 먼저.
  통과 = 자본 0.25%/벌 재현 순수익 > 0 · 건당 R 평균의 날 묶음 부트스트랩 90% 하한 > 0 · 같은 날·같은 방향 무작위 종목보다 큼 · 낙폭 ≤ 25%.
  20일·55일이 같은 날 같은 종목을 두 번 세므로 합쳐서도 센다 · 2일 넘게 늦게 처리한 행(created_at − opened_at)을 뺀 값도 함께 본다.
  청산 이유가 「봉빠짐」「폐지추정」인 행(실제 손절가를 모름)을 뺀 값도 함께 본다.
  LONG 과 SHORT 는 따로도 보고한다(연구에서 SHORT 신호는 「100일선 아래면 숏」과 뚜렷이 다르지 않았다).

불변식 (tests/properties/test_pbt_breakout_trail.py):
  B1 판정일 d 의 결과는 d 뒤 봉이 있든 없든 같다(미래 참조 없음).   B2 손절선은 유리한 쪽으로만 움직인다.
  B3 자료가 모자라면 닫았다고 추측하지 않는다(gap).               B4 방향별 열린 벌 ≤ SIDE_MAX · 같은 (종목, N) 은 하나.
"""
from __future__ import annotations

from statistics import median

D1 = 86_400_000
LOOKBACKS = (20, 55)
SMA_N, ATR_N, LIQ_N, MIN_AGE = 100, 20, 30, 130
K_ATR = 3.0
TOP_N, MIN_QV = 30, 10_000_000.0
SIDE_MAX = 16
RISK_PCT, NOTIONAL_MAX = 0.25, 10.0          # 성적 재현용: 한 벌 위험·명목(자본 대비 %) — 그림자라 주문 크기가 아니다
FEE_IN, FEE_OUT = 0.10, 0.20                 # % · 나갈 때는 손절 미끄러짐 0.10 포함
STABLES = frozenset({"USDCUSDT", "BUSDUSDT", "TUSDUSDT", "FDUSDUSDT", "USDPUSDT", "BTCDOMUSDT", "DEFIUSDT", "FOOTBALLUSDT", "BLUEBIRDUSDT", "BTCSTUSDT"})


def mode_of(n: int) -> str:
    return f"brk{n}"


MODES = tuple(mode_of(n) for n in LOOKBACKS)


def _index(bars: list[dict], day: int) -> int | None:
    """t == day 인 봉의 자리 (뒤에서부터 — 보통 끝쪽)."""
    for i in range(len(bars) - 1, -1, -1):
        if bars[i]["t"] == day:
            return i
        if bars[i]["t"] < day:
            return None
    return None


def _window(bars: list[dict], i: int, n: int) -> list[dict] | None:
    """i 로 끝나는 n 개가 하루도 안 빠지고 값이 멀쩡하면 그 봉들."""
    if i is None or i - n + 1 < 0 or i >= len(bars):
        return None
    w = bars[i - n + 1:i + 1]
    if any(b["t"] - a["t"] != D1 for a, b in zip(w, w[1:])):
        return None
    return w if all(_ok(b) for b in w) else None


def _ok(b: dict) -> bool:
    return all(0 < b[k] < 1e15 for k in ("o", "h", "l", "c")) and b["l"] <= min(b["o"], b["c"]) and b["h"] >= max(b["o"], b["c"]) and 0 <= b["qv"] < 1e18      # NaN·무한대·말이 안 되게 큰 값 = 깨진 봉


def atr20(bars: list[dict], i: int) -> float | None:
    w = _window(bars, i, ATR_N + 1)
    if w is None:
        return None
    return sum(max(b["h"] - b["l"], abs(b["h"] - a["c"]), abs(b["l"] - a["c"])) for a, b in zip(w, w[1:])) / ATR_N


def rank(data: dict[str, list[dict]], day: int) -> list[str]:
    """그날까지의 30일 거래대금 중앙값 상위 TOP_N."""
    got = []
    for sym, bars in data.items():
        i = _index(bars, day)
        if sym in STABLES or i is None or i + 1 < MIN_AGE or _window(bars, i, SMA_N) is None:    # 상장 130일 이상 · 최근 100일은 하루도 안 빠짐
            continue
        q = median(b["qv"] for b in bars[i - LIQ_N + 1:i + 1])
        if q >= MIN_QV:
            got.append((-q, sym))
    return [s for _, s in sorted(got)[:TOP_N]]


def signals(data: dict[str, list[dict]], day: int, open_keys: set, side_count: dict[str, int]) -> list[dict]:
    """day 봉 마감 뒤의 신호 → 다음 날 시가에 진입할 벌. 한도까지 거래대금 순서로."""
    cnt = {"LONG": int(side_count.get("LONG", 0)), "SHORT": int(side_count.get("SHORT", 0))}
    out: list[dict] = []
    for r, sym in enumerate(rank(data, day), 1):
        bars = data[sym]
        i = _index(bars, day)
        a, c = atr20(bars, i), bars[i]["c"]
        if a is None:
            continue
        dist = K_ATR * a / c
        if not 0.01 < dist < 0.9:
            continue
        ma = sum(b["c"] for b in bars[i - SMA_N + 1:i + 1]) / SMA_N
        for n in LOOKBACKS:
            prev = [b["c"] for b in bars[i - n:i]]
            side = "LONG" if c > max(prev) and c > ma else "SHORT" if c < min(prev) and c < ma else None
            if side is None or (sym, n) in open_keys or cnt[side] >= SIDE_MAX:
                continue
            cnt[side] += 1
            out.append({"symbol": sym, "n": n, "side": side, "dist": dist, "rank": r, "close": c})
    return out


def first_stop(side: str, entry: float, dist: float) -> float:
    return entry * (1 - dist) if side == "LONG" else entry * (1 + dist)


def replay(side: str, entry: float, sl0: float, entry_t: int, bars: list[dict], upto: int) -> dict:
    """진입일부터 upto(포함)까지 다시 돌린다 — 저장된 손절선을 믿지 않고 봉에서 매번 같은 답을 낸다."""
    s = 1 if side == "LONG" else -1
    res = {"closed": False, "price": None, "t": None, "gap": False}        # gap 이면 price·t = 빠지기 직전 봉의 종가·날짜(없으면 None)
    stop, best, seen = sl0, entry, {}
    i = _index(bars, entry_t)
    day = entry_t
    while day <= upto:
        if i is None or i >= len(bars) or bars[i]["t"] != day or not _ok(bars[i]):
            return {**res, **seen, "stop": stop, "best": best, "gap": True}
        b = bars[i]
        if (b["l"] <= stop) if s > 0 else (b["h"] >= stop):
            px = b["o"] if s * (b["o"] - stop) <= 0 else stop
            return {**res, "closed": True, "price": px, "t": day, "stop": stop, "best": best}
        a = atr20(bars, i)
        if a is None:
            return {**res, **seen, "stop": stop, "best": best, "gap": True}
        best = max(best, b["c"]) if s > 0 else min(best, b["c"])
        t = best - s * K_ATR * a
        stop = max(stop, t) if s > 0 else min(stop, t)
        seen = {"price": b["c"], "t": day}
        day += D1
        i += 1
    return {**res, "stop": stop, "best": best}


def net_pct(side: str, entry: float, exit_: float) -> float:
    """1배·펀딩 제외 순수익 % (수수료·미끄러짐 뺌)."""
    move = (exit_ / entry - 1) * (1 if side == "LONG" else -1)
    return move * 100 - FEE_IN - FEE_OUT * exit_ / entry


def r_of(pct: float, entry: float, sl0: float) -> float:
    """순수익 % → R (첫 손절까지 거리 = 1R)."""
    return pct / (abs(sl0 / entry - 1) * 100)
