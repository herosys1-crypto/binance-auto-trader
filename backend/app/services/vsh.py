"""🧪 Fix 561 1시간봉 거래량 폭발 윗꼬리 SHORT (×30) — 그림자 판정 순수 함수 · 주문 없음.

출처: 사장님 12/16 「1H 거래량 폭발 규칙도 시험해줘」 → 연구 `scripts/entry_condition_study/vol_spike_wick_1h_study_2026_12_16.py`
(517종목 1H · 판정·측정 「1H 거래량 폭발 윗꼬리 SHORT 2026-12-16」 · D-212). 사장님 12/16 「1H ×30도 그림자로 만들어줘」.
연구 숫자(다음 봉 시가 · 손절 고가+5% · 10일, 건당 USDT · 증거금 1,000):
  익절 −10% 만든 기간 1,221건 +14.4(같은 시각 아무 코인 −1.4) · 안 본 기간 2,676건 +16.6(+3.3)
  익절 −15% 만든 기간 1,190건 +18.2(−7.9) · 안 본 기간 2,622건 +19.6(+4.6)
  ⚠️ 40개 조합 중 고른 것 · 신호의 65%가 같은 4시간봉의 Fix 560 신호와 겹친다(겹침도 그대로 기록 — 실시간엔 4시간봉이 아직 안 끝나 뺄 수 없다).

신호(1시간봉 i) = Fix 560 식(app/services/vsw.py)에서 거래량 배수만 15 → 30:
  거래량 ≥ 직전 30봉 중앙값 × 30 · 고가 ≥ 볼밴(20, 2σ 모표준편차) 상단 × 1.04 · 윗꼬리 = 고가 / max(시가, 종가) − 1 ≥ 4% · RSI6 ≥ 70
갈래(숫자 = 연구 표, Claude가 정함):
  vsh   = 다음 1시간봉 시가 SHORT · 익절 −10% (후보 — 낙폭이 작다)
  vsh15 = 같은 진입 · 익절 −15% (비교)
  둘 다 손절 = 신호 봉 고가 × 1.05 · 기한 10일 · 진입가 ≥ 손절이면 건너뜀.
청산 재생·손익 단위는 Fix 560 과 같다(1시간봉 · 기한 → 손절 → 익절 순서 · 2배 · 왕복 0.2%). numpy 없음.
"""
from __future__ import annotations

import math

from app.services import vsw as V

H1 = V.H1
VX, BB, WK, RS = 30.0, V.BB, V.WK, V.RS
DAYS = V.DAYS
MIN_BARS = V.MIN_BARS
ARMS = {"vsh": {"buf": 0.05, "tp": 0.10}, "vsh15": {"buf": 0.05, "tp": 0.15}}
MODES = tuple(ARMS)
LOUD = ("vsh",)


def is_signal(bars: list[dict], i: int, rsi: list[float]) -> bool:
    """bars = 마감 1시간봉 dict(o,h,l,c,v) · i = 신호 후보 봉 (vsw.is_signal 과 같은 식, 거래량 ×30)."""
    if i < MIN_BARS - 1 or i >= len(bars):
        return False
    b = bars[i]
    w = [bars[k]["c"] for k in range(i - 19, i + 1)]
    m = math.fsum(w) / 20
    up = m + 2 * math.sqrt(math.fsum((x - m) ** 2 for x in w) / 20)
    body = max(b["o"], b["c"])
    return (b["v"] >= VX * V._median([bars[k]["v"] for k in range(i - 30, i)]) and b["h"] >= up * (1 + BB)
            and body > 0 and b["h"] / body - 1 >= WK and rsi[i] >= RS)


def last_bar_signals(bars: list[dict]) -> dict:
    """막 마감한 1시간봉이 신호면 갈래마다 {"signal_ts", "stop"} (진입 = 진행 중 봉 시가)."""
    if len(bars) < MIN_BARS:
        return {}
    i = len(bars) - 1
    if not is_signal(bars, i, V.rsi6([b["c"] for b in bars])):
        return {}
    return {mode: {"signal_ts": int(bars[i]["t"]), "stop": bars[i]["h"] * (1 + a["buf"])} for mode, a in ARMS.items()}


def tp_price(mode: str, entry: float) -> float:
    return entry * (1 - ARMS[mode]["tp"])


def replay(mode: str, entry_ts: int, entry: float, stop: float, hours: list[dict]) -> dict | None:
    """vsw.replay 와 같은 순서(기한 → 손절 → 익절) · 익절만 이 갈래 값."""
    if not hours or int(hours[0]["t"]) != entry_ts or not entry > 0:
        return None
    tp, end = tp_price(mode, entry), entry_ts + DAYS * 86_400_000
    for b in hours:
        t, o = int(b["t"]), b["o"]
        if t >= end:
            why, px = "기한", o
        elif b["h"] >= stop:
            why, px = "손절", max(o, stop)
        elif b["l"] <= tp:
            why, px = "익절", min(o, tp)
        else:
            continue
        return {"why": why, "px": px, "t": t, "roi": V.roi(entry, px)}
    return None
