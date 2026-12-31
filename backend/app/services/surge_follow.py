"""🧪 Fix 606 극단 급등 따라가기 LONG — 순수 판정 (2026-12-31 사장님 「응, 극단 급등 LONG 가상매매로 개발하고 시험해줘」).

주문·DB·네트워크·시계 없음. 근거: scripts/entry_condition_study/shrink_stage_study_2026_12_31.py · shrink_stage3_attack (D-282).
  7일 저가 대비 +200~400% 오른 코인에서 15분봉 다섯 지표가 모두 범위 안이면 다음 봉 시가 LONG · 손절 12% · 익절 36% · 최장 48시간.
  과거 2024~26 387건 건당 +1.91%(승률 33%). 🚨 578칸 가운데 남은 하나이고 12월은 두 종목이 만든 이익 → 가상으로 새 자료를 쌓아 판정한다.
숫자는 모두 Claude가 정함(2021~23 실제 최고점에서 잰 가운데 60%). 결과를 보고 바꾸지 않는다 — 바꾸면 새 mode 로 따로 센다.

비교용 다섯 칸(srg_*)은 과거 시험에서 떨어진 단계다 — 승격 대상이 아니며 본 칸(surge15)과 견주려고만 남긴다. 강한 급등 100~200%는 고른 규칙이 없어 기록도 없다.

사전등록 판정 (2026-12-31 고정): 중간 점검 2027-03-31(판정 아님) · 판정 = 닫힌 거래 100건 또는 2027-12-31 먼저.
  통과 = 건당 순수익 > 0 · 날 묶음 부트스트랩 90% 하한 > 0 · 가장 번 코인 3개를 빼도 > 0 · 동시 10종목 계좌 재현 낙폭 ≤ 40%.
  진입 봉이 끝난 뒤에야 기록된 행(created_at − opened_at > 15분)을 뺀 값도 함께 본다. 통과해도 실주문은 사장님 결정.

불변식 (tests/properties/test_pbt_surge_follow.py):
  F1 뒤 봉이 있든 없든 앞 판정은 같다.             F2 나눠 처리하나 한 번에 처리하나, 두 번 처리하나 거래가 같다.
  F3 한 종목에 하나 · 새 진입 ≥ 앞 거래 끝.          F4 봉이 빠지면 추측해서 닫지 않는다(gap).
"""
from __future__ import annotations

from dataclasses import dataclass
from math import isfinite, sqrt

M15, H4 = 900_000, 14_400_000
N7, NEED, N24 = 672, 701, 96                 # 7일 · 신호에 필요한 이어진 봉 수 · 24시간
MIN_QV = 10_000_000.0
HOLD, COST = 192, 0.2                        # 최장 봉 수(진입 봉 포함) · 왕복 비용 %
MODE = "surge15"
KEYS = ("pb", "rsi", "cci", "hist", "dif")   # 볼밴 위치 % · RSI6 · CCI9 · MACD 막대/종가 % · MACD 빠른 선/종가 %
_UP2 = ((92.0392, 114.5810), (71.2646, 87.8809), (114.7697, 183.7629), (0.3967, 1.5709), (1.4441, 5.7073))


@dataclass(frozen=True)
class Tier:
    name: str
    side: int                                # +1 LONG · −1 SHORT
    basis: str                               # up = 7일 저가 대비 오른 폭 · down = 7일 고가 대비 내린 폭
    lo: float
    hi: float
    box: tuple
    sl: float
    tp: float


TIERS = {
    MODE: Tier("극단 급등 LONG", 1, "up", 2.0, 4.0, _UP2, 0.12, 0.36),
    "srg_up1": Tier("비교 · 일반 급등 SHORT", -1, "up", 0.5, 1.0, ((84.4997, 111.0031), (65.3701, 84.1762), (100.5231, 178.6299), (0.1765, 0.7470), (0.7768, 2.3054)), 0.05, 0.10),
    "srg_up4": Tier("비교 · 초극단 급등 LONG", 1, "up", 4.0, 1e9, _UP2, 0.12, 0.36),
    "srg_dn1": Tier("비교 · 일반 급락 LONG", 1, "down", 0.3, 0.5, ((-7.5122, 17.2243), (16.4079, 36.1012), (-167.4532, -94.8828), (-0.8341, -0.1676), (-2.8113, -0.9365)), 0.12, 0.24),
    "srg_dn2": Tier("비교 · 극단 급락 LONG", 1, "down", 0.5, 0.7, ((-21.6649, 34.7935), (8.7022, 50.1353), (-195.6542, -61.8668), (-2.3423, 0.0574), (-7.2467, -1.0872)), 0.12, 0.36),
    "srg_dn3": Tier("비교 · 초극단 급락 LONG", 1, "down", 0.7, 1.0, ((-28.1299, 13.1185), (2.6692, 27.6103), (-197.0633, -110.2280), (-13.4459, -0.2232), (-30.1789, -1.8299)), 0.12, 0.36),
}
MAIN = TIERS[MODE]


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


def _runs(bars: list[dict]) -> list[list[dict]]:
    """빠짐없이 이어진 멀쩡한 봉 구간들."""
    out: list[list[dict]] = []
    for b in bars:
        if not ok_bar(b):
            out.append([])
        elif out and out[-1] and b["t"] - out[-1][-1]["t"] == M15:
            out[-1].append(b)
        else:
            out.append([b])
    return [r for r in out if r]


def _ema(x: list[float], a: float) -> list[float]:
    y, out = x[0], []
    for v in x:
        y += a * (v - y)
        out.append(y)
    return out


def indicators(run: list[dict]) -> dict[str, list[float]]:
    """이어진 구간 전체의 RSI6 · 막대 % · 빠른 선 % (앞에서부터 이어 셈)."""
    c = [b["c"] for b in run]
    d = [0.0] + [b - a for a, b in zip(c, c[1:])]
    up, dn = _ema([max(x, 0.0) for x in d], 1 / 6), _ema([max(-x, 0.0) for x in d], 1 / 6)
    dif = [a - b for a, b in zip(_ema(c, 2 / 13), _ema(c, 2 / 27))]
    dea = _ema(dif, 2 / 10)
    return {"rsi": [100 - 100 / (1 + u / max(v, 1e-15)) for u, v in zip(up, dn)],
            "dif": [100 * x / p for x, p in zip(dif, c)], "hist": [100 * (x - y) / p for x, y, p in zip(dif, dea, c)]}


def band_cci(run: list[dict], i: int) -> tuple[float | None, float | None]:
    w = [b["c"] for b in run[i - 19:i + 1]]
    ma = sum(w) / 20
    sd = sqrt(sum((x - ma) ** 2 for x in w) / 20)
    tp = [(b["h"] + b["l"] + b["c"]) / 3 for b in run[i - 8:i + 1]]
    m = sum(tp) / 9
    md = sum(abs(x - m) for x in tp) / 9
    c = run[i]["c"]
    return (100 * (c - ma + 2 * sd) / (4 * sd) if sd > 1e-12 * c else None), ((tp[-1] - m) / (0.015 * md) if md > 1e-12 * c else None)


def _in(tier: Tier, k: str, v: float | None) -> bool:
    lo, hi = tier.box[KEYS.index(k)]
    return v is not None and lo <= v <= hi


def hot_spans(bars4: list[dict]) -> list[tuple[int, int]]:
    """비교용 칸이 보는 기간: 4시간봉 고가가 7일 저가의 2배 이상이거나 종가가 7일 고가의 60% 이하이고, 그때 24시간 거래대금이 1천만 USDT 이상인 봉이 마감된 뒤 7일."""
    out = []
    ok = [b for b in bars4 if ok_bar(b)]
    for i in range(42, len(ok)):
        w = ok[i - 42:i + 1]
        if w[-1]["t"] - w[0]["t"] == 42 * H4 and sum(b["qv"] for b in w[-6:]) >= MIN_QV and (w[-1]["h"] >= 2 * min(b["l"] for b in w) or w[-1]["c"] <= 0.6 * max(b["h"] for b in w)):
            out.append((w[-1]["t"] + H4, w[-1]["t"] + H4 + N7 * M15))
    return out


def has_hole(bars: list[dict], start: int, upto: int, step: int = M15, born: int | None = None) -> bool:
    """start ~ upto 에 빠졌거나 깨진 봉이 있나(born = 상장 시각 · 모르면 첫 봉보다 앞을 상장 전으로 본다). 있으면 그 자료로는 신호 판정이 끝나지 않았다."""
    have = {b["t"] for b in bars if ok_bar(b)}
    if not have:
        return True
    first = min(b["t"] for b in bars) if born is None else -(-born // step) * step
    start = -(-max(start, first) // step) * step
    return any(t not in have for t in range(start, upto + 1, step))


def signal_times(bars: list[dict], since: int, upto: int, tier: Tier = MAIN, spans: list[tuple[int, int]] | None = None) -> list[int]:
    """since ≤ t ≤ upto 인 신호 봉(그 봉이 마감된 뒤 판정). spans 를 주면 그 기간 안의 봉만."""
    out: list[int] = []
    for run in _runs(bars):
        if len(run) < NEED or run[-1]["t"] < since:
            continue
        ind = indicators(run)
        for i in range(NEED - 1, len(run)):
            t = run[i]["t"]
            if not since <= t <= upto or not all(_in(tier, k, ind[k][i]) for k in ("rsi", "hist", "dif")):
                continue
            if spans is not None and not any(a <= t < b for a, b in spans):
                continue
            week = run[i - N7 + 1:i + 1]
            move = run[i]["c"] / min(b["l"] for b in week) - 1 if tier.basis == "up" else 1 - run[i]["c"] / max(b["h"] for b in week)
            if not tier.lo <= move < tier.hi or sum(b["qv"] for b in run[i - N24 + 1:i + 1]) < MIN_QV:
                continue
            pb, cci = band_cci(run, i)
            if _in(tier, "pb", pb) and _in(tier, "cci", cci):
                out.append(t)
    return out


def levels(entry: float, tier: Tier = MAIN) -> tuple[float, float]:
    """(손절선, 익절선)."""
    return entry * (1 - tier.side * tier.sl), entry * (1 + tier.side * tier.tp)


def replay(entry: float, entry_t: int, bars: list[dict], upto: int, tier: Tier = MAIN) -> dict:
    """진입 봉부터 upto 봉까지 다시 돌린다. 봉이 빠지면 닫았다고 추측하지 않는다."""
    res = {"closed": False, "price": None, "end": None, "why": None, "gap": False, "last": None}
    by = {b["t"]: b for b in bars if entry_t <= b["t"] <= upto}
    (stop, take), up = levels(entry, tier), tier.side > 0
    for k in range(HOLD):
        t = entry_t + k * M15
        if t > upto:
            return res
        b = by.get(t)
        if b is None or not ok_price(b):
            return {**res, "gap": True}
        if b["l"] <= stop if up else b["h"] >= stop:
            hit = (min(stop, b["o"]) if up else max(stop, b["o"]), "손절")
        elif b["h"] >= take if up else b["l"] <= take:
            hit = (take, "익절")
        else:
            hit = (b["c"], "기한") if k == HOLD - 1 else None
        if hit:
            return {**res, "closed": True, "price": hit[0], "why": hit[1], "end": t + M15}
        res["last"] = (t, b["c"])
    return res


def walk(bars: list[dict], pos: tuple[float, int] | None, busy_until: int, since: int, upto: int, opens: dict[int, float],
         pos_bars: list[dict] | None = None, tier: Tier = MAIN, spans: list[tuple[int, int]] | None = None) -> dict:
    """열린 거래 판정 → 그 뒤 신호를 시간순으로. 멈췄던 구간을 한 번에 처리해도, 같은 구간을 다시 처리해도 결과가 같다."""
    ev: list[dict] = []
    dropped, at = 0, None                    # 시가를 몰라 멈춘 신호가 있나 · 그 신호 봉
    if pos is not None:
        r = replay(pos[0], pos[1], bars if pos_bars is None else pos_bars, upto, tier)
        if not r["closed"]:
            return {"events": ev, "gap": r["gap"], "dropped": 0, "dropped_at": None, "last": r["last"]}
        ev.append({"kind": "close", "entry": pos[0], "entry_t": pos[1], "price": r["price"], "end": r["end"], "why": r["why"]})
        busy_until = max(busy_until, r["end"])
    for t in signal_times(bars, since, upto, tier, spans):
        et = t + M15
        if et < busy_until:
            continue
        px = opens.get(et)
        if px is None or not isfinite(px) or not 0 < px < 1e15:
            dropped, at = 1, t
            break                            # 뒤 신호를 앞질러 처리하지 않는다 — 시가가 오면 이 자리부터 다시
        ev.append({"kind": "open", "signal_t": t, "entry": px, "entry_t": et})
        r = replay(px, et, bars, upto, tier)
        if not r["closed"]:
            return {"events": ev, "gap": r["gap"], "dropped": dropped, "dropped_at": at, "last": r["last"]}
        ev.append({"kind": "close", "entry": px, "entry_t": et, "price": r["price"], "end": r["end"], "why": r["why"]})
        busy_until = r["end"]
    return {"events": ev, "gap": False, "dropped": dropped, "dropped_at": at, "last": None}


def net_pct(entry: float, exit_: float, funding: float, side: int = 1) -> float:
    """1배 순수익 %. funding = 진입 뒤 ~ 청산까지 펀딩비율 합(양수면 LONG 이 내고 SHORT 이 받음)."""
    return side * (exit_ / entry - 1) * 100 - COST - side * 100 * funding
