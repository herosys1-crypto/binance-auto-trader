"""🧪 Fix 552 비트코인 OBV·MACD 약세 SHORT — 판정 순수 함수 (그림자 전용 · 주문 없음).

사장님 12/15 「비트코인 OBV·MACD 약세 숏도 그림자로 만들어줘」 (D-204 후보 · 판정·측정/OBV 기준·MACD 보조 전략 2026-12-15).
연구: scripts/entry_condition_study/obv_macd_final_2026_12_15.py (+ btc_weak_live_parity_2026_12_15.py = 이 운영 방식 그대로 다시 잰 것).

① 시장 스위치 = 비트코인 일봉: OBV < OBV 20일 평균 이고 MACD 히스토그램(12·26·9) < 0 → 약세(-1). 오늘의 국면 = 어제 마감 일봉.
② 코인 4시간봉 「급등 뒤 약한 바닥」(모두 4시간봉 개수):
   20일(120봉) 고점 ÷ 30일(180봉) 저점 ≥ 2 · 10일(60봉) 저점 < 20일 고점 × 0.7 · 20일 고점이 1일(6봉) 이상 전 · 종가 ≤ 10일 저점 × 1.10
   bwk1 = 위 + 코인 4h OBV < 20봉 평균 + 4h MACD 히스토 < 0 + 10일 저점이 3~7일(18~42봉) 전   ← 후보 규칙(연구 807건 · 승 70.8% · 건당 +9.68%)
   bwk0 = 위 + 10일 저점이 3~7일 전 (코인 OBV·MACD 없이 — 비교용 · 1,268건 · +7.88%)
   조건이 「막 켜진」 4시간봉(앞 봉은 꺼짐)에서만, 그 봉 마감 다음 1시간봉 시가로 SHORT.
③ 청산 = 1시간봉 재생: 손절 +30% · 익절 −30% · 30일. 같은 봉에 둘 다 닿으면 손절 먼저 · 손절가 위로 갭이면 그 시가. 왕복 0.2% 뺌 · 1배 · 펀딩비 뺌.
숫자는 모두 연구에서 정한 값(Claude가 정함). 진입 조건·손절·익절 폭은 btcweak_params 로 바꿀 수 있고(손절·익절가는 행에 저장 → 열린 행은 진입 때 값으로 끝까지),
보유 30일·왕복 0.2% 는 열린 행의 약속이 바뀌지 않게 상수로 고정한다(행에 저장할 칸이 없음).
"""
from __future__ import annotations

import json
from dataclasses import dataclass, fields

H = 3_600_000
H4 = 4 * H
DAY = 24 * H
DAYS = 30                 # 최장 보유(일) — 고정
COST = 0.002              # 왕복 비용 — 고정
MODES = {"bwk1": "코인 OBV·MACD 포함(후보)", "bwk0": "코인 OBV·MACD 없이(비교)"}
WEAK, MIXED, STRONG = -1, 0, 1


@dataclass(frozen=True)
class Params:
    sl: float = 0.30          # 손절 폭(진입가 위)
    tp: float = 0.30          # 익절 폭(진입가 아래)
    pump: float = 2.0         # 20일 고점 ÷ 30일 저점
    drop: float = 0.30        # 10일 저점이 20일 고점보다 이만큼 아래
    near: float = 0.10        # 종가가 10일 저점 위 이 폭 안
    hi_min: int = 6           # 20일 고점 뒤 최소 봉 수
    lo_min: int = 18          # 10일 저점 뒤 봉 수 하한
    lo_max: int = 42          # 상한

    @classmethod
    def from_raw(cls, raw: str | None) -> "Params":
        """설정 JSON → Params. 깨진 값·범위 밖 값은 그 칸만 기본값."""
        try:
            d = json.loads(raw) if raw else {}
        except (TypeError, ValueError):
            d = {}
        d = d if isinstance(d, dict) else {}
        base, out = cls(), {}
        rng = {"sl": (0.02, 0.9), "tp": (0.02, 0.9), "pump": (1.1, 20.0), "drop": (0.05, 0.95), "near": (0.0, 1.0),
               "hi_min": (0, 119), "lo_min": (0, 59), "lo_max": (0, 59)}
        for f in fields(cls):
            v, dv = d.get(f.name), getattr(base, f.name)
            try:
                v = type(dv)(v) if v is not None and not isinstance(v, bool) else dv
            except (TypeError, ValueError):
                v = dv
            lo, hi = rng[f.name]
            out[f.name] = v if lo <= v <= hi and v == v else dv
        if out["lo_min"] > out["lo_max"]:
            out["lo_min"], out["lo_max"] = base.lo_min, base.lo_max
        return cls(**out)


# ── 지표: 연구(numpy)와 같은 계산 순서 ──
def ema(xs: list[float], n: int) -> list[float]:
    k, out = 2 / (n + 1), []
    e = xs[0] if xs else 0.0
    for y in xs:
        e = e + k * (y - e)
        out.append(e)
    return out


def sma(xs: list[float], n: int) -> list[float | None]:
    """누적합 차로 구한 이동평균(연구 sma 와 같은 방식). 앞쪽 n-1 개는 None."""
    c = [0.0]
    for y in xs:
        c.append(c[-1] + y)
    return [None if i < n - 1 else (c[i + 1] - c[i + 1 - n]) / n for i in range(len(xs))]


def obv(closes: list[float], vols: list[float]) -> list[float]:
    out, s = [], 0.0
    for i, (c, v) in enumerate(zip(closes, vols)):
        d = 0.0 if i == 0 else c - closes[i - 1]
        s += (1.0 if d > 0 else -1.0 if d < 0 else 0.0) * v
        out.append(s)
    return out


def macd_hist(closes: list[float]) -> list[float]:
    m = [a - b for a, b in zip(ema(closes, 12), ema(closes, 26))]
    return [a - b for a, b in zip(m, ema(m, 9))]


def btc_regime(daily: list[dict]) -> int:
    """마감된 BTC 일봉(오름차순) → 마지막 봉 국면. 봉이 모자라면 엇갈림(0) = 신호 없음."""
    if len(daily) < 60:
        return MIXED
    c, v = [b["c"] for b in daily], [b["v"] for b in daily]
    ob, h = obv(c, v), macd_hist(c)
    a = sma(ob, 20)[-1]
    if ob[-1] > a and h[-1] > 0:
        return STRONG
    if ob[-1] < a and h[-1] < 0:
        return WEAK
    return MIXED


def _cond(bars: list[dict], i: int, p: Params, ob: list[float], oma: list, hist: list[float]) -> dict[str, bool]:
    """i 번째 4시간봉에서 두 갈래 조건. 창이 모자라면 False (연구의 NaN → False 와 같음)."""
    off = {m: False for m in MODES}
    if i < 179:
        return off
    hw = [b["h"] for b in bars[i - 119:i + 1]]
    lw = [b["l"] for b in bars[i - 59:i + 1]]
    hi120 = max(hw)
    lo180 = min(b["l"] for b in bars[i - 179:i + 1])
    lo60 = min(lw)
    since_hi = 119 - hw.index(hi120)                # 첫 최댓값(np.argmax 와 같음)
    since_lo = 59 - lw.index(lo60)
    c = bars[i]["c"]
    if not (lo180 > 0 and hi120 / lo180 >= p.pump and lo60 < hi120 * (1 - p.drop) and since_hi >= p.hi_min and c <= lo60 * (1 + p.near)):
        return off
    low_ok = p.lo_min <= since_lo <= p.lo_max
    weak = oma[i] is not None and ob[i] < oma[i] and hist[i] < 0
    return {"bwk1": low_ok and weak, "bwk0": low_ok}


def coin_fire(bars: list[dict], p: Params) -> dict[str, bool]:
    """마감된 4시간봉(오름차순 · 끊김 없음) → 마지막 봉에서 조건이 막 켜진 갈래."""
    if len(bars) < 181:
        return {m: False for m in MODES}
    c, v = [b["c"] for b in bars], [b["v"] for b in bars]
    ob = obv(c, v)
    oma, hist = sma(ob, 20), macd_hist(c)
    now, prev = _cond(bars, len(bars) - 1, p, ob, oma, hist), _cond(bars, len(bars) - 2, p, ob, oma, hist)
    return {m: now[m] and not prev[m] for m in MODES}


def replay(entry_px: float, stop: float, take: float, hours: list[dict], now_ms: int, stale_h: int = 72) -> dict | None:
    """진입 시각부터의 마감된 1시간봉 → 닫혔으면 {why, px, t(청산 봉 끝), roi}, 아직이면 None. stop·take = 행에 저장된 가격.
    hours 는 진입 뒤 실제로 받은 봉 전부(마지막 봉이 진짜 최신이어야 한다). stale_h 시간 넘게 새 봉이 없으면(상장폐지 등) 마지막 종가로 닫는다(연구: 자료 끝 = 마지막 종가)."""
    if entry_px <= 0:
        return None
    win = hours[:DAYS * 24]
    for b in win:
        if b["h"] >= stop:
            return _out("손절", max(b["o"], stop), b["t"] + H, entry_px)
        if b["l"] <= take:
            return _out("익절", take, b["t"] + H, entry_px)
    if len(win) >= DAYS * 24:
        return _out("기한", win[-1]["c"], win[-1]["t"] + H, entry_px)
    if win and now_ms - (win[-1]["t"] + H) > stale_h * H:
        return _out("자료끊김", win[-1]["c"], win[-1]["t"] + H, entry_px)
    return None


def _out(why: str, px: float, t: int, e: float) -> dict:
    return {"why": why, "px": px, "t": t, "roi": 100 * (-(px / e - 1) - COST)}
