"""📊 포지션 위험 막대 — 「유리 쪽 목표 vs 불리 쪽 한계 중 먼저 닿을 확률」 (Fix 518 · 순수 함수 · 주문 없음).

사장님 2026-12-07 「전략 인스턴스에 진입한 전략에 대해서 분석된 상승과 하락을 백분율로 정리해서 가로 막대로 확율을 표현줘 …
진입한 포지션이 위험한지 알수 있게 … 추가 포지션과 청산을 할때도 알수 있게 표시」.

근거 (scripts/entry_condition_study):
  · pos_risk_calib_study_2026_12_07 — 차트 점수(상승 근거 6 − 하락 근거 6)는 방향을 못 맞춘다(점수 −4~+4 모두 47~51%, 522종목 52만 표본)
    → 차트 점수는 **표시만** 하고 확률에 섞지 않는다.
  · pos_risk_distance_check_2026_12_07 — 로그 가격 무작위 걸음 첫 도달 공식 P(위 먼저) = ln 아래거리 / (ln 위거리 + ln 아래거리)
    는 3~10% 거리에서 실제와 ±5%p, 20~40% 거리는 장세(앞·뒤 반기) 따라 ±15~20%p → 공식 값 + 장세 범위(아래 표)를 함께 보인다.

불변식 (tests/properties/test_pbt_position_risk.py):
  · 0 ≤ 확률 ≤ 100, 유리 먼저 + 불리 먼저 = 100
  · 유리 목표가 가까워질수록(다른 것 같으면) 유리 먼저 확률은 줄지 않는다
  · 범위 lo ≤ 공식 값 ≤ hi 일 필요는 없지만 lo ≤ hi, 둘 다 0~100
"""
from __future__ import annotations

import math

# 위 거리 × 아래 거리 → (공식 %, 앞 반기 실제 %, 뒤 반기 실제 %)  · P(위가 먼저)
GRID = [0.03, 0.05, 0.10, 0.20, 0.40]
CALIB = {
    (0.03, 0.03): (50.8, 50.9, 46.6), (0.03, 0.05): (63.4, 64.8, 57.3), (0.03, 0.10): (78.1, 81.3, 70.8),
    (0.03, 0.20): (88.3, 92.4, 81.2), (0.03, 0.40): (94.5, 98.0, 91.5),
    (0.05, 0.03): (38.4, 38.5, 33.5), (0.05, 0.05): (51.3, 52.8, 42.9), (0.05, 0.10): (68.3, 72.3, 57.3),
    (0.05, 0.20): (82.1, 88.0, 70.9), (0.05, 0.40): (91.3, 96.6, 85.7),
    (0.10, 0.03): (24.2, 24.7, 17.8), (0.10, 0.05): (35.0, 37.1, 24.7), (0.10, 0.10): (52.5, 57.7, 38.5),
    (0.10, 0.20): (70.1, 80.0, 53.7), (0.10, 0.40): (84.3, 93.7, 73.7),
    (0.20, 0.03): (14.3, 15.3, 9.2), (0.20, 0.05): (22.0, 24.7, 13.6), (0.20, 0.10): (36.6, 44.3, 23.9),
    (0.20, 0.20): (55.0, 70.4, 36.4), (0.20, 0.40): (73.7, 87.7, 57.5),
    (0.40, 0.03): (8.3, 10.2, 4.4), (0.40, 0.05): (13.2, 17.2, 6.7), (0.40, 0.10): (23.8, 32.7, 12.3),
    (0.40, 0.20): (39.9, 56.0, 20.2), (0.40, 0.40): (60.3, 76.1, 38.0),
}


def _near(x: float) -> float:
    """로그 거리로 가장 가까운 격자 (3~40% 로 자름)."""
    x = min(max(x, GRID[0]), GRID[-1])
    return min(GRID, key=lambda g: abs(math.log(g) - math.log(x)))


def p_up_first(px: float, up: float, dn: float) -> tuple[float, float, float] | None:
    """현재가 px 에서 위 가격 up 과 아래 가격 dn 중 위가 먼저 닿을 확률 % → (공식, 범위 낮음, 범위 높음).
    범위 = 가장 가까운 격자 칸에서 앞·뒤 반기 실제가 공식과 벌어진 만큼을 공식 값에 더한 것."""
    if not (px > 0 and up > px and 0 < dn < px) or not all(map(math.isfinite, (px, up, dn))):
        return None
    a, b = math.log(up / px), math.log(px / dn)
    f = b / (a + b) * 100
    cell = CALIB[(_near(up / px - 1), _near(1 - dn / px))]
    d1, d2 = cell[1] - cell[0], cell[2] - cell[0]
    lo, hi = sorted((f + d1, f + d2))
    clamp = lambda v: round(min(100.0, max(0.0, v)), 1)
    return clamp(f), clamp(min(lo, f)), clamp(max(hi, f))


def levels_for(side: str, px: float, avg: float, lev: int, *, tp1_roi: float | None, force_sl_on: bool | None,
               force_sl_roi: float | None, liq: float | None, next_stages: list[tuple[int, float | None]],
               pf_tp: float | None = None, pf_sl: float | None = None) -> list[dict]:
    """인스턴스 가격 칸들 → [{name, price, kind(fav/adv/add), dist(현재가 대비 %)}] 가까운 순.
    급등 정점 가족은 그 가족의 익절·손절 가격을, 아니면 TP1(ROI %) 을 쓴다. 손절이 없으면 강제손절·강제청산이 불리 한계."""
    sgn = 1 if side == "LONG" else -1
    lev = max(1, int(lev or 1))
    out: list[dict] = []

    def add(name, price, kind):
        if price and price > 0 and math.isfinite(price):
            out.append({"name": name, "price": float(price), "kind": kind, "dist": round((price / px - 1) * 100, 2)})
    if pf_tp:
        add("익절", pf_tp, "fav")
    elif avg > 0:
        add(f"TP1 +{tp1_roi if tp1_roi is not None else 15:g}%", avg * (1 + sgn * (tp1_roi if tp1_roi is not None else 15) / lev / 100), "fav")
    if pf_sl:
        add("손절", pf_sl, "adv")
    if force_sl_on and force_sl_roi and avg > 0:
        add(f"강제손절 −{force_sl_roi:g}%", avg * (1 - sgn * force_sl_roi / lev / 100), "adv")
    if liq:
        add("강제청산", liq, "adv")
    for no, price in next_stages:
        if price:
            add(f"{no}단계 추가", price, "add")
    # 이미 지나간 칸(유리 목표가 현재가 반대편 등)은 의미 없음 → 버린다
    # 방향 판정·정렬은 반올림 전 가격 차이로 (표시용 dist 반올림이 0 이 되어 버려지지 않게 · pair 검토)
    out = [x for x in out if (x["kind"] == "fav" and (x["price"] - px) * sgn > 0) or (x["kind"] == "adv" and (x["price"] - px) * sgn < 0)
           or (x["kind"] == "add")]
    return sorted(out, key=lambda x: abs(x["price"] / px - 1))


def risk_for(side: str, px: float, levels: list[dict]) -> dict | None:
    """가장 가까운 유리 목표 vs 가장 가까운 불리 한계 → {fav, adv, p_fav, lo, hi, danger}. 둘 중 하나가 없으면 None."""
    fav = next((x for x in levels if x["kind"] == "fav"), None)
    adv = next((x for x in levels if x["kind"] == "adv"), None)
    if not fav or not adv:
        return None
    if side == "LONG":
        r = p_up_first(px, fav["price"], adv["price"])
        if r is None:
            return None
        p, lo, hi = r
    else:
        r = p_up_first(px, adv["price"], fav["price"])
        if r is None:
            return None
        p, lo, hi = round(100 - r[0], 1), round(100 - r[2], 1), round(100 - r[1], 1)
    danger = "위험" if 100 - p >= 70 else ("주의" if 100 - p >= 50 else "보통")
    return {"fav": fav, "adv": adv, "p_fav": p, "p_adv": round(100 - p, 1), "lo": lo, "hi": hi, "danger": danger}


# ---- 차트 표시(확률에 섞지 않음) ----
H1, H4, D1 = 3_600_000, 14_400_000, 86_400_000
BULL = ("4H EMA20 위", "1H MACD 상승", "4H OBV 평균 위", "일봉 전날 고가 돌파", "1H 볼밴 상단 돌파", "4H 거래대금 3배 양봉")
BEAR = ("4H EMA20 아래", "1H MACD 하락", "4H OBV 평균 아래", "일봉 전날 저가 이탈", "1H 볼밴 하단 이탈", "4H 거래대금 3배 음봉")


def _ema(xs: list[float], n: int) -> list[float]:
    a, out = 2 / (n + 1), []
    for i, x in enumerate(xs):
        out.append(x if i == 0 else a * x + (1 - a) * out[-1])
    return out


def chart_flags(rows: list[dict]) -> dict | None:
    """마감 1H 봉 dict{t,o,h,l,c,qv} 시간순 → 마지막 마감 기준 {bull:[이름], bear:[이름], chg24, chg7d}. 연구 features() 와 같은 정의."""
    if len(rows) < 200:
        return None
    c = [r["c"] for r in rows]
    m = [a - b for a, b in zip(_ema(c, 12), _ema(c, 26))]
    sig = _ema(m, 9)
    hs = [a - b for a, b in zip(m, sig)]
    bull, bear = [False] * 6, [False] * 6
    bull[1] = hs[-1] > 0 and hs[-1] > hs[-2] > hs[-3] > hs[-4]
    bear[1] = hs[-1] < 0 and hs[-1] < hs[-2] < hs[-3] < hs[-4]
    w = c[-20:]
    mu = sum(w) / 20
    sd = (sum((x - mu) ** 2 for x in w) / 20) ** 0.5
    bull[4], bear[4] = c[-1] > mu + 2 * sd, c[-1] < mu - 2 * sd
    g4: dict[int, list[dict]] = {}
    for r in rows:
        g4.setdefault(r["t"] // H4, []).append(r)
    b4 = [(v[0]["o"], max(x["h"] for x in v), min(x["l"] for x in v), v[-1]["c"], sum(x["qv"] for x in v))
          for k, v in sorted(g4.items()) if len(v) == 4]
    if len(b4) > 21:
        c4 = [x[3] for x in b4]
        e20 = _ema(c4, 20)
        obv, acc = [], 0.0
        for o_, _, _, c_, q_ in b4:
            acc += q_ if c_ > o_ else (-q_ if c_ < o_ else 0.0)
            obv.append(acc)
        ob_m = sum(obv[-21:-1]) / 20
        avgq = sum(x[4] for x in b4[-21:-1]) / 20
        last = b4[-1]
        bull[0], bear[0] = c4[-1] > e20[-1], c4[-1] < e20[-1]
        bull[2], bear[2] = obv[-1] > ob_m, obv[-1] < ob_m
        big = avgq > 0 and last[4] >= 3 * avgq
        bull[5], bear[5] = big and last[3] > last[0], big and last[3] < last[0]
    gd: dict[int, list[dict]] = {}
    for r in rows:
        gd.setdefault(r["t"] // D1, []).append(r)
    days = [v for k, v in sorted(gd.items()) if len(v) == 24]
    if len(days) >= 2:
        cl = days[-1][-1]["c"]
        bull[3] = cl > max(x["h"] for x in days[-2])
        bear[3] = cl < min(x["l"] for x in days[-2])
    chg = lambda n: round((c[-1] / c[-1 - n] - 1) * 100, 1) if len(c) > n and c[-1 - n] > 0 else None
    return {"bull": [BULL[i] for i in range(6) if bull[i]], "bear": [BEAR[i] for i in range(6) if bear[i]],
            "chg24": chg(24), "chg7d": chg(168), "t": rows[-1]["t"] + H1, "c": c[-1]}
