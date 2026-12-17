"""재도전 + 손익비 관리 SHORT 시험 — 1번(급등 정점) · VSH(거래량 폭발 윗꼬리) (2026-12-18 사장님 「1번이랑 VSH에 재도전 관리 붙여서 시험해줘」).
앞 시험(capl_retry_long_2026_12_18 · LONG 은 관리가 우위를 키우지만 만들지 못함) 의 틀을 우위가 보였던 SHORT 신호 둘에 붙인다.
  1번 : 4시간봉 · 운영 판정 pump_flip.is_peak_signal 그대로 · 첫 진입 = 신호 봉 종가(Fix 565 「즉시」 가지와 같은 뜻)
        첫 손절 = min(7일 고점 × 1.02, 진입 × 1.25) (그림자 엔진 손절과 같은 식 · 실주문은 증거금 −60% 손절이라 더 넓다 — 단순화)
  VSH : 1시간봉 · 운영 판정 vsh.is_signal 그대로 · 첫 진입 = 신호 봉 종가 · 첫 손절 = 신호 봉 고가 × 1.05 (운영과 같음)
  재도전 : 손절되면 같은 구간(10일) 안에서 「종가 < 직전 3봉 저가」 에 다시 SHORT · 손절 = 직전 6봉 고가 +0.5% (1.5~15%)
           최대 TRIES 번 · 매번 같은 크기(마틴게일 아님) · 이기면 그 구간 끝
  관리 5종 : FIX25 2.5R 고정 · BT3/BT5 +1R 본전 뒤 최저 종가 + 3/5×ATR 트레일 · HALF +2R 절반 익절 · STEP 계단식 잠금
  최대 보유 10일(1번 60봉 · VSH 240봉) · 손절 먼저(같은 봉 안 보수적) · 수수료 0.2%/왕복 · 24시간 거래대금 ≥ RH.LIQ
  대조 : 무작위(같은 종목·같은 달·같은 손절폭·같은 관리·SHORT)
연구 전용 — 주문 없음. 숫자는 모두 Claude가 정함.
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
from capl_retry_long_2026_12_18 import summ  # noqa: E402
from app.services import pump_flip as PF, vsh, vsw  # noqa: E402

MGS = ("FIX25", "BT3", "BT5", "HALF", "STEP")
P = PF.Params()


def manage(i, e, d, h, l, c, atr, mg, maxh):
    """SHORT 진입 i(가격 e, 손절폭 d) → (R, 청산 봉)."""
    sl = e * (1 + d); best = e; be = False; half = False; real = 0.0; w = 1.0
    end = min(i + maxh, len(c) - 1)
    for j in range(i + 1, end + 1):
        if h[j] >= sl:
            return real + w * (e - sl) / e / d - RH.FEE / d, j
        best = min(best, c[j])
        if mg == "FIX25":
            if l[j] <= e * (1 - 2.5 * d):
                return 2.5 - RH.FEE / d, j
            continue
        if not be and l[j] <= e * (1 - d):
            be = True; sl = min(sl, e)
        if mg == "HALF" and not half and l[j] <= e * (1 - 2 * d):
            half = True; real = 1.0; w = 0.5
        if mg == "STEP":
            m = int((1 - l[j] / e) / d)
            if m >= 2:
                sl = min(sl, e * (1 - (m - 1) * d))
        elif be:
            sl = min(sl, best + (5 if mg == "BT5" else 3) * atr[j])
    return real + w * (e - c[end]) / e / d - RH.FEE / d, end


def episodes(name, t, v, first):
    """first = [(i, d)] 첫 진입 후보(신호 봉·손절폭). → [(mg, tries, t0, rs, rbs)]"""
    o, h, l, c, vol = v.T
    n = len(c)
    tr = np.maximum(h[1:], c[:-1]) - np.minimum(l[1:], c[:-1])
    atr = np.r_[np.nan, RH.roll(tr, 14, np.mean)]; atr = np.where(np.isfinite(atr), atr, h - l)
    per_day = 6 if name == "1번" else 24
    win = maxh = 10 * per_day
    q24 = RH.roll(vol * c, per_day, np.sum)
    lo3 = RH.roll(l, 3, np.min); hi6 = RH.roll(h, 6, np.max)
    mon = t // (30 * 24 * RH.H)
    out = []
    for mg in MGS:
        for tries in (1, 3):
            rng = random.Random(n * 7 + tries)
            nxt = 0
            for i, d0 in first:
                if i < nxt or i >= n - 2 or not (q24[i] >= RH.LIQ):
                    continue
                rs, rbs = [], []
                k, d, att = i, d0, 0
                while True:
                    r, j = manage(k, c[k], d, h, l, c, atr, mg, maxh)
                    same = np.where((mon == mon[k]) & (np.arange(n) < n - maxh - 1) & (np.arange(n) > 40))[0]
                    if len(same):
                        q = int(same[rng.randrange(len(same))])
                        rbs.append(manage(q, c[q], d, h, l, c, atr, mg, maxh)[0])
                    rs.append(r); att += 1; nxt = j + 1
                    if r > 0 or att >= tries:
                        break
                    k = None
                    for kk in range(j + 1, min(i + win, n - 2)):
                        if c[kk] < lo3[kk - 1]:
                            dd = (hi6[kk] * 1.005 - c[kk]) / c[kk]
                            k, d = kk, min(max(dd, RH.MIN_D), 0.15)
                            break
                    if k is None:
                        break
                out.append((name, mg, tries, int(t[i]), rs, rbs))
                nxt = max(nxt, i + 1)
    return out


def run_sym(sym):
    z = RH.load(sym)
    if z is None or sym == "BTCUSDT":
        return []
    t1, v1 = z
    out = []
    # VSH (1시간봉)
    h1, c1 = v1[:, 1], v1[:, 3]
    bars = [{"o": a, "h": b, "l": cc, "c": d, "v": e} for a, b, cc, d, e in v1]
    rs6 = vsw.rsi6(list(c1))
    fv = []
    for i in range(40, len(c1) - 2):
        if vsh.is_signal(bars, i, rs6):
            d = (h1[i] * 1.05 - c1[i]) / c1[i]
            if 0 < d <= 0.30:
                fv.append((i, max(d, RH.MIN_D)))
    out += [x[:3] + (sym,) + x[3:] for x in episodes("VSH", t1, v1, fv)]
    # 1번 (4시간봉)
    t4, v4 = bars4(t1, v1)
    if len(t4) > 100:
        b4 = PF.indicators([{"t": int(tt), "o": r[0], "h": r[1], "l": r[2], "c": r[3]} for tt, r in zip(t4, v4)])
        f1 = []
        for i in range(42, len(b4) - 2):
            if PF.is_peak_signal(b4, i, P):
                e = b4[i]["c"]; hi7 = max(y["h"] for y in b4[i - 42:i + 1])
                sl = min(hi7 * (1 + P.short_peak_buf), e * (1 + P.short_max_sl))
                d = (sl - e) / e
                if d > 0:
                    f1.append((i, max(d, RH.MIN_D)))
        out += [x[:3] + (sym,) + x[3:] for x in episodes("1번", t4, v4, f1)]
    return out


def main():
    syms = RH.symbols()
    with Pool(max(2, os.cpu_count() - 1)) as pl:
        res = pl.map(run_sym, syms, chunksize=4)
    eps = [x for r in res for x in r]
    reg = RH.btc_regime()
    rep = {}
    for name in ("1번", "VSH"):
        for mg in MGS:
            for tries in (1, 3):
                sel = [(tries, e[3], e[4], e[5], e[6]) for e in eps if e[0] == name and e[1] == mg and e[2] == tries]
                # summ 은 (tries, sym, t, rs, rbs) 모양을 받는다
                cell = {"발견25-26": summ([s for s in sel if s[2] >= RH.SPLIT]), "검증23-24": summ([s for s in sel if s[2] < RH.SPLIT])}
                cell["장세"] = {g: summ([s for s in sel if reg.get(datetime.fromtimestamp(s[2] / 1000, timezone.utc).strftime("%Y-%m")) == g])
                               for g in ("상승", "보합", "하락")}
                rep[f"{name}/{mg}/최대{tries}번"] = cell
                a, b = cell["발견25-26"], cell["검증23-24"]
                print(f"{name} {mg:5s} x{tries} | 25-26 구간 {a.get('구간')} R {a.get('구간당R')} lo {a.get('ci90_lo')} edge {a.get('edge')} 승 {a.get('구간승률')} 이익R {a.get('평균이익R')} 낙폭 {a.get('최대낙폭R')}"
                      f" | 23-24 구간 {b.get('구간')} R {b.get('구간당R')} lo {b.get('ci90_lo')} edge {b.get('edge')} 승 {b.get('구간승률')}"
                      f" | " + " ".join(f"{g}:{v.get('구간당R')}" for g, v in cell["장세"].items()), flush=True)
    json.dump(rep, open(os.path.join(RH.HERE, "retry_short_1_vsh_2026_12_18.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main()
