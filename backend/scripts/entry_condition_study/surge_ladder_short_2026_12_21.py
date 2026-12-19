"""급등 첫 꺾임 사다리 SHORT 시험 (2026-12-21 사장님 SKYAIUSDT 4시간봉 상자
「이런 차트에 첫숏 진입 1000  +30% 1000 2단계  +30 3단계 2000 으로 진입하는 로직을 만들어줘」).
사다리: 1단계 1,000 = 신호 봉 종가 · 2단계 1,000 = 1단계 체결가 × 1.30 · 3단계 2,000 = 2단계 체결가 × 1.30 (= 1단계의 1.69배). 1배 기준 명목.
신호(4시간봉 마감, 숫자 = SKYAI 한 건에서 읽음 · Claude가 정함):
  BOX  직전 3봉 RSI6 최고 ≥ 90 → 이번 < 90 · MACD 막대(+) 첫 감소 · 음봉 & 직전 종가 아래 · CCI9 < 직전 6봉 최고
       · 직전 종가 > 볼밴 상단 · 직전 종가가 6봉 전의 1.3배 이상 · 4봉 고점 = 7일 고점
  BOX80  RSI 조건만 80 · 24h 1.2배 (느슨)
  EARLY  꺾임을 안 기다림: RSI6 ≥ 95 · 종가 > 상단 · 24h ≥ 1.3배
  T·1번  기존 신호 그대로 (대조)
  무작위  BOX 와 같은 종목 ±30일 무작위 시각 (대조)
청산: 평단 대비 TP% 전량 · 손절 = 3단계 체결가 × (1+s) 또는 없음(1배 강제청산 = 평단×1.97) · 기한 일수. 같은 종목 겹침 없음.
한 봉 안 순서 = 추가 → 손절 → 익절(추가된 봉은 익절 안 함) = 불리한 쪽. 수수료·미끄럼 한쪽 0.1% · 펀딩(자료 있는 종목). 주문 없음.
"""
from __future__ import annotations
import json, os, random, sys
from multiprocessing import Pool
import numpy as np
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..")))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import rebuild_harness_2026_12_17 as RH  # noqa: E402
from rebuild_vsx_2026_12_17 import bars4  # noqa: E402
import turn_peak_short_2026_12_19 as TP  # noqa: E402
from app.services import pump_flip as PF  # noqa: E402
P = PF.Params(); H = 3_600_000; FEE = 0.001
SIGS = ("BOX", "BOX80", "EARLY", "T", "1번", "무작위")
# 이름: (단계금액, TP, 3단계 뒤 손절폭 or None, 기한일)
EX = {}
for tp in (.10, .20, .30):
    for st in (.15, .30, None):
        for dd in (14, 30):
            EX[f"사다리 TP{int(tp*100)} 손절{'없음' if st is None else int(st*100)} {dd}일"] = ((1000, 1000, 2000), tp, st, dd)
for tp in (.10, .20, .30):
    EX[f"1단계만4000 TP{int(tp*100)} 손절30 30일"] = ((4000,), tp, .30, 30)


def box(b, i, ex, hi, rise):
    cci = ex[1]; x, pv = b[i], b[i - 1]
    if i < 42 or PF.gap_in(b, i - 42, i, P.max_gap) or b[i - 7]["c"] <= 0 or pv["c"] / b[i - 7]["c"] < rise:
        return False
    return (max((b[k]["rsi6"] or 0) for k in range(i - 3, i)) >= hi > (x["rsi6"] or 0) and pv["hist"] > 0 and x["hist"] < pv["hist"]
            and x["c"] < x["o"] and x["c"] < pv["c"] and cci[i] < np.nanmax(cci[i - 6:i]) and pv["c"] > pv["up"]
            and max(b[k]["h"] for k in range(i - 3, i + 1)) >= max(b[k]["h"] for k in range(i - 42, i - 3)))


def early(b, i):
    x = b[i]
    return (i >= 42 and not PF.gap_in(b, i - 42, i, P.max_gap) and (x["rsi6"] or 0) >= 95 and x["c"] > x["up"]
            and b[i - 6]["c"] > 0 and x["c"] / b[i - 6]["c"] >= 1.3)


def sim(t, v, k, e0, cfg, fund):
    """k = 진입 뒤 첫 1시간봉. 반환 (손익, 끝 인덱스, 단계, 사유, 최대 평가손실) — 자료 끝이면 사유 '끝'."""
    amts, tp, st, dd = cfg
    qty, cost, stage, last = amts[0] / e0, amts[0], 1, e0
    fee, fp, worst, end = amts[0] * FEE, 0.0, 0.0, t[k] + dd * 24 * H
    for j in range(k, len(t)):
        o, h, l, c = v[j, :4]
        def fin(px, why):
            return cost - qty * px - fee - qty * px * FEE + fp, j, stage, why, min(worst, cost - qty * px)
        if t[j] >= end:
            return fin(o, "기한")
        added = False
        while stage < len(amts) and h >= last * 1.3:
            px = max(o, last * 1.3); qty += amts[stage] / px; cost += amts[stage]; fee += amts[stage] * FEE
            last = px; stage += 1; added = True
        avg = cost / qty
        sl = avg * 1.97
        if st is not None and stage == len(amts):
            sl = min(sl, last * (1 + st))
        if h >= sl:
            return fin(max(o, sl) if not added else sl, "손절" if st is not None else "강제청산")
        worst = min(worst, cost - qty * h)
        if not added and l <= avg * (1 - tp):
            return fin(min(o, avg * (1 - tp)), "익절")
        if fund and t[j] % (24 * H) == 0:
            fp += qty * c * fund.get(str(int(t[j])), 0.0)
    return fin(c, "끝")


def run_sym(sym):
    z = RH.load(sym)
    if z is None or sym == "BTCUSDT":
        return []
    t, v = np.asarray(z[0]), np.asarray(z[1]); t4, v4 = bars4(*z)
    if len(t4) <= 100:
        return []
    b = PF.indicators([{"t": int(tt), "o": r[0], "h": r[1], "l": r[2], "c": r[3]} for tt, r in zip(t4, v4)])
    ex = TP.extras(v4); fpth = os.path.join(RH.HERE, "cache_funding_vision", sym + ".json")
    fund = json.load(open(fpth)) if os.path.exists(fpth) else None
    S = {k: [] for k in SIGS}; rng = random.Random(sym)
    for i in range(42, len(b) - 2):
        if box(b, i, ex, 90, 1.3):
            S["BOX"].append(i)
            for _ in range(3):
                q = i + rng.randint(-180, 180)
                if 42 <= q < len(b) - 2: S["무작위"].append(q)
        if box(b, i, ex, 80, 1.2): S["BOX80"].append(i)
        if early(b, i): S["EARLY"].append(i)
        if TP.turn(b, i, ex, 1.5, True): S["T"].append(i)
        if PF.is_peak_signal(b, i, P): S["1번"].append(i)
    out = []
    for s, idx in S.items():
        for name, cfg in EX.items():
            busy = -1
            for i in (idx if s == "무작위" else sorted(idx)):
                k = int(np.searchsorted(t, t4[i] + 4 * H))
                if k >= len(t) - 2 or t[k] - t4[i] > 5 * H or (s != "무작위" and k <= busy): continue
                r = sim(t, v, k, b[i]["c"], cfg, fund); busy = r[1]
                out.append((s, name, sym, int(t[k]), int(t[r[1]]), round(float(r[0]), 2), r[2], r[3], round(float(r[4]), 1), fund is not None))
    return out


def summ(x):
    x = sorted(x, key=lambda r: r[4]); n = len(x)
    if not n: return {"n": 0}
    p = np.array([r[5] for r in x]); cum = np.cumsum(p); dd = (cum - np.maximum.accumulate(np.r_[0, cum])[1:]).min()
    by = {}
    for r in x: by.setdefault((r[2], r[3] // (30 * 24 * H)), []).append(r[5])
    g = [np.array(a) for a in by.values()]; rg = np.random.default_rng(7)
    su, ct = np.array([a.sum() for a in g]), np.array([len(a) for a in g]); pk = rg.integers(0, len(g), (2000, len(g)))
    ev = sorted([(r[3], 1) for r in x] + [(r[4], -1) for r in x]); cur = mx = 0
    for _, d in ev: cur += d; mx = max(mx, cur)
    return {"n": n, "건당": round(p.mean(), 1), "하한": round(np.quantile(su[pk].sum(1) / ct[pk].sum(1), .05), 1), "합": round(p.sum()),
            "승률": round((p > 0).mean() * 100), "최악": round(p.min()), "낙폭": round(dd), "2단계": round(np.mean([r[6] >= 2 for r in x]) * 100),
            "3단계": round(np.mean([r[6] >= 3 for r in x]) * 100), "손절": sum(r[7] in ("손절", "강제청산") for r in x), "동시": mx, "펀딩자료": round(np.mean([r[9] for r in x]) * 100)}


if __name__ == "__main__":
    with Pool(max(2, os.cpu_count() - 2)) as pl:
        R = [x for r in pl.imap_unordered(run_sym, RH.symbols(), chunksize=4) for x in r]
    rep = {}
    for s in SIGS:
        for e in EX:
            q = [r for r in R if r[0] == s and r[1] == e]
            rep[f"{s}|{e}"] = {"25-26": summ([r for r in q if r[3] >= RH.SPLIT]), "23-24": summ([r for r in q if r[3] < RH.SPLIT])}
            if s == "BOX" or e in ("사다리 TP10 손절30 30일", "사다리 TP20 손절30 30일", "1단계만4000 TP20 손절30 30일"):
                print(s, e, *(" ".join(f"{a}{b}" for a, b in c.items()) for c in rep[f"{s}|{e}"].values()), sep=" | ", flush=True)
    json.dump(rep, open(os.path.join(RH.HERE, "surge_ladder_short_2026_12_21.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
