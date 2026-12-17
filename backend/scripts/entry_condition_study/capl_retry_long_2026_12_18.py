"""재도전 LONG 시험 (2026-12-18 사장님 「처음 본것이 틀리면 두번 세번째를 공략 … 다른 방향에 손절하고 다음 기회를 기다리고 다시 진입 …
순간 순간 관리 … 롱은 청산의 위험이 있으면 1배속」).
4시간봉 LONG · 매번 같은 크기(마틴게일 아님) · R 단위라 레버리지와 무관(1배 = 크기만 작아짐).
  기회 구간 : 종가 < 볼밴 하단 · 20봉 고점 대비 저가 ≤ −12% 인 봉 → 그 뒤 WIN 봉(20일) 동안
  진입      : 종가 > 직전 3봉 고가 (작은 반등 시작)
  손절      : 직전 6봉 최저 −0.5% (최소 1.5%, 최대 15%)
  재도전    : 손절되면 같은 구간 안에서 다음 진입 신호에 다시 — 최대 TRIES 번
  관리      : +1R 이면 손절 → 본전, 그 뒤 최고 종가 − 3×ATR 트레일 · 최대 보유 MAXH 봉(30일) · 이기면 그 구간 끝
  대조      : TRIES=1 (재도전 없음) · 무작위(같은 종목·같은 달·같은 손절폭·같은 관리)
수수료 0.2%/왕복 반영. 연구 전용 — 주문 없음. 숫자는 모두 Claude가 정함.
"""
from __future__ import annotations
import json, os, random, sys
from datetime import datetime, timezone
from multiprocessing import Pool
import numpy as np

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..")))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import rebuild_harness_2026_12_17 as RH  # noqa: E402
from rebuild_vsx_2026_12_17 import bars4  # noqa: E402

WIN, MAXH, DROP = 120, 180, 0.12
GATE = os.environ.get("CAPL_GATE", "")   # "btc" = 진입 시점 BTC 4시간 종가 > EMA180(30일) 일 때만 (그 시점까지의 자료만 — 미래 참조 없음)
_BTC = None
_BR = None   # GATE="br": 알트 시장폭(1시간 종가 > EMA50 종목 비율, 4시간봉 마지막 1시간 기준) ≥ BRMIN 일 때만
BRMIN = float(os.environ.get("CAPL_BRMIN", "0.6"))


def _init(br):
    global _BR
    _BR = br


def gate_ok(t4):
    if GATE == "btc":
        return btc_up().get(t4, False)
    if GATE == "br":
        b = _BR.get(t4 + 3 * RH.H)
        return b is not None and b >= BRMIN
    return True


def btc_up():
    """{4시간봉 시작 ms: BTC 종가 > EMA180} — 마감된 봉 기준."""
    global _BTC
    if _BTC is None:
        z = RH.load("BTCUSDT")
        t4, v4 = bars4(*z)
        cc = v4[:, 3]
        _BTC = dict(zip(t4.tolist(), (cc > RH.ema(cc, 180)).tolist()))
    return _BTC


MG = os.environ.get("CAPL_MG", "BT3")
# 관리 방법 (사장님 「손익비가 좋은 로직 관리 방법」 12/18) — 모두 손절 먼저 · 최대 보유 MAXH
#   FIX25 : 2.5R 고정 익절 (오늘 앞 시험과 같은 방식)
#   BT3   : +1R 이면 본전 → 최고 종가 − 3×ATR 트레일
#   BT5   : +1R 이면 본전 → 최고 종가 − 5×ATR 트레일 (더 길게 태움)
#   HALF  : +2R 에서 절반 익절 · 본전 → 나머지 3×ATR 트레일
#   STEP  : +1R 본전 · +2R 이면 손절 +1R · +3R 이면 +2R … (계단식 이익 잠금)


def manage(i, e, stop, h, l, c, atr):
    """진입 i(종가 e) → (R, 청산 봉)."""
    d = min(max((e - stop) / e, RH.MIN_D), 0.15)
    sl = e * (1 - d); best = e; be = False; half = False; real = 0.0
    end = min(i + MAXH, len(c) - 1)
    w = 1.0
    for j in range(i + 1, end + 1):
        if l[j] <= sl:
            return real + w * (sl - e) / e / d - RH.FEE / d, j
        best = max(best, c[j])
        if MG == "FIX25":
            if h[j] >= e * (1 + 2.5 * d):
                return 2.5 - RH.FEE / d, j
            continue
        if not be and h[j] >= e * (1 + d):
            be = True; sl = max(sl, e)
        if MG == "HALF" and not half and h[j] >= e * (1 + 2 * d):
            half = True; real = 1.0; w = 0.5
        if MG == "STEP":
            m = int((h[j] / e - 1) / d)
            if m >= 2:
                sl = max(sl, e * (1 + (m - 1) * d))
        elif be:
            sl = max(sl, best - (5 if MG == "BT5" else 3) * atr[j])
    return real + w * (c[end] - e) / e / d - RH.FEE / d, end


def run_sym(sym):
    z = RH.load(sym)
    if z is None or sym == "BTCUSDT":
        return []
    t1, v1 = z
    t, v = bars4(t1, v1)
    if len(t) < 200:
        return []
    o, h, l, c, vol = v.T
    n = len(c)
    mid = RH.roll(c, 20, np.mean); sd = RH.roll(c, 20, np.std); bbl = mid - 2 * sd
    tr = np.maximum(h[1:], c[:-1]) - np.minimum(l[1:], c[:-1])
    atr = np.r_[np.nan, RH.roll(tr, 14, np.mean)]; atr = np.where(np.isfinite(atr), atr, h - l)
    q24 = RH.roll(vol * c, 6, np.sum)
    hi20 = RH.roll(h, 20, np.max); hi3 = RH.roll(h, 3, np.max); lo6 = RH.roll(l, 6, np.min)
    mon = t // (30 * 24 * RH.H)
    rng = random.Random(hash(sym) & 0xFFFF)
    out = []
    for tries in (1, 3):
        i = 30
        while i < n - 2:
            if not (c[i] < bbl[i] and l[i] / hi20[i - 1] - 1 <= -DROP and q24[i] >= RH.LIQ):
                i += 1
                continue
            start, k, att, rs, rbs = i, i + 1, 0, [], []
            while k < min(start + WIN, n - 2) and att < tries:
                if c[k] > hi3[k - 1] and gate_ok(int(t[k])):
                    stop = lo6[k] * 0.995
                    r, j = manage(k, c[k], stop, h, l, c, atr)
                    d = min(max((c[k] - stop) / c[k], RH.MIN_D), 0.15)
                    same = np.where((mon == mon[k]) & (np.arange(n) < n - MAXH - 1) & (np.arange(n) > 30))[0]
                    if len(same):
                        q = int(same[rng.randrange(len(same))])
                        rbs.append(manage(q, c[q], c[q] * (1 - d), h, l, c, atr)[0])
                    rs.append(r); att += 1
                    k = j + 1
                    if r > 0:
                        break
                else:
                    k += 1
            if rs:
                out.append((tries, sym, int(t[start]), rs, rbs))
            i = max(k, start + 1)
    return out


def summ(eps):
    if not eps:
        return {"n": 0}
    tot = np.array([sum(e[3]) for e in eps]); att = [len(e[3]) for e in eps]
    rnd = np.array([sum(e[4]) for e in eps if len(e[4]) == len(e[3])])
    flat = np.array([x for e in eps for x in e[3]])
    se = tot.std(ddof=1) / np.sqrt(len(tot)) if len(tot) > 1 else 0
    eq = np.cumsum(tot[np.argsort([e[2] for e in eps])])
    return {"구간": len(eps), "시도": int(sum(att)), "시도당R": round(float(flat.mean()), 3), "시도승률": round(float((flat > 0).mean()), 3),
            "구간당R": round(float(tot.mean()), 3), "ci90_lo": round(float(tot.mean() - 1.645 * se), 3),
            "구간승률": round(float((tot > 0).mean()), 3), "무작위구간당R": round(float(rnd.mean()), 3) if len(rnd) else None,
            "edge": round(float(tot.mean() - rnd.mean()), 3) if len(rnd) else None,
            "최악구간R": round(float(tot.min()), 2), "최대낙폭R": round(float((eq - np.maximum.accumulate(np.r_[0, eq])[1:]).min()), 1),
            "평균이익R": round(float(flat[flat > 0].mean()), 2) if (flat > 0).any() else None}


def main():
    syms = RH.symbols()
    br = {}
    if GATE == "br":
        from collections import defaultdict
        with Pool(max(2, os.cpu_count() - 1)) as pl:
            parts = pl.map(RH.breadth_part, syms, chunksize=8)
        agg = defaultdict(lambda: [0, 0])
        for z in parts:
            if z is not None:
                for tt, u in zip(*z):
                    a = agg[int(tt)]; a[0] += int(u); a[1] += 1
        br = {tt: a[0] / a[1] for tt, a in agg.items() if a[1] >= 30}
        del agg, parts
    with Pool(max(2, os.cpu_count() - 1), initializer=_init, initargs=(br,)) as pl:
        res = pl.map(run_sym, syms, chunksize=4)
    eps = [x for r in res for x in r]
    reg = RH.btc_regime()
    rep = {}
    for tries in (1, 3):
        sel = [e for e in eps if e[0] == tries]
        cell = {"발견25-26": summ([e for e in sel if e[2] >= RH.SPLIT]), "검증23-24": summ([e for e in sel if e[2] < RH.SPLIT])}
        cell["장세"] = {g: summ([e for e in sel if reg.get(datetime.fromtimestamp(e[2] / 1000, timezone.utc).strftime("%Y-%m")) == g]) for g in ("상승", "보합", "하락")}
        rep[f"최대{tries}번"] = cell
        print(f"== {MG}{GATE} 최대 {tries}번 ==", flush=True)
        for k2, v2 in cell.items():
            if k2 != "장세":
                print(f"  {k2}: {v2}")
        for g, v2 in cell["장세"].items():
            print(f"  장세 {g}: 구간 {v2.get('구간')} 구간당R {v2.get('구간당R')} edge {v2.get('edge')}")
    json.dump(rep, open(os.path.join(RH.HERE, f"capl_retry_long_2026_12_18_{MG}{GATE}.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main()
