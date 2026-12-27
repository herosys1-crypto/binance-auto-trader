"""🧪 Fix 598 새 최고점 사다리 SHORT 100→300→1,200→2,400 — 순수 판정 (2026-12-27 사장님 「응, SHORT 사다리 그림자로 개발하고 시험해줘」).

주문·DB·네트워크·시계 없음. 근거: scripts/entry_condition_study/newpeak_ladder_wide_study_2026_12_27.py 의 고른 칸 (D-250).
사장님 말씀(verbatim): 「첫 진입 100usdt로 시작해서 다시 상승해서 최고점이 나오면 300 추가 진입하고 다시 상승해서 최고점이 나오면 1200usdt로 진입 …
  첫번째와 두번째가 모두 청산이 되어도 최고점이 아니면 다음단계는 진입하지 않아 … 다음은 최고점에 2400 이 마지막」. 금액·「새 최고점에서만」은 사장님, 나머지 숫자는 Claude가 정함.
  과거(동시 3종목·이름순): 2020-07~2023 +9,745 · 2024~2026-11 +8,311 USDT. 🚨 타는 순서를 무작위로 바꾸면 가운데 값 +2,642 · +5,185 — 운이 섞인 값이다.
  한도 없이 전부 세면 순환당 −25.7 · +12.8 USDT(둘 다 0 과 구별 안 됨). 그래서 그림자는 **모든 신호를 기록**하고, 3종목 성적은 판정 때 순서를 바꿔 가며 계산한다. 숫자를 바꾸면 새 갈래로 센다.

상태를 저장하지 않는다: 순환은 첫 진입부터 1시간봉으로 매번 다시 계산한다(재시작·Redis 비움에 안전).

사전등록 판정 (2026-12-27 고정 · Claude가 정함): 중간 점검 2027-03-31(판정 아님) · 판정 = 끝난 순환 1,000번 또는 2027-08-31 먼저.
  통과 = 펀딩까지 넣은 순환당 평균의 주 묶음 부트스트랩 90% 하한 > 0 · 가장 좋은 1% 를 빼도 합 > 0
       · 동시 3종목으로 순서를 바꾼 500가지 중 80% 이상 이익이고 낙폭(평가손실 포함) 가운데 값 ≤ 4,000 · 같은 신호에 매번 1,000 씩 넣은 것보다 합÷낙폭이 나음.
  기록의 % 는 펀딩을 뺀 값이다 — 판정 때 실제 펀딩을 더한다. 늦게 기록한 행(created_at − opened_at > 2시간)을 뺀 값도 함께 본다.

불변식 (tests/properties/test_pbt_newpeak_ladder.py):
  L1 뒤 봉을 더 넣어도 앞에서 정해진 진입·청산은 안 바뀐다.  L2 다음 단계는 앞 진입 때까지의 최고가보다 높은 새 최고가 뒤에만, 앞 진입가 이상의 종가 뒤에만.
  L3 단계 ≤ 4, 금액 합 ≤ 4,000.  L4 단계별 금액 × % 의 합 = 순환 실현손익.
"""
from __future__ import annotations

import math

H1, H4 = 3_600_000, 14_400_000
STAGES = (100.0, 300.0, 1200.0, 2400.0)      # 사장님
FEE = 0.001
SURGE, LOOK4, MIN_QV24 = 0.20, 42, 10_000_000.0
SL = 0.25
TP_MIN, TP_MAX, TP_EXTRA = 0.20, 0.60, 0.10   # 익절 = 잃은 돈 + 든 돈의 10% 를 벌 때까지, 평단 대비 20~60% 하락
HOLD_H, WAIT_H, DEAD_H = 1440, 720, 72
MAX_CYCLES = 400                              # 그림자 안전 상한(2026년 최대 272). 실제로 쓸 때의 한도는 3종목으로 판정한다
MODES = tuple(f"npk{k}" for k in range(1, 5))
SL_WHY, TIME_LOSS, TIME_WIN, TP_WHY, DEAD_WHY, WAIT_TAIL = "손절", "기한손절", "기한익절", "익절", "거래종료", "·대기끝"
STABLES = frozenset({"USDCUSDT", "BUSDUSDT", "TUSDUSDT", "FDUSDUSDT", "USDPUSDT", "DAIUSDT", "EURUSDT"})


def _num(x) -> float | None:
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return v if math.isfinite(v) and 1e-12 < v < 1e15 else None      # 말이 안 되게 작거나 큰 값 = 깨진 봉


def _bar(b) -> tuple[float, float, float, float] | None:
    """(o, h, l, c) — 하나라도 깨졌으면 없는 봉."""
    v = tuple(_num(b.get(k)) for k in ("o", "h", "l", "c"))
    if None in v or v[2] > min(v[0], v[3]) or v[1] < max(v[0], v[3]):
        return None
    return v


def leg_pct(entry: float, exit_: float) -> float:
    """1배 SHORT 순수익 % (수수료·미끄럼 한쪽 0.10%, 펀딩 제외)."""
    r = exit_ / entry
    return (1.0 - r) * 100.0 - FEE * 100.0 - FEE * 100.0 * r


def first_signal(bars4: list[dict], t: int) -> dict | None:
    """4시간봉 t 마감 뒤: 24시간 급등 + 7일 최고점이 꺾였나. bars4 는 시간순(뒤 봉이 더 있어도 된다)."""
    by = {b["t"]: b for b in bars4 if t - LOOK4 * H4 <= b["t"] <= t}
    w, qv = [], []
    for k in range(LOOK4 + 1):
        b = by.get(t - (LOOK4 - k) * H4)
        v = _bar(b) if b else None
        if v is None:
            return None
        w.append(v)
        q = b.get("qv")
        qv.append(float(q) if isinstance(q, (int, float)) and math.isfinite(q) and q >= 0 else 0.0)
    if not (w[-1][3] < w[-1][0] and w[-1][3] < w[-2][3]) or sum(qv[-6:]) < MIN_QV24:
        return None
    ref, last3 = max(v[1] for v in w), [v[1] for v in w[-3:]]
    if max(last3) < ref:
        return None
    pk = len(w) - 3 + last3.index(max(last3))
    surge = ref / min(v[2] for v in w[pk - 6:pk + 1]) - 1.0
    return {"ref": ref, "surge": surge, "entry_t": t + H4} if surge >= SURGE else None


def replay(entry_t: int, ref: float, bars1: list[dict], upto: int | None = None) -> dict:
    """첫 진입 시각부터 다시 계산. upto = 지금 진행 중인 시간(주면 그때까지 빈 시간을 센다 — 거래가 끝난 종목). bars1 = entry_t − 4시간부터의 마감된 1시간봉 + (있으면) 진행 중인 봉 {"t","o"} 하나."""
    full, opens = {}, {}
    for b in bars1:
        v = _bar(b)
        if v is not None:
            full[b["t"]] = v
        o = _num(b.get("o")) if v is not None or "c" not in b else None
        if o is not None:
            opens[b["t"]] = o
    legs: list[dict] = []
    s = {"legs": legs, "over": False, "over_why": None, "over_t": None, "stop": None, "tp": None, "real": 0.0}
    if not opens:
        return s
    end = max(opens) if upto is None else max(upto, max(opens))
    q = av = real = 0.0
    last, le, go, nw, nwi, dead = entry_t, 0.0, True, None, 0, 0
    px = full[entry_t - H1][3] if entry_t - H1 in full else None

    def close(price: float, t: int, why: str) -> None:
        nonlocal q, real
        real += q * (av - price) - q * price * FEE
        q = 0.0
        for g in legs:
            if not g["closed"]:
                g.update(closed=True, exit_t=t, exit=price, why=why)

    def over(why: str) -> dict:
        s.update(over=True, over_why=why, over_t=t, real=real, stop=None, tp=None)
        return s

    def four(t4: int) -> tuple[float, float, float] | None:
        """1시간봉 넷이 다 있을 때만 (시가, 고가, 종가)."""
        v = [full.get(t4 + k * H1) for k in range(4)]
        return None if None in v else (v[0][0], max(x[1] for x in v), v[3][3])

    for t in range(entry_t, end + H1, H1):
        if go and t in opens and len(legs) < len(STAGES):
            a, o = STAGES[len(legs)], opens[t]
            av = (q * av + a) / (q + a / o)
            q += a / o
            real -= a * FEE
            legs.append({"stage": len(legs) + 1, "entry_t": t, "entry": o, "closed": False, "exit_t": None, "exit": None, "why": None})
            last, le, go = t, o, False
            ref, nw = max(ref, nw or 0.0), None
            s["stop"] = av * (1 + SL)
            s["tp"] = av * (1 - min(TP_MAX, max(TP_MIN, -real / (q * av) + TP_EXTRA)))
        bar = full.get(t)
        if bar is None:
            if t == end:                                                   # 진행 중인 봉 = 진입만 본다
                break
            dead += 1
            if dead >= DEAD_H:
                if q > 0 and px is not None:
                    close(px, t, DEAD_WHY)
                return over(DEAD_WHY)
        else:
            dead, px = 0, bar[3]
            if q > 0:
                o, h, low, c = bar
                why = None
                if h >= s["stop"]:
                    out, why, win = max(s["stop"], o), SL_WHY, False
                elif low <= s["tp"]:
                    out, why, win = min(s["tp"], o), TP_WHY, True
                elif t - last >= HOLD_H * H1:
                    out, win = c, c < av
                    why = TIME_WIN if win else TIME_LOSS
                if why:
                    close(out, t, why)
                    s["stop"] = s["tp"] = None
                    if win or len(legs) == len(STAGES):
                        return over(why)
        if t % H4 == 3 * H1 and len(legs) < len(STAGES):
            t4 = t - 3 * H1
            now = four(t4)
            if now:
                if now[1] > max(ref, nw or 0.0):
                    nw, nwi = now[1], t4
                prev = four(t4 - H4)
                go = nw is not None and t4 - nwi <= 2 * H4 and prev is not None and now[2] < now[0] and now[2] < prev[2] and now[2] >= le
            if q == 0 and not go and t - max(last, nwi if nw is not None else 0) >= WAIT_H * H1:
                return over(WAIT_TAIL)
    s["real"] = real
    return s


def is_over(rows: list[tuple[int, str, str | None]]) -> bool:
    """DB 에 적힌 (단계, 상태, 이유) 만으로 순환이 끝났는지 — 끝난 순환은 다시 계산하지 않는다."""
    if not rows or any(st != "CLOSED" for _, st, _ in rows):
        return False
    stage, _, why = max(rows, key=lambda r: r[0])
    return stage >= len(STAGES) or why not in (SL_WHY, TIME_LOSS)
