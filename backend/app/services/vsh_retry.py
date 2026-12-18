"""🧪 Fix 568 VSH 재도전 SHORT (vshr) — 그림자 판정 순수 함수 · 주문 없음.

출처: 사장님 12/18 「처음 본것이 틀리면 두번 세번째를 공략 … 손절하고 다음 기회를 기다리고 다시 진입」 → 연구
`scripts/entry_condition_study/retry_short_1_vsh_2026_12_18.py` (684종목 1시간봉 · 5fc5ba4) → 사장님 「VSH 재도전 그림자 만들어줘」.
연구 숫자(FIX25 · 재도전 최대 3번, 구간당 R · 수수료 반영):
  2025~26 1,599구간 +0.256R(90% 하한 +0.181 · 무작위 대비 +0.46 · 구간 승률 67%) · 재도전 없음 +0.155R
  2023~24   548구간 +0.025R(하한 −0.099) — 0 근처 · 상승장 −0.10R · 최대 낙폭 −68R(재도전 없음 −30R)
규칙(숫자는 모두 Claude가 정함 — 연구 그대로):
  첫 진입 = vsh 신호(1시간봉 거래량 ×30 윗꼬리) 다음 1시간봉 시가 SHORT · 손절 = 신호 봉 고가 × 1.05
  재도전 = 손절(손익 ≤ 0)로 끝나면, 신호 봉부터 240시간 안에서 「마감 종가 < 직전 3봉 저가」 인 첫 1시간봉 다음 시가에 다시 SHORT
           손절 = 그 봉까지 6봉 고가 × 1.005 · 손절폭 1.5~15% · 한 구간 최대 3번 · 매번 같은 크기(마틴게일 아님) · 이기면 구간 끝
  관리 = 손절폭 R 의 2.5배 고정 익절(연구 FIX25 — 1H 신호는 짧게 튀어 길게 태우는 BT5 보다 나았다) · 기한 10일
  첫 진입 손절폭 = max(실제, 1.5%) · 30% 넘으면 건너뜀(연구와 같음) · 손절은 진입 × (1 + 손절폭) 로 다시 잡는다
  구간이 열려 있거나 재도전 대기 중이면 그 종목의 새 신호는 새 구간을 열지 않는다
청산 순서는 vsh 와 같다(기한 → 손절 → 익절 · 같은 봉 = 손절 먼저). 손익 단위 = vsw.roi(2배 · 왕복 0.2%). numpy 없음.
"""
from __future__ import annotations

import math

from app.services import vsw as V

H1 = V.H1
MODE = "vshr"
TRIES = 3
WIN_BARS = 240           # 신호 봉부터 재도전 찾는 1시간봉 수 (10일)
TP_R = 2.5
MIN_D, MAX_D, MAX_D_FIRST = 0.015, 0.15, 0.30
RETRY_BUF = 0.005
LOOK_LO, LOOK_HI = 3, 6
DAYS = V.DAYS            # 기한 10일


def first_levels(px: float, stop_raw: float) -> tuple[float, float] | None:
    """첫 진입(가격 px, 신호 봉 고가 × 1.05) → (손절, 익절) · 진입가 ≥ 손절이거나 손절폭 > 30% 면 None."""
    if not (math.isfinite(px) and math.isfinite(stop_raw) and 0 < px < stop_raw):
        return None
    d = max((stop_raw - px) / px, MIN_D)
    if d > MAX_D_FIRST:
        return None
    sl, tp = px * (1 + d), px * (1 - TP_R * d)
    return (sl, tp) if math.isfinite(sl) and tp < px < sl else None     # 아주 큰 값에서 inf 막기 (Gemini 심판)


def retry_trigger(done: list[dict]) -> float | None:
    """막 마감한 1시간봉 종가 < 직전 3봉 저가 → 손절 기준(6봉 고가 × 1.005), 아니면 None."""
    if len(done) < LOOK_HI + 1:
        return None
    w = done[-LOOK_HI - 1:]
    if not all(math.isfinite(b["h"]) and math.isfinite(b["l"]) and math.isfinite(b["c"]) for b in w):
        return None                                    # NaN 이 min·max 를 속이지 않게 (Gemini 심판)
    c = done[-1]["c"]
    if not c < min(b["l"] for b in done[-1 - LOOK_LO:-1]):
        return None
    return max(b["h"] for b in done[-LOOK_HI:]) * (1 + RETRY_BUF)


def retry_levels(px: float, stop_raw: float) -> tuple[float, float] | None:
    """재도전 진입(가격 px) → (손절, 익절) · 손절폭은 1.5~15% 로 자른다."""
    if not (math.isfinite(px) and math.isfinite(stop_raw) and px > 0):
        return None
    d = min(max((stop_raw - px) / px, MIN_D), MAX_D)
    sl, tp = px * (1 + d), px * (1 - TP_R * d)
    return (sl, tp) if math.isfinite(sl) and tp < px < sl else None    # 퇴화(손절 = 진입)·inf 막기 (감사·Gemini 지적)


def plan(rows: list[dict], now: int) -> dict:
    """한 종목의 vshr 행들(signal_ts·entry_ts·status·roi·exit_t ms) → 상태.
    {"kind": "open"} 열린 행 있음 · {"kind": "retry", "signal_ts", "after_t", "deadline", "n"} 재도전 대기 · {"kind": "free"}.
    after_t = 마지막 손절 봉 시작 — 재도전 봉은 그보다 뒤 · deadline = 신호 봉 + 240시간 — 재도전 봉 시작은 그보다 앞."""
    if any(r["status"] == "OPEN" for r in rows):
        return {"kind": "open"}
    if not rows:
        return {"kind": "free"}
    sig = max(int(r["signal_ts"]) for r in rows)
    ep = sorted((r for r in rows if int(r["signal_ts"]) == sig), key=lambda r: int(r["entry_ts"]))
    last = ep[-1]
    roi = last.get("roi")
    if roi is None or last.get("exit_t") is None or not float(roi) <= 0 or len(ep) >= TRIES:   # NaN = 재도전 안 함
        return {"kind": "free"}
    deadline = sig + WIN_BARS * H1
    if now >= deadline + H1:                       # 마지막 후보 봉(deadline − 1시간)도 이미 마감
        return {"kind": "free"}
    return {"kind": "retry", "signal_ts": sig, "after_t": int(last["exit_t"]), "deadline": deadline, "n": len(ep)}


def retry_due(done: list[dict], st: dict) -> bool:
    """재도전 대기 상태에서 막 마감한 봉이 재도전 봉인가."""
    if st.get("kind") != "retry" or not done:
        return False
    t = int(done[-1]["t"])
    return st["after_t"] < t < st["deadline"] and retry_trigger(done) is not None


def replay(entry_ts: int, entry: float, stop: float, tp: float, hours: list[dict]) -> dict | None:
    """vsh.replay 와 같은 순서(기한 → 손절 → 익절) · 익절가는 행에 적힌 값."""
    if not hours or int(hours[0]["t"]) != entry_ts or not entry > 0:
        return None
    end = entry_ts + DAYS * 86_400_000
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
