"""🔻 Fix 586 4시간봉 약세 다이버전스 감시 — 판정만(순수 함수 · 주문·DB·네트워크 없음).

사장님 2026-12-21 (RESOLVUSDT 4시간 차트 첨부) verbatim:
  「4시간 차트 상승후 내려 가다가 거래량줄고 RSI 고점에서 내려가고 MACD 막대 0위에서 긴막대색이 변경될때 OBV가 조금이든 하락할때
   CCI 고점에서 내려올고 있는데 주가가 전고점을 넘는 심볼코인을 모니터링해서 표시해주고 15분차트의 볼랜드밴드 상단에서 15% 이상
   올라가면 숏포지션을 1000을 진입하고 진입후 +30%에 2단계 포지션 2000을 진입하는 로직을 만들어줘」 · 레버리지 2배 · 증거금 기준.

4시간봉 신호(막 마감한 봉 t, 전고점 p = t−LOOKBACK … t−2 중 고가 최대 봉):
  ① 상승 후 내려가다가 — p 와 t 사이에 종가가 전고점 × (1 − PULLBACK) 아래인 봉이 있다
  ② 주가가 전고점을 넘는 — 고가[t] > 고가[p]
  ③ 거래량 줄고 — 거래량[t] < 거래량[p]
  ④ RSI 고점에서 내려가고 — RSI[t] < RSI[p] 이고 RSI[t] < RSI[t−1]
  ⑤ MACD 막대 0 위에서 긴 막대 색 변경 — 막대[t] > 0 이고 막대[t] < 막대[t−1] (줄어듦 = 바이낸스 화면에서 색이 옅어짐)
  ⑥ OBV 조금이든 하락 — OBV[t] < OBV[t−1]
  ⑦ CCI 고점에서 내려오고 — CCI[t] < CCI[p] 이고 CCI[t] < CCI[t−1]
지표 기간은 첨부 차트 그대로: RSI 6 · MACD 12/26/9 · CCI 9 · 볼린저 20/2.
LOOKBACK·PULLBACK 은 Claude가 정함(사장님 「상승 후 내려가다가」를 숫자로) — 설정 bdiv_lookback · bdiv_pullback_pct.

15분봉 진입 자리(Fix 586 는 표시만 · 주문 없음): 직전까지 마감한 15분봉 20개의 볼린저 상단 × (1 + 15%) — 사장님 「상단에서 15% 이상」.
"""
from __future__ import annotations

import math
from dataclasses import dataclass

H4 = 4 * 3_600_000
M15 = 900_000
RSI_N, CCI_N, BB_N, BB_K = 6, 9, 20, 2.0
WARMUP = 120                   # 지표 예열 봉 수 (MACD 26·9 와 RSI 를 충분히 식힘 · Claude가 정함)


@dataclass(frozen=True)
class Params:
    lookback: int = 20          # 전고점을 찾는 봉 수 (t−lookback … t−2) — Claude가 정함
    pullback: float = 0.03      # 「내려가다가」= 전고점보다 3% 아래 종가가 한 번은 있음 — Claude가 정함
    over: float = 0.15          # 15분 볼린저 상단 위 15% — 사장님


def _ema(v: list[float], n: int) -> list[float]:
    k, out, e = 2 / (n + 1), [], v[0]
    for x in v:
        e = x * k + e * (1 - k)
        out.append(e)
    return out


def rsi(c: list[float], n: int = RSI_N) -> list[float]:
    """Wilder RSI. 앞 n 개는 50."""
    out, g, l = [50.0] * len(c), 0.0, 0.0
    for i in range(1, len(c)):
        d = c[i] - c[i - 1]
        up, dn = max(d, 0.0), max(-d, 0.0)
        if i <= n:
            g, l = g + up / n, l + dn / n
        else:
            g, l = (g * (n - 1) + up) / n, (l * (n - 1) + dn) / n
        if i >= n:
            out[i] = 100.0 if l == 0 else 100 - 100 / (1 + g / l)
    return out


def macd_hist(c: list[float]) -> list[float]:
    m = [a - b for a, b in zip(_ema(c, 12), _ema(c, 26))]
    return [a - b for a, b in zip(m, _ema(m, 9))]


def obv(b: list[dict]) -> list[float]:
    out = [0.0]
    for i in range(1, len(b)):
        d = b[i]["c"] - b[i - 1]["c"]
        out.append(out[-1] + (b[i]["v"] if d > 0 else -b[i]["v"] if d < 0 else 0.0))
    return out


def cci(b: list[dict], n: int = CCI_N) -> list[float]:
    tp = [(x["h"] + x["l"] + x["c"]) / 3 for x in b]
    out = [0.0] * len(b)
    for i in range(n - 1, len(b)):
        w = tp[i - n + 1:i + 1]
        m = sum(w) / n
        md = sum(abs(x - m) for x in w) / n
        den = 0.015 * md
        out[i] = (tp[i] - m) / den if den else 0.0          # 아주 작은 md 의 곱이 0 으로 떨어져도 나누지 않음
    return out


def need_bars(p: Params = Params()) -> int:
    return WARMUP + p.lookback + 1


def signal(done: list[dict], p: Params = Params()) -> dict | None:
    """마감 4시간봉(오름차순, 끊김 없음)의 마지막 봉이 신호면 근거를 담은 dict, 아니면 None."""
    if len(done) < need_bars(p) or p.lookback < 3:
        return None
    b = done[-need_bars(p):]
    try:                                                                  # 창 안 값이 하나라도 NaN·inf·0 이하(거래량은 음수)면 판정 안 함
        if not all(all(math.isfinite(x[k]) and x[k] > 0 for k in ("o", "h", "l", "c")) and math.isfinite(x["v"]) and x["v"] >= 0 for x in b):
            return None
    except (KeyError, TypeError):
        return None
    c = [x["c"] for x in b]
    r, h, ob, cc = rsi(c), macd_hist(c), obv(b), cci(b)
    t = len(b) - 1
    p_i = max(range(t - p.lookback, t - 1), key=lambda i: (b[i]["h"], i))   # 같은 고가면 나중 봉
    peak = b[p_i]["h"]
    if not all(math.isfinite(x) for x in (r[t], r[t - 1], h[t], h[t - 1], cc[t], cc[t - 1], ob[t], ob[t - 1], r[p_i], cc[p_i], peak)):
        return None
    checks = {
        "pullback": min(b[i]["c"] for i in range(p_i + 1, t)) < peak * (1 - p.pullback),
        "new_high": b[t]["h"] > peak,
        "vol_down": b[t]["v"] < b[p_i]["v"],
        "rsi_down": r[t] < r[p_i] and r[t] < r[t - 1],
        "macd_fade": h[t] > 0 and h[t] < h[t - 1],
        "obv_down": ob[t] < ob[t - 1],
        "cci_down": cc[t] < cc[p_i] and cc[t] < cc[t - 1],
    }
    if not all(checks.values()):
        return None
    return {"sig_t": b[t]["t"], "peak_t": b[p_i]["t"], "peak": peak, "high": b[t]["h"], "close": c[t],
            "rsi": round(r[t], 2), "rsi_peak": round(r[p_i], 2), "cci": round(cc[t], 1), "cci_peak": round(cc[p_i], 1),
            "vol_ratio": round(b[t]["v"] / b[p_i]["v"], 3) if b[p_i]["v"] else None}


def trigger15(done15: list[dict], p: Params = Params()) -> dict | None:
    """마감 15분봉 → {upper, trigger}. 볼린저 20/2 상단(모집단 표준편차 = 바이낸스 화면) × (1 + over)."""
    if len(done15) < BB_N:
        return None
    try:
        w = [float(x["c"]) for x in done15[-BB_N:]]
        if not all(math.isfinite(x) and x > 0 for x in w):
            return None                                                   # 0·음수·NaN·inf 종가가 섞이면 계산하지 않음
        k = max(w)                                                        # 크기로 나눠 계산(아주 큰 값의 제곱이 넘치지 않게)
        u = [x / k for x in w]
        m = sum(u) / BB_N
        up = (m + BB_K * math.sqrt(sum((x - m) ** 2 for x in u) / BB_N)) * k
    except (ArithmeticError, TypeError, ValueError, KeyError):
        return None
    trig = up * (1 + p.over)
    if not (math.isfinite(up) and up > 0 and math.isfinite(trig) and trig > 0):
        return None
    return {"upper": up, "trigger": trig}
