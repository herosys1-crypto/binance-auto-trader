"""🫴 Fix 611 1배·손절 없음 LONG — 순수 판정 (2027-01-02 사장님 「레버리지 1배속도 고려해서 롱으로」「손절없이」「1배·손절 없음 LONG 가상매매로 개발하고 시험해줘」).

주문·DB·네트워크·시계 없음. 근거: scripts/entry_condition_study/surge_start_nostop_attack_2027_01_02.py · long_1x_hold_study_2027_01_02.py (D-297).
  ss_l1x 급등 초입: 1시간봉 종가가 30일 최고가를 처음 넘음 · 30일 저가의 3배 미만 · 24시간 +30% · 4시간 거래대금 5배 · 비트코인 20일 평균 위 → 다음 봉 시가 LONG, 익절 50.
     과거 2024~26 건당 +3.0%(948건, 이김 43%). 🚨 깨 보기 여섯 가운데 계좌 낙폭(거래마다 10% 일 때 57%)에서 탈락 — 금액은 거래마다 3% 로 보고 판정한다.
  fc_l3n · fc_l4n: Fix 610 의 3·4번째 LONG 과 같은 자리에서 손절 없이. 익절 100 · 50. 과거 +10.1%(292건) · +8.4%(187건), 반토막까지 간 거래 40% · 35%.
사다리(2027-01-02 사장님 「금액을 1000 → 2000 → 3000 → 4000으로 사다리 진입은 롱 1배속으로」 「Fix 611 개발 여기에 적용하면」) — 근거 long_ladder_1x_study_2027_01_02.py.
  ss_l1l 급등 초입: 첫 진입가에서 20% 내릴 때마다 더 산다. 과거 2024~26 순환 평균 +198 USDT(967순환, 이김 59%, 최악 −6,781).
  fc_l3l 3번째 · fc_l4l 4번째: 첫 진입가에서 10% 오를 때마다 더 산다. 과거 +579(300순환, 42%, 최악 −9,427) · +525(180순환, 43%, 최악 −9,266).
  셋 다 평균 진입가에서 +50% 에 모두 익절 · 첫 진입 뒤 30일째 모두 정리. 성적(roi_pct)은 준비금 10,000 USDT 에 대한 %. 금액은 사장님, 간격·익절·기간은 Claude가 정함.
모두 1배 · 손절 없음 · 30일째 종가에 정리(더 들면 과거 평균이 손실로 바뀐다). 숫자는 Claude가 정함. 결과를 보고 바꾸지 않는다 — 바꾸면 새 mode 로 따로 센다.

사전등록 판정 (2027-01-02 고정 · mode 마다 따로): 중간 점검 2027-03-31(판정 아님) · 판정 = 끝난 거래 100건 또는 2027-12-31 먼저.
  통과 = 평균 > 0 · 주 묶음 부트스트랩 90% 하한 > 0 · 가장 번 종목 5개를 빼도 > 0 · 20칸 × 3% 계좌를 날마다 평가한 낙폭 ≤ 30%.
  사다리 셋은 계좌를 10순환 × 10,000 USDT 로 보고 같은 기준(낙폭 ≤ 30%)을 쓴다.
  fc_l3n · fc_l4n 은 같은 기간 손절 있는 원본(fc_l3 · fc_l4)보다 평균이 높아야 한다. 통과해도 실주문은 사장님 결정.

불변식 (tests/properties/test_pbt_hold_long.py):
  H1 뒤 봉이 있든 없든 앞 판정은 같다.   H2 나눠 처리하나 한 번에 처리하나, 두 번 처리하나 거래가 같다.
  H3 방식마다 거래가 겹치지 않고, 손실이 아무리 커도 「손절」로 닫지 않으며 손익은 −100% 아래로 가지 않는다.   H4 봉이 빠지면 추측해서 닫지 않는다(gap).
  H5 사다리는 1→2→3→4 차례로만 채우고, 넣은 돈은 10,000 을 넘지 않으며, 손실은 넣은 돈을 넘지 않는다.
"""
from __future__ import annotations

from bisect import bisect_left
from dataclasses import dataclass
from math import isfinite

from app.services.shape_follow import runs
from app.services.tier_flip import COST, H1, MIN_QV, N24, N30, N7, Leg, ok_price, replay



@dataclass(frozen=True)
class Ladder:
    name: str
    way: int                                   # −1 내릴 때 더 산다 · +1 오를 때 더 산다
    gap: float                                 # 첫 진입가에서의 간격
    tp: float                                  # 평균 진입가에서
    hold: int


SIZES = (1000.0, 2000.0, 3000.0, 4000.0)       # USDT, 1배 = 포지션 크기 (사장님)
RESERVE = sum(SIZES)
START = "ss_l1x"
STARTS = (START, "ss_l1l")
COPY = {"fc_l3": ("fc_l3n", "fc_l3l"), "fc_l4": ("fc_l4n", "fc_l4l")}   # Fix 610 거래 → 같은 자리에서 따라 여는 거래
LEGS = {                                       # 손절 1.0 = 가격 0 → 닿을 수 없다
    START: Leg("급등 초입 LONG", 1, 1.0, 0.50, 720),
    "fc_l3n": Leg("3번째 LONG(손절 없음)", 1, 1.0, 1.00, 720),
    "fc_l4n": Leg("4번째 LONG(손절 없음)", 1, 1.0, 0.50, 720),
    "ss_l1l": Ladder("급등 초입 LONG 사다리", -1, 0.20, 0.50, 720),
    "fc_l3l": Ladder("3번째 LONG 사다리", 1, 0.10, 0.50, 720),
    "fc_l4l": Ladder("4번째 LONG 사다리", 1, 0.10, 0.50, 720),
}
CAP, RISE, VOL, BTC_N = 3.0, 1.3, 5.0, 480    # 30일 저가의 배수 · 24시간 상승 · 거래대금 배수 · 비트코인 평균 봉 수


def btc_up(bars: list[dict], upto: int) -> dict[int, bool]:
    """{봉 시각: 비트코인 종가 > 최근 480봉 종가 평균}. 480봉이 이어지지 않은 시각은 없다."""
    return {t: run[i]["c"] > sum(b["c"] for b in run[i - BTC_N + 1:i + 1]) / BTC_N for t, (run, i) in runs(bars, upto).items() if i >= BTC_N - 1}


def signal(run: list[dict], i: int) -> bool:
    """이어진 봉 run 의 i 번째 마감이 급등 초입인가(비트코인 조건은 밖에서)."""
    if i < N30:
        return False
    c, qv = run[i]["c"], [b["qv"] for b in run[i - N7 - 3:i + 1]]
    return (c >= RISE * run[i - N24]["c"] and sum(qv[-N24:]) >= MIN_QV and sum(qv[-4:]) / 4 >= VOL * max(sum(qv[:-4]) / N7, 1.0)
            and c > max(b["h"] for b in run[i - N30:i]) and c < CAP * min(b["l"] for b in run[i - N30 + 1:i + 1]))


def average(fills: list[tuple]) -> float:
    """채운 것 [(시각, 값, 금액)] 의 평균 진입가."""
    return sum(a for _, _, a in fills) / sum(a / p for _, p, a in fills)


def climb(g: Ladder, entry: float, entry_t: int, bars: list[dict], upto: int) -> dict:
    """사다리 하나를 진입 봉부터 upto 봉까지. 더 산 봉과 진입 봉에서는 익절을 보지 않는다. 봉이 빠지면 거기서 멈춘다."""
    fills, by = [(entry_t, entry, SIZES[0])], {b["t"]: b for b in bars if entry_t <= b["t"] <= upto}
    res = {"closed": False, "price": None, "end": None, "why": None, "gap": False, "fills": fills}
    for k in range(g.hold):
        t = entry_t + k * H1
        if t > upto:
            break
        b = by.get(t)
        if b is None or not ok_price(b):
            return {**res, "gap": True}
        added = k == 0
        while len(fills) < len(SIZES):
            level = entry * (1 + g.way * g.gap * len(fills))
            if b["l"] > level if g.way < 0 else b["h"] < level:
                break
            op = entry if k == 0 else b["o"]
            fills.append((t, (min if g.way < 0 else max)(level, op), SIZES[len(fills)]))
            added = True
        take = average(fills) * (1 + g.tp)
        if not added and b["h"] >= take:
            return {**res, "closed": True, "price": take, "why": "익절", "end": t + H1}
        if k == g.hold - 1:
            return {**res, "closed": True, "price": b["c"], "why": "기한", "end": t + H1}
    return res


def walk(bars: list[dict], held: list[dict], ends: dict[str, int], sources: list[dict], since: int, upto: int, opens: dict[int, float], btc: dict[int, bool]) -> dict:
    """새 사건을 시간순으로. 시각은 정수 ms — 틀리면 조용히 넘기지 않고 ValueError.

    held = 열린 [{mode, entry, entry_t, steps}] (steps = 이미 기록한 사다리 단계 수, 없으면 1) · ends = {mode: 마지막으로 끝난 시각} · sources = 따라 열 Fix 610 거래 [{mode, entry, entry_t}].
    since~upto 는 급등 초입 신호를 볼 봉. 진입 시가나 비트코인 값이 아직 없으면 dropped_at 을 남긴다 → 다음에 그 봉부터 다시.
    """
    if not all(type(v) is int for v in (since, upto, *(b.get("t") for b in bars), *(x["entry_t"] for x in held + sources), *ends.values())):
        raise ValueError("시각은 정수 ms")
    ev: list[dict] = []
    state = {"gap": False, "dropped": None}
    now_open = {x["mode"]: dict(x) for x in held}
    if len(now_open) != len(held):
        raise ValueError("한 방식에 열린 거래가 둘")
    ends = dict(ends)

    def settle(mode: str) -> bool:
        """열린 거래를 닫을 수 있으면 닫는다. 비어 있으면 True."""
        if (x := now_open.get(mode)) is None:
            return True
        g = LEGS[mode]
        r = (climb if isinstance(g, Ladder) else replay)(g, x["entry"], x["entry_t"], bars, upto)
        fills = r.get("fills")
        for n in range(x.get("steps") or 1, len(fills or ())):
            ev.append({"kind": "add", "mode": mode, "entry": x["entry"], "entry_t": x["entry_t"], "step": n + 1, "t": fills[n][0], "price": fills[n][1], "usdt": fills[n][2], "avg": average(fills[:n + 1])})
        if not r["closed"]:
            state["gap"] = state["gap"] or r["gap"]
            return False
        ev.append({"kind": "close", "mode": mode, "entry": x["entry"], "entry_t": x["entry_t"], "price": r["price"], "end": r["end"], "why": r["why"], "fills": fills})
        ends[mode] = r["end"]
        del now_open[mode]
        return True

    def start(mode: str, px: float, t: int) -> None:
        now_open[mode] = {"mode": mode, "entry": px, "entry_t": t}
        ev.append({"kind": "open", "signal_t": t - H1, **now_open[mode]})

    for src, mode in ((a, m) for a, ms in COPY.items() for m in ms):
        free = settle(mode)
        for x in sorted((x for x in sources if x["mode"] == src), key=lambda x: x["entry_t"]):
            if not free:
                break
            if ends.get(mode, 0) <= x["entry_t"] <= upto + H1:
                start(mode, x["entry"], x["entry_t"])
                free = settle(mode)
    at_bar = runs(bars, upto)
    times = list(at_bar)
    for mode in STARTS:
        while settle(mode):
            t = next((t for t in times[bisect_left(times, max(since, ends.get(mode, 0) - H1)):] if btc.get(t) is not False and signal(*at_bar[t])), None)
            if t is None:
                break
            px = opens.get(t + H1)
            if t not in btc or px is None or not (isfinite(px) and 0 < px < 1e15):
                state["dropped"] = t if state["dropped"] is None else min(t, state["dropped"])
                break
            start(mode, px, t + H1)
    rank = {"close": 0, "open": 1, "add": 2}                                     # 같은 시각이면 닫고 → 열고 → 더 산다
    ev.sort(key=lambda e: (e["end"] if e["kind"] == "close" else e["t"] if e["kind"] == "add" else e["entry_t"], rank[e["kind"]], e["mode"], e.get("step", 0)))
    return {"events": ev, "gap": state["gap"], "dropped_at": state["dropped"]}


def net_pct(mode: str, entry: float, exit_: float, funding: float) -> float | None:
    """1배 LONG 순수익 %(−100 아래로는 가지 않는다). funding = 진입 뒤 ~ 청산까지 펀딩비율 합. 값이 깨졌으면 None."""
    try:
        r = (exit_ / entry - 1) * 100 - COST - 100 * funding
        return max(r, -100.0) if mode in LEGS and 0 < entry < 1e15 and 0 < exit_ < 1e15 and isfinite(r) else None
    except (TypeError, ZeroDivisionError, OverflowError):
        return None


def ladder_pct(fills: list[tuple], exit_: float, funding) -> tuple[float, float] | None:
    """(손익 USDT, 준비금 10,000 에 대한 %). funding(진입 시각) = 그 몫의 펀딩비율 합. 손실은 넣은 돈까지. 값이 깨졌으면 None."""
    try:
        usdt = sum(a * (exit_ / p - 1 - COST / 100 - funding(t)) for t, p, a in fills)
        usdt = max(usdt, -sum(a for _, _, a in fills))
        return (usdt, usdt / RESERVE * 100) if fills and 0 < exit_ < 1e15 and isfinite(usdt) else None
    except (TypeError, ZeroDivisionError, OverflowError):
        return None
