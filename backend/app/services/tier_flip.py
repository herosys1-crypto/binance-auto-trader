"""🔄 Fix 607 급등 SHORT → 손절되면 LONG 뒤집기 — 순수 판정 (2027-01-01 사장님 「일반에서 실패하면 롱으로 진입도 가정해서 만들어줘」 · 「LONG 뒤집기 전략 가상매매로 개발하고 시험해줘」).

주문·DB·네트워크·시계 없음. 근거: scripts/entry_condition_study/tier_flip_long_study_2027_01_01.py · tier_flip_long_attack (D-290).
  한 종목의 순환 = 일반(30일 저가의 3배) 새 고점이 꺾이면 SHORT → 손절이면 다음 봉 LONG → 극단 10배 · 초극단 20배 새 고점에서 다시 SHORT.
  과거 2024~26 순환 674번 평균 +2.5%(100 USDT 씩), LONG 승률 31%. 🚨 여러 전략을 시험한 끝에 남은 것이라 가상으로 새 자료를 쌓아 판정한다.
배수 3·10·20 은 사장님, 나머지 숫자는 Claude가 정함(2021~23 으로 고름). 결과를 보고 바꾸지 않는다 — 바꾸면 새 mode 로 따로 센다.

사전등록 판정 (2027-01-01 고정): 중간 점검 2027-03-31(판정 아님) · 판정 = 끝난 순환 100개 또는 2027-12-31 먼저.
  통과 = 순환 평균 > 0 · 주 묶음 부트스트랩 90% 하한 > 0 · 가장 번 종목 5개를 빼도 > 0 · 동시 10자리 계좌 재현 낙폭 ≤ 40%. 통과해도 실주문은 사장님 결정.

불변식 (tests/properties/test_pbt_tier_flip.py):
  T1 뒤 봉이 있든 없든 앞 판정은 같다.          T2 나눠 처리하나 한 번에 처리하나, 두 번 처리하나 거래가 같다.
  T3 거래는 겹치지 않고 단계는 1→2→3 한 번씩.    T4 1단계 손절 바로 다음 거래는 언제나 LONG 이고, LONG 은 그때만 열린다.
  T5 봉이 빠지면 추측해서 닫지 않는다(gap).
"""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from math import isfinite

H1 = 3_600_000
N7, N30, N24 = 168, 720, 24                  # 7일 · 30일 · 24시간(1시간봉 수)
WARM = 336                                   # 신호 앞에 이어져 있어야 하는 봉
MIN_QV = 10_000_000.0
IDLE_END = 720                               # 고점 뒤 이만큼 새 신호가 없으면 순환 끝
COST = 0.2                                   # 왕복 비용 %


@dataclass(frozen=True)
class Leg:
    name: str
    side: int                                # +1 LONG · −1 SHORT
    sl: float
    tp: float
    hold: int                                # 최장 봉 수(진입 봉 포함)


LONG1 = "tf_l1"
SHORTS = ("tf_s1", "tf_s2", "tf_s3")
MULT = (3.0, 10.0, 20.0)
LEGS = {
    "tf_s1": Leg("일반 SHORT", -1, 0.15, 0.20, 168),
    LONG1: Leg("뒤집은 LONG", 1, 0.25, 1.00, 169),
    "tf_s2": Leg("극단 SHORT", -1, 0.15, 0.20, 168),
    "tf_s3": Leg("초극단 SHORT", -1, 0.15, 0.20, 168),
}


def ok_price(b: dict) -> bool:
    try:
        return all(isfinite(b[k]) and 0 < b[k] < 1e15 for k in ("o", "h", "l", "c")) and b["l"] <= min(b["o"], b["c"]) and b["h"] >= max(b["o"], b["c"])
    except (KeyError, TypeError):
        return False


def ok_bar(b: dict) -> bool:
    try:
        return ok_price(b) and isfinite(b["qv"]) and 0 <= b["qv"] < 1e18
    except (KeyError, TypeError):
        return False


def last_run(bars: list[dict], upto: int) -> list[dict]:
    """upto 까지의 봉 가운데 마지막으로 빠짐없이 이어진 구간."""
    out: list[dict] = []
    for b in reversed([b for b in bars if b["t"] <= upto]):
        if not ok_bar(b) or (out and out[-1]["t"] - b["t"] != H1):
            break
        out.append(b)
    return out[::-1]


def _rolling(xs: list[float], n: int, sign: int) -> list[float]:
    """뒤로 n 개의 최대(sign=1) 또는 최소(sign=-1). 앞쪽은 있는 만큼."""
    q: deque = deque()
    out = []
    for i, x in enumerate(xs):
        while q and sign * xs[q[-1]] <= sign * x:
            q.pop()
        q.append(i)
        if q[0] <= i - n:
            q.popleft()
        out.append(xs[q[0]])
    return out


def levels(mode: str | Leg, entry: float) -> tuple[float, float]:
    """(손절선, 익절선)."""
    g = mode if isinstance(mode, Leg) else LEGS[mode]
    return entry * (1 - g.side * g.sl), entry * (1 + g.side * g.tp)


def replay(mode: str | Leg, entry: float, entry_t: int, bars: list[dict], upto: int) -> dict:
    """진입 봉부터 upto 봉까지. 손절 먼저, 진입 봉에서는 익절을 보지 않는다. 봉이 빠지면 닫았다고 추측하지 않는다."""
    res = {"closed": False, "price": None, "end": None, "why": None, "gap": False, "last": None}
    g, (stop, take), by = mode if isinstance(mode, Leg) else LEGS[mode], levels(mode, entry), {b["t"]: b for b in bars if entry_t <= b["t"] <= upto}
    up = g.side > 0
    for k in range(g.hold):
        t = entry_t + k * H1
        if t > upto:
            return res
        b = by.get(t)
        if b is None or not ok_price(b):
            return {**res, "gap": True}
        op = entry if k == 0 else b["o"]
        if b["l"] <= stop if up else b["h"] >= stop:
            hit = (min(stop, op) if up else max(stop, op), "손절")
        elif k and (b["h"] >= take if up else b["l"] <= take):
            hit = (take, "익절")
        else:
            hit = (b["c"], "기한") if k == g.hold - 1 else None
        if hit:
            return {**res, "closed": True, "price": hit[0], "why": hit[1], "end": t + H1}
        res["last"] = (t, b["c"])
    return res


class _View:
    """이어진 구간 하나의 이동 최고·최저·거래대금."""

    def __init__(self, run: list[dict]):
        self.run, self.t0 = run, run[0]["t"]
        self.h7 = _rolling([b["h"] for b in run], N7, 1)
        self.l30 = _rolling([b["l"] for b in run], N30, -1)

    def signal(self, i: int, stage: int, peak: float) -> bool:
        run = self.run
        b, top = run[i], self.h7[i]
        if i < WARM or stage >= len(SHORTS) or not (b["c"] < b["o"] and b["c"] < run[i - 1]["c"]) or top <= peak:
            return False
        k = max(range(i - 2, i + 1), key=lambda j: run[j]["h"])                 # 같은 값이면 앞 봉
        if run[k]["h"] < top or top < MULT[stage] * self.l30[k] or (stage == 0 and top < MULT[0] * self.l30[i]):
            return False
        return sum(x["qv"] for x in run[i - N24 + 1:i + 1]) >= MIN_QV


def walk(bars: list[dict], legs: list[dict], since: int, upto: int, opens: dict[int, float], young: bool = False) -> dict:
    """현재 순환(legs)을 이어 since~upto 의 새 사건을 시간순으로. 순환 상태는 legs 와 봉에서 매번 다시 센다.

    legs = [{mode, signal_t, entry, entry_t, end|None, why|None}] 시간순. young = 첫 봉이 상장 첫 봉(30일이 안 돼도 판정).
    """
    ev: list[dict] = []
    out = {"events": ev, "gap": False, "dropped_at": None, "last": None}
    legs = [dict(x) for x in legs]
    run = last_run(bars, upto)
    view = _View(run) if run else None
    young = young and view is not None and view.t0 == bars[0]["t"]              # 상장 뒤 봉이 빠졌으면 앞 저가를 모른다 → 30일이 찰 때까지 신호 없음

    def enter(mode: str, sig_t: int, et: int) -> bool:
        px = opens.get(et)
        if px is None or not isfinite(px) or not 0 < px < 1e15:
            out["dropped_at"] = sig_t                                           # 시가가 오면 이 자리부터 다시
            return False
        legs.append({"mode": mode, "signal_t": sig_t, "entry": px, "entry_t": et, "end": None, "why": None})
        ev.append({"kind": "open", "mode": mode, "signal_t": sig_t, "entry": px, "entry_t": et})
        return True

    while True:
        x = legs[-1] if legs else None
        if x and x["end"] is None:
            r = replay(x["mode"], x["entry"], x["entry_t"], bars, upto)
            if not r["closed"]:
                out["gap"], out["last"] = r["gap"], r["last"]
                return out
            x["end"], x["why"] = r["end"], r["why"]
            ev.append({"kind": "close", "mode": x["mode"], "entry": x["entry"], "entry_t": x["entry_t"], "price": r["price"], "end": r["end"], "why": r["why"]})
        if x and x["mode"] == SHORTS[0] and x["why"] == "손절":
            if enter(LONG1, x["end"] - H1, x["end"]):
                continue
            return out
        if view is None:
            out["gap"] = True
            return out
        start = x["end"] - H1 if x else max(since, view.t0)
        if start > upto:
            return out
        if x and view.t0 > min(start, legs[0]["signal_t"] - (N7 - 1) * H1):     # 순환 시작까지 봉이 없으면 고점을 셀 수 없다
            if upto - x["end"] < 2 * IDLE_END * H1 or view.t0 > upto - IDLE_END * H1:
                out["gap"] = True
                return out
            legs, start = [], max(since, view.t0)                               # 두 달 넘게 지난 옛 순환 — 구멍 때문에 종목이 영영 멈추지 않게 새로 시작
        found = _scan(view, legs, start, since, young)
        if found is None:
            return out
        mode, t, fresh = found
        if fresh:
            legs = []
        if not enter(mode, t, t + H1):
            return out


def _scan(v: _View, legs: list[dict], start: int, since: int, young: bool) -> tuple[str, int, bool] | None:
    """거래가 없는 구간을 훑어 (다음 단계, 신호 봉, 새 순환인가). 고점 뒤 30일이 지나면 순환을 끝내고 처음부터."""
    at = lambda t: (t - v.t0) // H1                                             # noqa: E731
    shorts = [x for x in legs if x["mode"] in SHORTS]
    stage, peak = len(shorts), max((v.h7[at(x["signal_t"])] for x in shorts), default=0.0)
    hi, hi_i, j = 0.0, 0, at(legs[0]["entry_t"]) - 3 if legs else 0
    for i in range(at(start), len(v.run)):
        while stage and j <= i:                                                 # 순환 시작 3봉 앞부터의 첫 최고가 봉
            if v.run[j]["h"] > hi:
                hi, hi_i = v.run[j]["h"], j
            j += 1
        t = v.run[i]["t"]
        if t >= since and (young or i >= N30 - 1) and v.signal(i, stage, peak):
            return SHORTS[stage], t, stage == 0
        if stage and i - hi_i > IDLE_END:
            stage, peak = 0, 0.0
    return None


def short_history(bars: list[dict], since: int, upto: int, young: bool) -> bool:
    """since 부터의 신호를 판정하기에 봉이 모자라거나 구멍이 있나."""
    run = last_run(bars, upto)
    return not run or run[-1]["t"] < upto or (run[0]["t"] > since - (N30 - 1) * H1 and not (young and run[0]["t"] == bars[0]["t"]))


def net_pct(mode: str, entry: float, exit_: float, funding: float) -> float:
    """1배 순수익 %. funding = 진입 뒤 ~ 청산까지 펀딩비율 합(양수면 LONG 이 내고 SHORT 이 받음)."""
    s = LEGS[mode].side
    return s * (exit_ / entry - 1) * 100 - COST - s * 100 * funding
