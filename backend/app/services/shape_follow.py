"""📐 Fix 609 크게 오른 코인의 차트 모양 2개 LONG — 순수 판정 (2027-01-01 사장님 「QuantHarness의 좋은 점만 더해서 … 활용해줘」 · 「차트 모양 2개 가상매매로 개발하고 시험해줘」).

주문·DB·네트워크·시계 없음. 모양 = services/chart_shapes.py (차트 전문가 도구·과거 시험과 같은 코드).
근거: scripts/entry_condition_study/chart_shapes_study_2027_01_01.py · chart_shapes_attack (D-292).
  cs_sup  4시간봉이 지지선까지 내려왔다가 양봉으로 튐 → 72시간 LONG.  과거 2024~26 평균 +3.5%(2,187건), 이김 48%.
  cs_tri  1시간봉이 상승 삼각형의 저항선을 넘어 마감 → 24시간 LONG.   과거 2024~26 평균 +1.4%(602건), 이김 43%.
  공통: 30일 저가의 3배 이상 · 상장 60일 이상 · 24시간 거래대금 1천만 이상 · 손절·익절 없음(잰 그대로).
🚨 120칸을 본 끝에 남은 2칸이고 가운데 거래는 손실이라, 가상으로 새 자료를 쌓아 판정한다. 배수 3은 사장님, 나머지 숫자는 Claude가 정함.
결과를 보고 바꾸지 않는다 — 바꾸면 새 mode 로 따로 센다.

사전등록 판정 (2027-01-01 고정 · mode 마다 따로): 중간 점검 2027-03-31(판정 아님) · 판정 = 끝난 거래 300건(cs_sup)/150건(cs_tri) 또는 2027-12-31 먼저.
  통과 = 평균 > 0 · 주 묶음 부트스트랩 90% 하한 > 0 · 가장 번 종목 5개를 빼도 > 0 · 같은 기간 같은 조건(3배·거래대금)의 무작위 LONG 평균보다 높음. 통과해도 실주문은 사장님 결정.

불변식 (tests/properties/test_pbt_shape_follow.py):
  C1 뒤 봉이 있든 없든 앞 판정은 같다.   C2 나눠 처리하나 한 번에 처리하나, 두 번 처리하나 거래가 같다.
  C3 같은 mode 의 거래는 겹치지 않는다.   C4 청산 봉이 빠지면 추측해서 닫지 않는다(gap).
"""
from __future__ import annotations

from bisect import bisect_left
from dataclasses import dataclass
from math import isfinite

from app.services import chart_shapes
from app.services.tier_flip import COST, H1, MIN_QV, N24, N30, N7, ok_bar, ok_price

MULT = 3.0
LISTED = 60 * 24 * H1
SHAPE_BARS = chart_shapes.N + 1


@dataclass(frozen=True)
class Rule:
    name: str
    tf: int                                  # 모양을 보는 봉 = 1시간봉 몇 개
    signal: tuple[str, int]
    hold: int                                # 보유 1시간봉 수(진입 봉 포함)


RULES = {
    "cs_sup": Rule("4시간 지지선에서 튐", 4, ("지지선에서 튐", 1), 72),
    "cs_tri": Rule("1시간 상승 삼각형 위로 깸", 1, ("상승 삼각형 위로 깸", 1), 24),
}


def merged(run: list[dict], i: int, tf: int) -> list[list[float]] | None:
    """run[i] 로 끝나는 tf 시간봉 51개의 시·고·저·종. i 는 그 봉의 마지막 1시간봉이어야 한다."""
    a = i + 1 - SHAPE_BARS * tf
    if a < 0:
        return None
    g = [run[k:k + tf] for k in range(a, i + 1, tf)]
    return [[x[0]["o"] for x in g], [max(b["h"] for b in x) for x in g], [min(b["l"] for b in x) for x in g], [x[-1]["c"] for x in g]]


def runs(bars: list[dict], upto: int) -> dict[int, tuple[list[dict], int]]:
    """{봉 시각: (그 봉이 든 빠짐없이 이어진 구간, 자리)}. 뒤에 봉이 비어도 앞 구간의 판정은 그대로다."""
    out: dict = {}
    run: list[dict] = []
    for b in bars:
        if b["t"] > upto:
            break
        if not ok_bar(b):
            run = []
            continue
        if run and b["t"] - run[-1]["t"] != H1:
            run = []
        run.append(b)
        out[b["t"]] = (run, len(run) - 1)
    return out


def signal(run: list[dict], i: int, mode: str, listed_t: int) -> bool:
    """이어진 봉 run 의 i 번째 마감에서 신호인가."""
    g, end = RULES[mode], run[i]["t"] + H1
    if end % (g.tf * H1) or i < N30 - 1 or not end - listed_t >= LISTED:
        return False
    if max(b["h"] for b in run[i - N7 + 1:i + 1]) < MULT * min(b["l"] for b in run[i - N30 + 1:i + 1]):
        return False
    if sum(b["qv"] for b in run[i - N24 + 1:i + 1]) < MIN_QV:
        return False
    v = merged(run, i, g.tf)
    got = chart_shapes.read(*v) if v else None
    return bool(got) and g.signal in got["signals"]


def walk(bars: list[dict], last: dict[str, dict], since: int, upto: int, opens: dict[int, float], listed_t: int) -> dict:
    """since~upto 신호 봉의 새 사건. last = {mode: {entry, entry_t, end|None}} 각 mode 의 마지막 거래.
    시각은 정수 ms 여야 한다 — 틀린 시각은 조용히 넘기지 않고 ValueError."""
    if not all(type(v) is int for v in (since, upto, listed_t, *(b.get("t") for b in bars), *(x["entry_t"] for x in last.values()))):
        raise ValueError("시각은 정수 ms")
    ev: list[dict] = []
    gap, dropped = False, []
    at_bar, by = runs(bars, upto), {b["t"]: b for b in bars if b["t"] <= upto}
    times = list(at_bar)
    for mode, g in RULES.items():
        x = last.get(mode)
        at = since
        while True:
            if x:
                z = x["entry_t"] + (g.hold - 1) * H1                            # 청산 봉. 다음 신호도 이 봉의 마감부터
                if x["end"] is None:
                    if z > upto:
                        break
                    if z not in by or not ok_price(by[z]):
                        gap = True
                        break
                    x = {**x, "end": z + H1}
                    ev.append({"kind": "close", "mode": mode, "entry": x["entry"], "entry_t": x["entry_t"], "price": by[z]["c"], "end": x["end"], "why": "기한"})
                at = max(at, z)
            t = next((t for t in times[bisect_left(times, at):] if signal(*at_bar[t], mode, listed_t)), None)
            if t is None:
                break
            px = opens.get(t + H1)
            if px is None or not isfinite(px) or not 0 < px < 1e15:
                dropped.append(t)                                               # 시가가 오면 이 자리부터 다시
                break
            x = {"entry": px, "entry_t": t + H1, "end": None}
            ev.append({"kind": "open", "mode": mode, "signal_t": t, "entry": px, "entry_t": t + H1})
    ev.sort(key=lambda e: (e["end"] if e["kind"] == "close" else e["entry_t"], e["kind"] == "open", e["mode"]))
    return {"events": ev, "gap": gap, "dropped_at": min(dropped, default=None)}


def net_pct(entry: float, exit_: float, funding: float) -> float | None:
    """1배 LONG 순수익 %. funding = 진입 뒤 ~ 청산까지 펀딩비율 합(양수면 LONG 이 냄). 값이 깨졌으면 None."""
    try:
        r = (exit_ / entry - 1) * 100 - COST - 100 * funding
        return r if 0 < entry < 1e15 and 0 < exit_ < 1e15 and isfinite(r) else None
    except (TypeError, ZeroDivisionError, OverflowError):
        return None
