"""급등 「꺾임」 SHORT 시험 — CLOUSDT 12/17 09시 KST 봉 분석에서 뽑은 조건을 다른 급등 종목에 (2026-12-19 사장님
「이 꺾임 조건으로 다른 급등 종목들도 시험해주고 우리로직을 수정한 자동매매 로직을 하나 만들어줘」).

CLO 꺾임 봉(4시간봉)에서 동시에 보인 것:
  RSI6 가 3봉 넘게 90+ 에 붙어 있다가 처음 90 아래로 · MACD 막대(+)가 최고 다음 봉에서 처음 줄어듦
  CCI 가 직전 6봉 최고보다 낮음(가격이 버티는 동안 먼저 내려감) · OBV 가 직전 6봉 최고보다 낮음(분배)
  거래량 폭발 봉(20봉 평균의 N배)이 직전 6봉 안 · 음봉 + 직전 종가 아래 마감 · 4봉 고점 = 7일 고점 근처
변형(모두 4시간봉 · 진입 = 신호 봉 종가 = 즉시):
  1번      운영 pump_flip.is_peak_signal 그대로 (대조)
  T핵심R   13봉 상승 ≥ R배 + RSI 90 이탈 + MACD 첫 감소 + 음봉 + 고점 근처            (R = 1.5 / 2.0)
  T전체R   T핵심 + CCI 하락 + OBV 하락 + 거래량 폭발(≥10배) 6봉 안
  1번+T    1번 신호이면서 T전체 1.5 조건도 충족 (우리 로직 수정안 후보)
손절 = min(7일 고점 × 1.02, 진입 × 1.25) (1번 그림자와 같음) · 관리 5종·재도전은 retry_short_1_vsh 와 같은 함수.
연구 전용 — 주문 없음. 숫자(90 · 10배 · 6봉 · 1.5배)는 CLO 한 건에서 읽은 값 = Claude가 정함 → 과적합 위험, 두 기간으로 본다.
"""
from __future__ import annotations
import json, os, sys
from datetime import datetime, timezone
from multiprocessing import Pool
import numpy as np

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..")))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import rebuild_harness_2026_12_17 as RH  # noqa: E402
from rebuild_vsx_2026_12_17 import bars4  # noqa: E402
from capl_retry_long_2026_12_18 import summ  # noqa: E402
import retry_short_1_vsh_2026_12_18 as RS  # noqa: E402
from app.services import pump_flip as PF  # noqa: E402

P = PF.Params()
VARS = ("1번", "T핵심1.5", "T핵심2.0", "T전체1.5", "T전체2.0", "1번+T")
RSI_HI, VOL_X, LB = 90.0, 10.0, 6


def extras(v4):
    o, h, l, c, vol = v4.T
    obv = np.cumsum(np.sign(np.diff(c, prepend=c[0])) * vol)
    tp = (h + l + c) / 3
    cci = np.full(len(c), np.nan)
    for i in range(8, len(c)):
        w = tp[i - 8:i + 1]; md = np.mean(np.abs(w - w.mean()))
        cci[i] = (tp[i] - w.mean()) / (0.015 * md) if md > 0 else 0.0
    va = np.r_[np.nan, RH.roll(vol, 20, np.mean)[:-1]]          # 직전 20봉 평균(자기 봉 제외)
    return obv, cci, vol / va


def turn(b, i, ex, rise_min, full):
    obv, cci, vx = ex
    if i < 42 or PF.gap_in(b, i - 42, i, P.max_gap):
        return False
    x, pv = b[i], b[i - 1]
    if b[i - 13]["c"] <= 0 or pv["c"] / b[i - 13]["c"] < rise_min:
        return False
    r = [b[k]["rsi6"] or 0.0 for k in range(i - 3, i)]
    if not (max(r) >= RSI_HI and (x["rsi6"] or 0.0) < RSI_HI):
        return False
    if not (pv["hist"] > 0 and x["hist"] < pv["hist"]):
        return False
    if not (x["c"] < x["o"] and x["c"] < pv["c"]):
        return False
    if max(b[k]["h"] for k in range(i - 3, i + 1)) < max(b[k]["h"] for k in range(i - 42, i - 3)):
        return False
    if full:
        if not (cci[i] < np.nanmax(cci[i - LB:i]) and obv[i] < obv[i - LB:i].max()):
            return False
        if not (np.nanmax(vx[i - LB:i + 1]) >= VOL_X):
            return False
    return True


def run_sym(sym):
    z = RH.load(sym)
    if z is None or sym == "BTCUSDT":
        return []
    t4, v4 = bars4(*z)
    if len(t4) <= 100:
        return []
    b4 = PF.indicators([{"t": int(tt), "o": r[0], "h": r[1], "l": r[2], "c": r[3]} for tt, r in zip(t4, v4)])
    ex = extras(v4)
    fs = {k: [] for k in VARS}
    for i in range(42, len(b4) - 2):
        e = b4[i]["c"]; hi7 = max(y["h"] for y in b4[i - 42:i + 1])
        d = (min(hi7 * (1 + P.short_peak_buf), e * (1 + P.short_max_sl)) - e) / e
        if d <= 0:
            continue
        d = max(d, RH.MIN_D)
        p1 = PF.is_peak_signal(b4, i, P)
        tf15 = turn(b4, i, ex, 1.5, True)
        hit = {"1번": p1, "T핵심1.5": turn(b4, i, ex, 1.5, False), "T핵심2.0": turn(b4, i, ex, 2.0, False),
               "T전체1.5": tf15, "T전체2.0": turn(b4, i, ex, 2.0, True), "1번+T": p1 and tf15}
        for k, ok in hit.items():
            if ok:
                fs[k].append((i, d))
    out = []
    for k in VARS:
        if fs[k]:
            # episodes 는 이름 「1번」 일 때 4시간봉 기준(하루 6봉)으로 본다 → 이름만 바꿔 붙인다
            out += [(k,) + x[1:3] + (sym,) + x[3:] for x in RS.episodes("1번", t4, v4, fs[k])]
    return out


def main():
    syms = RH.symbols()
    with Pool(max(2, os.cpu_count() - 1)) as pl:
        res = pl.map(run_sym, syms, chunksize=4)
    eps = [x for r in res for x in r]
    reg = RH.btc_regime()
    rep = {}
    for name in VARS:
        for mg in RS.MGS:
            for tries in (1, 3):
                sel = [(tries, e[3], e[4], e[5], e[6]) for e in eps if e[0] == name and e[1] == mg and e[2] == tries]
                cell = {"발견25-26": summ([s for s in sel if s[2] >= RH.SPLIT]), "검증23-24": summ([s for s in sel if s[2] < RH.SPLIT]),
                        "종목수": len({s[1] for s in sel})}
                cell["장세"] = {g: summ([s for s in sel if reg.get(datetime.fromtimestamp(s[2] / 1000, timezone.utc).strftime("%Y-%m")) == g])
                               for g in ("상승", "보합", "하락")}
                rep[f"{name}/{mg}/최대{tries}번"] = cell
                a, b = cell["발견25-26"], cell["검증23-24"]
                print(f"{name:8s} {mg:5s} x{tries} | 25-26 n {a.get('구간')} R {a.get('구간당R')} lo {a.get('ci90_lo')} edge {a.get('edge')} 승 {a.get('구간승률')} 낙폭 {a.get('최대낙폭R')}"
                      f" | 23-24 n {b.get('구간')} R {b.get('구간당R')} lo {b.get('ci90_lo')} edge {b.get('edge')} 승 {b.get('구간승률')}"
                      f" | " + " ".join(f"{g}:{v.get('구간당R')}({v.get('구간', 0)})" for g, v in cell["장세"].items()), flush=True)
    # CLO 확인: 12/17 09시 KST 봉 = 12/17 00:00 UTC
    json.dump(rep, open(os.path.join(RH.HERE, "turn_peak_short_2026_12_19.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main()
