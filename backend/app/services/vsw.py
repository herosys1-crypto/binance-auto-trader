"""🧪 Fix 560 거래량 폭발 윗꼬리 SHORT (2Z 표시 자리) — 그림자 판정 순수 함수 · 주문 없음.

출처: 사장님 12/15 2ZUSDT 차트 표시 자리 → 연구 `scripts/entry_condition_study/vol_spike_wick_short_study_2026_12_15.py`
(517종목 · 같은 시각 무작위 SHORT 대비 만든 기간·안 본 기간 모두 건당 +12.7 USDT, 판정·측정 「거래량 폭발 윗꼬리 SHORT 2026-12-15」).
사장님 12/15 「2Z 거래량 폭발 윗꼬리 SHORT도 그림자로 만들어줘」.

신호(4시간봉 i, 연구와 같은 식):
  거래량 ≥ 직전 30봉 중앙값 × 15 · 고가 ≥ 볼밴(20, 2σ 모표준편차) 상단 × 1.04 · 윗꼬리 = 고가 / max(시가, 종가) − 1 ≥ 4% · RSI6 ≥ 70
갈래(숫자 = 연구 표에서 Claude가 정함):
  vsw  = 신호 다음 4시간봉 시가 SHORT (후보 — 연구 노트가 고른 칸)
  vswc = 다음 봉 종가 < 신호 봉 종가 확인 뒤 그다음 봉 시가 SHORT (비교)
  둘 다 손절 = 신호 봉 고가 × 1.05 · 익절 = 진입가 × 0.85 · 기한 10일 · 진입가 ≥ 손절이면 건너뜀.
청산 재생(1시간봉, 연구 sim 과 같은 순서): 기한 지난 첫 봉 = 그 봉 시가 · 고가 ≥ 손절 = max(시가, 손절) · 저가 ≤ 익절 = min(시가, 익절).
손익 roi_pct = 증거금 대비 % = (진입 − 청산)/진입 × 2배 × 100 − 왕복 0.2% × 2배 (증거금 1,000 기준 USDT = roi × 10, 연구 단위와 같음).
numpy 없음(운영 이미지에 없다 — Fix 558 교훈).
"""
from __future__ import annotations

import math

H1 = 3_600_000
H4 = 4 * H1
VX, BB, WK, RS = 15.0, 0.04, 0.04, 70.0       # 2Z 표시 자리 공통점(연구 1행)
LEV, FEE_RT = 2.0, 0.2                        # 2배 · 왕복 수수료 0.2%(연구와 같음)
DAYS = 10
MIN_BARS = 41                                 # 연구 range(40, …) → 신호 봉 인덱스 ≥ 40
ARMS = {"vsw": {"entry": "next", "buf": 0.05, "tp": 0.15},
        "vswc": {"entry": "confirm", "buf": 0.05, "tp": 0.15}}
MODES = tuple(ARMS)
LOUD = ("vsw",)


def rsi6(closes: list[float]) -> list[float]:
    """연구 rsi6 와 같음: 첫 값 0 에서 (이전×5 + 새 값)/6. 300봉 창이면 시작값 영향은 (5/6)^260 ≈ 0."""
    n = len(closes)
    ag = al = 0.0
    out = [0.0] * n
    for i in range(n):
        d = closes[i] - closes[i - 1] if i else 0.0
        if i:
            ag = (ag * 5 + (d if d > 0 else 0.0)) / 6
            al = (al * 5 + (-d if d < 0 else 0.0)) / 6
        out[i] = 100 - 100 / (1 + ag / max(al, 1e-12))
    return out


def _median(xs: list[float]) -> float:
    s = sorted(xs)
    m = len(s) // 2
    return s[m] if len(s) % 2 else (s[m - 1] + s[m]) / 2


def is_signal(bars: list[dict], i: int, rsi: list[float]) -> bool:
    """bars = 마감 4시간봉 dict(o,h,l,c,v) · i = 신호 후보 봉."""
    if i < MIN_BARS - 1 or i >= len(bars):
        return False
    b = bars[i]
    w = [bars[k]["c"] for k in range(i - 19, i + 1)]
    m = math.fsum(w) / 20
    up = m + 2 * math.sqrt(math.fsum((x - m) ** 2 for x in w) / 20)
    body = max(b["o"], b["c"])
    return (b["v"] >= VX * _median([bars[k]["v"] for k in range(i - 30, i)]) and b["h"] >= up * (1 + BB)
            and body > 0 and b["h"] / body - 1 >= WK and rsi[i] >= RS)


def last_bar_signals(bars: list[dict]) -> dict:
    """막 마감한 봉 기준 갈래별 신호 → {mode: {"signal_ts", "stop"}} (진입 = 다음 진행 중 봉 시가).
    vsw: 신호 봉 = 맨 끝 마감 봉 · vswc: 신호 봉 = 끝에서 둘째, 맨 끝 봉 종가 < 신호 봉 종가."""
    out: dict = {}
    if len(bars) < MIN_BARS:                  # 갈래별 신호 봉 인덱스 ≥ 40 은 is_signal 이 따로 본다(vswc 는 하나 더 필요)
        return out
    rsi = rsi6([b["c"] for b in bars])
    for mode, a in ARMS.items():
        i = len(bars) - 1 if a["entry"] == "next" else len(bars) - 2
        if a["entry"] == "confirm" and not bars[-1]["c"] < bars[i]["c"]:
            continue
        if is_signal(bars, i, rsi):
            out[mode] = {"signal_ts": int(bars[i]["t"]), "stop": bars[i]["h"] * (1 + a["buf"])}
    return out


def tp_price(mode: str, entry: float) -> float:
    return entry * (1 - ARMS[mode]["tp"])


def roi(entry: float, px: float) -> float:
    return (entry - px) / entry * LEV * 100 - FEE_RT * LEV


def replay(mode: str, entry_ts: int, entry: float, stop: float, hours: list[dict]) -> dict | None:
    """hours = 진입 시각부터 이어진 1시간봉(마감만). 닫히면 {why, px, t, roi} · 아직이면 None.
    첫 봉이 진입 시각이 아니면 None(재생 불가 — 호출 쪽이 건너뜀)."""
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
        return {"why": why, "px": px, "t": t, "roi": roi(entry, px)}
    return None
