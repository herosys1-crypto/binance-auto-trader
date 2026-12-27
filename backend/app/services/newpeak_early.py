"""🪜 Fix 601 사다리 1단계 「1번 신호 전 고점」 — 순수 판정 (2026-12-27 사장님 「응, 1번 신호 전 고점 방식 추가하고 시험해줘」).

준비 = 1번(Fix 498) 정점 신호의 조건에서 「4시간봉 음봉 마감」만 뺀 것 — 48시간 2배 · 밴드폭 1.0 · RSI6 80 · 7일 고점 근처(운영 함수 pump_flip.near_signal 그대로).
신호 = 준비된 4시간봉 바로 다음 4시간 안에서, 1시간봉이 7일 최고가(최근 3시간 안)를 찍고 꺾여 마감(음봉 · 직전 종가 아래).
근거: scripts/entry_condition_study/newpeak_ladder_first_entry_study_2026_12_27.py V3 — 순환당 +0.5(20~23) · −3.4(24~26) USDT, 둘 다 0 과 구별 안 됨. 수익 근거가 아니라 자리·낙폭을 보고 고른 방식이다.

불변식 (tests/properties/test_pbt_newpeak_early.py): E1 뒤 봉을 더 넣어도 판정이 안 바뀐다.  E2 신호의 ref = 그때까지 7일 최고가, 최근 3시간 안, 음봉.
  E3 준비 없이는 1번 신호도 없다(그 봉 스스로 새 고점을 만든 경우 제외).
"""
from __future__ import annotations

from app.services import newpeak_ladder as L
from app.services import pump_flip as PF

MIN4, HI_H = 43, 168                 # 4시간봉 최소 개수(연구와 같음: 7일 + 1봉) · 7일 = 168시간
P = PF.Params()


def _tail(bars: list[dict], t: int, iv: int) -> list[dict]:
    """t 에서 끝나는, 빈 곳 없는 봉들(오래된 것부터)."""
    by, out = {b["t"]: b for b in bars}, []
    while (b := by.get(t)) is not None and L._bar(b) is not None:
        out.append(b)
        t -= iv
    return out[::-1]


def armed(bars4: list[dict], t: int) -> bool:
    """4시간봉 t 가 마감된 때 「준비」인가."""
    b = _tail(bars4, t, L.H4)
    if len(b) < MIN4 or not sum(float(x.get("qv") or 0) for x in b[-6:]) >= L.MIN_QV24:
        return False
    n = PF.near_signal(PF.indicators(b), P)
    return n["met"] == 4 and not n["gap"]


def turn(bars1: list[dict], t: int) -> dict | None:
    """1시간봉 t 가 7일 최고점에서 꺾여 마감했나 → {ref, price}."""
    b = _tail([x for x in bars1 if t - (HI_H - 1) * L.H1 <= x["t"] <= t], t, L.H1)
    if len(b) < HI_H or not (b[-1]["c"] < b[-1]["o"] and b[-1]["c"] < b[-2]["c"]):
        return None
    ref = max(x["h"] for x in b)
    return {"ref": ref, "price": b[-1]["c"]} if max(x["h"] for x in b[-3:]) >= ref else None
