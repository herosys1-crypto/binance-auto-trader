"""🔢 Fix 610 SHORT 실패를 세다가 셋째·넷째에 LONG — 순수 판정 (2027-01-01 사장님 「첫진입이나 두번째 진입이 실패 한다 생각하고 3번째가 진짜인 포지션을 기획해줘」 · 「3번째·4번째 LONG 가상매매로 개발하고 시험해줘」).

주문·DB·네트워크·시계 없음. 근거: scripts/entry_condition_study/third_entry_study · nth_entry_study · two_fail_long_attack (_2027_01_01.py, D-295).
  탐색 SHORT(fc_s · 돈을 넣지 않고 세기만): 7일 새 고점이 30일 저가의 3배 이상이고 1시간봉이 꺾이면 진입. 손절 15 · 익절 20 · 최대 7일.
  연속 2번 손절 → 다음 봉 LONG fc_l3(손절 25 · 익절 100 · 최대 14일).  과거 2024~26 평균 +7.1%(329건), 이김 31%.
  연속 3번 손절 → 다음 봉 LONG fc_l4(손절 25 · 익절 40 · 최대 14일).   과거 2024~26 평균 +6.4%(187건), 이김 48%. 깨 보기에서 이웃 조건(4배)이 손실이라 탈락 → 비교용으로만 기록한다.
🚨 수백 칸을 본 끝에 남은 것이고 2026-12 는 8건 중 1건만 이겼다 → 가상으로 새 자료를 쌓아 판정한다. 배수 3은 사장님, 나머지 숫자는 Claude가 정함.
결과를 보고 바꾸지 않는다 — 바꾸면 새 mode 로 따로 센다.

사전등록 판정 (2027-01-02 고정 · mode 마다 따로): 중간 점검 2027-03-31(판정 아님) · 판정 = 끝난 거래 100건 또는 2027-12-31 먼저.
  통과 = 평균 > 0 · 주 묶음 부트스트랩 90% 하한 > 0 · 가장 번 종목 5개를 빼도 > 0 · 같은 기간 Fix 607 의 tf_l1(첫 실패 뒤 LONG) 평균보다 높음. 통과해도 실주문은 사장님 결정.

불변식 (tests/properties/test_pbt_fail_count_long.py):
  N1 뒤 봉이 있든 없든 앞 판정은 같다.   N2 나눠 처리하나 한 번에 처리하나, 두 번 처리하나 거래가 같다.
  N3 탐색은 겹치지 않고, LONG 은 연속 2·3번째 손절 바로 다음 봉에만 하나씩 열린다.   N4 봉이 빠지면 추측해서 닫지 않는다(gap).
"""
from __future__ import annotations

from bisect import bisect_left
from math import isfinite

from app.services.shape_follow import runs
from app.services.tier_flip import COST, H1, MIN_QV, N24, N30, N7, WARM, Leg, replay

MULT = 3.0
CHAIN = 720 * H1                             # 앞 탐색 진입에서 이보다 늦으면 처음부터 센다
WAIT = 12 * H1                               # 손절 다음 봉의 시가를 기다리는 시간. 그래도 없으면 손절만 남기고 LONG 은 열지 않는다
SCOUT = "fc_s"
LONGS = {2: "fc_l3", 3: "fc_l4"}             # 연속 손절 수 → LONG
LEGS = {
    SCOUT: Leg("실패 세기 SHORT", -1, 0.15, 0.20, 168),
    "fc_l3": Leg("3번째 LONG", 1, 0.25, 1.00, 336),
    "fc_l4": Leg("4번째 LONG", 1, 0.25, 0.40, 336),
}


def top3(run: list[dict], i: int) -> float:
    return max(b["h"] for b in run[i - 2:i + 1])


def signal(run: list[dict], i: int, young: bool) -> bool:
    """이어진 봉 run 의 i 번째 마감에서 새 고점이 꺾였나. young = run 이 상장 첫 봉부터다(30일이 안 돼도 본다)."""
    b = run[i]
    if i < (WARM if young else N30 - 1) or not (b["c"] < b["o"] and b["c"] < run[i - 1]["c"]):
        return False
    top = max(x["h"] for x in run[i - N7 + 1:i + 1])
    return (top3(run, i) >= top and top >= MULT * min(x["l"] for x in run[max(0, i - N30 + 1):i + 1])
            and sum(x["qv"] for x in run[i - N24 + 1:i + 1]) >= MIN_QV)


def fails(scouts: list[dict]) -> int:
    """맨 뒤 탐색까지 이어진 연속 손절 수."""
    n, later = 0, None
    for x in reversed(scouts):
        if x["why"] != "손절" or (later is not None and later - x["entry_t"] > CHAIN):
            break
        n, later = n + 1, x["entry_t"]
    return n


def walk(bars: list[dict], scouts: list[dict], longs: list[dict], since: int, upto: int, opens: dict[int, float], young: bool = False) -> dict:
    """since~upto 신호 봉의 새 사건을 시간순으로. 시각은 정수 ms — 틀리면 조용히 넘기지 않고 ValueError.

    scouts = [{entry, entry_t, top, end|None, why|None}] 시간순(마지막만 열려 있을 수 있다) · longs = 열린 [{mode, entry, entry_t}].
    손절 뒤 LONG 의 시가가 아직 없으면 그 손절도 내지 않고 dropped_at 을 남긴다 → 다음에 둘 다 처리된다.
    """
    if not all(type(v) is int for v in (since, upto, *(b.get("t") for b in bars), *(x["entry_t"] for x in scouts + longs), *(x["end"] for x in scouts if x["end"] is not None))):
        raise ValueError("시각은 정수 ms")
    ev: list[dict] = []
    gap, dropped = False, None
    scouts, longs = [dict(x) for x in scouts], [dict(x) for x in longs]
    at_bar = runs(bars, upto)
    times = list(at_bar)
    first = bars[0]["t"] if bars else 0

    def price(t: int) -> float | None:
        px = opens.get(t)
        return px if px is not None and isfinite(px) and 0 < px < 1e15 else None

    def close(mode: str, x: dict, r: dict) -> dict:
        return {"kind": "close", "mode": mode, "entry": x["entry"], "entry_t": x["entry_t"], "price": r["price"], "end": r["end"], "why": r["why"]}

    while True:
        x = scouts[-1] if scouts else None
        if x and x["end"] is None:
            r = replay(LEGS[SCOUT], x["entry"], x["entry_t"], bars, upto)
            if not r["closed"]:
                gap = r["gap"]
                break
            mode = LONGS.get(fails(scouts[:-1] + [{**x, "why": r["why"]}]))
            if mode and price(r["end"]) is None:
                if upto - r["end"] < WAIT:
                    dropped = r["end"] - H1
                    break
                mode = None
            x["end"], x["why"] = r["end"], r["why"]
            ev.append(close(SCOUT, x, r))
            if mode:
                new = {"mode": mode, "entry": price(r["end"]), "entry_t": r["end"]}
                longs.append(new)
                ev.append({"kind": "open", "signal_t": r["end"] - H1, "top": None, **new})
        start = max(since, x["end"] - H1) if x else since                       # 손절된 봉도 다음 신호가 될 수 있다
        bar = (lambda t: x["top"] if x and x["why"] == "손절" and t + H1 - x["entry_t"] <= CHAIN else 0.0)   # 이어지는 차례면 앞 고점을 넘어야 한다
        t = next((t for t in times[bisect_left(times, start):]
                  if signal(*at_bar[t], young and at_bar[t][0][0]["t"] == first) and top3(*at_bar[t]) > bar(t)), None)
        if t is None:
            break
        if (px := price(t + H1)) is None:
            dropped = t
            break
        scouts.append({"entry": px, "entry_t": t + H1, "top": top3(*at_bar[t]), "end": None, "why": None})
        ev.append({"kind": "open", "mode": SCOUT, "signal_t": t, "entry": px, "entry_t": t + H1, "top": scouts[-1]["top"]})
    for x in longs:
        r = replay(LEGS[x["mode"]], x["entry"], x["entry_t"], bars, upto)
        gap = gap or r["gap"]
        if r["closed"]:
            ev.append(close(x["mode"], x, r))
    ev.sort(key=lambda e: (e["end"] if e["kind"] == "close" else e["entry_t"], e["kind"] == "open", e["mode"]))
    return {"events": ev, "gap": gap, "dropped_at": dropped}


def net_pct(mode: str, entry: float, exit_: float, funding: float) -> float | None:
    """1배 순수익 %. funding = 진입 뒤 ~ 청산까지 펀딩비율 합(양수면 LONG 이 내고 SHORT 이 받음). 값이 깨졌으면 None."""
    s = LEGS[mode].side
    try:
        r = s * (exit_ / entry - 1) * 100 - COST - s * 100 * funding
        return r if 0 < entry < 1e15 and 0 < exit_ < 1e15 and isfinite(r) else None
    except (TypeError, ZeroDivisionError, OverflowError):
        return None
