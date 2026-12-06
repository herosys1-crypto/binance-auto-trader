"""장기 하락 뒤 급등 「시작」 LONG 연구 (2026-12-07 사장님 「장기 하락후 급등하는 조건을 찾아서 롱진입을 찾아주고 … 상승전에 진입하는
로직을 만들수 있을것 같아 장기 하락후 상승인데 장기 하락한 심볼코인을 분석해서 찾아줘」 · STRKUSDT 10/11 0.1266 → 12/03 0.0244 → 3일 +200%).
연구 전용 · 판정 무변경 · 주문 없음.

자료
  일봉 = cache_daily_vision/SYM_1d.json (data.binance.vision · 폐지 종목 포함 = 생존 편향 없음 · ~2026-10-18)
         + 그 뒤는 cache_1h_all/SYM.json 1시간봉을 UTC 일봉으로 묶어 이어 붙임(~2026-12-03). 거래량 = 거래대금(USDT).
  급등 정점(4H) 뒤따름 확인 = cache_1h_all 180일 구간만 (운영 판정 부품 app.services.pump_flip 그대로).
모든 판정은 그 일봉 마감 값으로(미래 없음) · 진입 = 그 종가 · 청산은 다음 날부터 일봉 고저(같은 날 손절·익절 둘 다면 손절).
돈: 증거금 100 · 레버 2 (명목 200) · 체결당 0.1% (수수료 0.05 + 슬리피지 0.05) · 펀딩 미반영 · 같은 종목 재진입 30일 막기.
바닥(base, 전날 마감 기준):
  dd60/dd70/dd80 : 120일 최고가 대비 종가 낙폭 ≥ 60/70/80%
  +sq  : 일봉 볼밴(20,2) 폭이 지난 120일 중 하위 20%    +dry : 20일 평균 거래대금 ≤ 90일 평균 × 0.7
방아쇠(당일 마감):
  bbup  : 종가 > 볼밴 상단      vol3/5/10 : 양봉 + 거래대금 ≥ 20일 평균 × 3/5/10
  obv30 : OBV 30일 신고          hi20 : 종가 > 직전 20일 최고가      macd : 0 아래 MACD 히스토그램이 2봉 연속 감소 뒤 상승 전환
  bbup+vol3 : 둘 다
청산: SL/TP 쌍 (10/20 · 10/30 · 15/30 · 15/50) · trail(+20% 도달 뒤 최고가 대비 −10%, 최초 손절 −15%) · 최대 30일
대조군: 같은 방아쇠·바닥 없음 / 바닥 상태 날 전부(30일 간격) 진입 = 「바닥만」
"""
import glob
import json
import os
import random
import sys
import time
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.abspath(os.path.join(HERE, "..", "..")))
sys.path.insert(0, HERE)
from app.services import pump_flip as PF  # noqa: E402
import pump_mtf_study_2026_12_03 as M  # noqa: E402

D = 86_400_000
H = 3_600_000
COST = 0.001
UNIT = 200.0
EXITS = [("SL10/TP20", 0.10, 0.20, None), ("SL10/TP30", 0.10, 0.30, None), ("SL15/TP30", 0.15, 0.30, None),
         ("SL15/TP50", 0.15, 0.50, None), ("trail20/10", 0.15, None, (0.20, 0.10))]
BASES = ["none", "dd60", "dd70", "dd80", "dd70+sq", "dd70+dry", "dd60+sq+dry"]
TRIGS = ["bbup", "vol3", "vol5", "vol10", "obv30", "hi20", "macd", "bbup+vol3"]
HOLD = 30
COOLDOWN = 30


def load_daily():
    out = {}
    for f in glob.glob(os.path.join(HERE, "cache_daily_vision", "*_1d.json")):
        sym = os.path.basename(f)[:-8]
        rows = json.load(open(f))
        d = [[int(r[0]), float(r[1]), float(r[2]), float(r[3]), float(r[4]), float(r[7])] for r in rows]
        hf = os.path.join(M.D, sym + ".json")
        if os.path.exists(hf) and d:
            last = d[-1][0]
            agg = {}
            for t, o, h, l, c, v in json.load(open(hf)):
                k = (t // D) * D
                if k <= last:
                    continue
                a = agg.get(k)
                if a is None:
                    agg[k] = [k, o, h, l, c, v, 1]
                else:
                    a[2] = max(a[2], h); a[3] = min(a[3], l); a[4] = c; a[5] += v; a[6] += 1
            for k in sorted(agg):
                if agg[k][6] == 24:
                    d.append(agg[k][:6])
        if len(d) >= 200:
            out[sym] = d
    return out


def ind(d):
    n = len(d)
    c = [x[4] for x in d]; v = [x[5] for x in d]
    mb = [None] * n; up = [None] * n; dn = [None] * n; bbw = [None] * n
    for i in range(19, n):
        w = c[i - 19:i + 1]; m = sum(w) / 20
        sd = (sum((x - m) ** 2 for x in w) / 20) ** 0.5
        mb[i], up[i], dn[i] = m, m + 2 * sd, m - 2 * sd
        bbw[i] = (4 * sd / m) if m else None
    def ema(xs, k):
        a = 2 / (k + 1); e = None; out = []
        for x in xs:
            e = x if e is None else e + a * (x - e); out.append(e)
        return out
    e12, e26 = ema(c, 12), ema(c, 26)
    macd = [a - b for a, b in zip(e12, e26)]
    sig = ema(macd, 9)
    hist = [a - b for a, b in zip(macd, sig)]
    obv = [0.0] * n
    for i in range(1, n):
        obv[i] = obv[i - 1] + (v[i] if c[i] > c[i - 1] else (-v[i] if c[i] < c[i - 1] else 0))
    from collections import deque
    hi120 = [None] * n; dq = deque()
    for i in range(n):
        while dq and d[dq[-1]][2] <= d[i][2]:
            dq.pop()
        dq.append(i)
        if dq[0] <= i - 120:
            dq.popleft()
        hi120[i] = d[dq[0]][2]
    return {"hi120": hi120, "c": c, "v": v, "mb": mb, "up": up, "dn": dn, "bbw": bbw, "hist": hist, "obv": obv}


def base_ok(d, I, i, name):
    """i 일 마감 기준 바닥 상태."""
    if name == "none":
        return True
    if i < 120:
        return False
    dd = 1 - d[i][4] / I["hi120"][i]
    need = {"dd60": .6, "dd70": .7, "dd80": .8}[name.split("+")[0]]
    if dd < need:
        return False
    if "sq" in name:
        ws = [w for w in I["bbw"][i - 119:i + 1] if w is not None]
        if not ws or I["bbw"][i] is None or sorted(ws).index(I["bbw"][i]) > 0.2 * len(ws):
            return False
    if "dry" in name:
        v20 = sum(I["v"][i - 19:i + 1]) / 20; v90 = sum(I["v"][i - 89:i + 1]) / 90
        if v90 <= 0 or v20 > 0.7 * v90:
            return False
    return True


def trig_ok(d, I, i, name):
    if i < 40:
        return False
    c = I["c"]
    def one(t):
        if t == "bbup":
            return I["up"][i] is not None and c[i] > I["up"][i]
        if t.startswith("vol"):
            k = float(t[3:]); avg = sum(I["v"][i - 20:i]) / 20
            return d[i][4] > d[i][1] and avg > 0 and I["v"][i] >= k * avg
        if t == "obv30":
            return I["obv"][i] > max(I["obv"][i - 30:i])
        if t == "hi20":
            return c[i] > max(x[2] for x in d[i - 20:i])
        if t == "macd":
            h = I["hist"]
            return h[i - 1] < 0 and h[i - 2] < h[i - 3] and h[i - 1] < h[i - 2] and h[i] > h[i - 1]
        return False
    return all(one(t) for t in name.split("+"))


def exit_sim(d, i, sl_p, tp_p, trail):
    e = d[i][4]
    sl = e * (1 - sl_p); tp = e * (1 + tp_p) if tp_p else None
    peak = e; armed = False; mfe = 0.0
    for j in range(i + 1, min(len(d), i + 1 + HOLD)):
        t, o, h, l, c, _ = d[j]
        mfe = max(mfe, h / e - 1)
        if trail:
            if armed:
                sl = max(sl, peak * (1 - trail[1]))
        if l <= sl:
            ex = min(o, sl); return ex, j, mfe, "SL"
        if tp and h >= tp:
            return tp, j, mfe, "TP"
        if trail:
            peak = max(peak, h)
            if peak >= e * (1 + trail[0]):
                armed = True
    j = min(len(d) - 1, i + HOLD)
    if j <= i:
        return None
    return d[j][4], j, mfe, "EXP"


def pnl(e, ex):
    return UNIT * (ex / e - 1) - 2 * UNIT * COST


def stats(tr, mid):
    if not tr:
        return {"n": 0}
    s = sorted(tr, key=lambda x: x["out"])
    cum = pk = dd = 0.0
    for x in s:
        cum += x["pnl"]; pk = max(pk, cum); dd = min(dd, cum - pk)
    by_year = {}
    for x in tr:
        y = time.strftime("%Y", time.gmtime(x["t"] / 1000)); by_year[y] = round(by_year.get(y, 0) + x["pnl"], 1)
    return {"n": len(tr), "합계": round(sum(x["pnl"] for x in tr), 1), "건당": round(sum(x["pnl"] for x in tr) / len(tr), 2),
            "승률": round(100 * sum(x["pnl"] > 0 for x in tr) / len(tr), 1), "최악": round(min(x["pnl"] for x in tr), 1),
            "낙폭": round(dd, 1), "앞": round(sum(x["pnl"] for x in tr if x["t"] < mid), 1),
            "뒤": round(sum(x["pnl"] for x in tr if x["t"] >= mid), 1), "MFE10평균%": round(100 * sum(x["mfe"] for x in tr) / len(tr), 1),
            "연도": by_year}


def pumpflip_signals():
    """180일 1시간봉 → 4H 정점 신호 시각(마감) 목록."""
    out = {}
    p = PF.Params()
    for f in glob.glob(os.path.join(M.D, "*.json")):
        rows = json.load(open(f))
        if len(rows) < 240:
            continue
        b = PF.indicators(M.agg(rows, 4, 0))
        out[os.path.basename(f)[:-5]] = [b[i]["t"] + 4 * H for i in range(len(b)) if PF.is_peak_signal(b, i, p)]
    return out


def fetch(url):
    with urllib.request.urlopen(url, timeout=20) as r:
        return json.loads(r.read())


def current_candidates():
    info = fetch("https://fapi.binance.com/fapi/v1/exchangeInfo")
    syms = [s["symbol"] for s in info["symbols"] if s.get("contractType") == "PERPETUAL" and s.get("quoteAsset") == "USDT"
            and s.get("status") == "TRADING" and s.get("underlyingType", "COIN") == "COIN"]
    res = []
    for s in syms:
        try:
            k = fetch(f"https://fapi.binance.com/fapi/v1/klines?symbol={s}&interval=1d&limit=200")
        except Exception:  # noqa: BLE001
            continue
        time.sleep(0.12)
        d = [[int(r[0]), float(r[1]), float(r[2]), float(r[3]), float(r[4]), float(r[7])] for r in k[:-1]]   # 마지막 = 진행 중 봉 제외
        if len(d) < 130:
            continue
        I = ind(d)
        i = len(d) - 1
        bases = [b for b in BASES[1:] if base_ok(d, I, i - 1, b)]
        if not bases:
            continue
        hi120 = max(x[2] for x in d[i - 119:i + 1])
        res.append({"sym": s, "day": time.strftime("%m-%d", time.gmtime(d[i][0] / 1000)), "close": d[i][4],
                    "dd120%": round(100 * (1 - d[i][4] / hi120), 1), "bases(전날)": bases,
                    "trig(오늘)": [t for t in TRIGS if trig_ok(d, I, i, t)],
                    "trig_3d": sorted({t for t in TRIGS for q in (i - 2, i - 1, i) if trig_ok(d, I, q, t)})})
    return res


def main():
    data = load_daily()
    inds = {s: ind(d) for s, d in data.items()}
    t0 = min(d[0][0] for d in data.values()); t1 = max(d[-1][0] for d in data.values())
    mid = (t0 + t1) / 2
    pf = pumpflip_signals()
    pf_lo = json.load(open(os.path.join(M.D, "BTCUSDT.json")))[0][0] + 30 * D     # 4H 지표가 자리 잡은 뒤부터
    flags = {}
    for s_, d_ in data.items():
        I_ = inds[s_]
        n_ = len(d_)
        flags[s_] = ({b: [base_ok(d_, I_, i, b) for i in range(n_)] for b in BASES},
                     {t: [trig_ok(d_, I_, i, t) if i < n_ else False for i in range(n_)] for t in TRIGS})
    print("flags done", flush=True)
    print("symbols", len(data), "from", time.strftime("%Y-%m-%d", time.gmtime(t0 / 1000)), "to", time.strftime("%Y-%m-%d", time.gmtime(t1 / 1000)), flush=True)
    # 바닥 상태 날 (방아쇠 무관 · 30일 간격)
    out = {"t0": t0, "t1": t1, "symbols": len(data), "res": {}, "strk": [], "base_only": {}}
    entries_cache = {}
    for bname in BASES:
        for tname in TRIGS + (["(바닥만)"] if bname != "none" else []):
            ents = []
            for s, d in data.items():
                I = inds[s]; last = -10 ** 9
                for i in range(121, len(d) - 1):
                    if i - last < COOLDOWN:
                        continue
                    if not flags[s][0][bname][i - 1]:
                        continue
                    if tname != "(바닥만)" and not flags[s][1][tname][i]:
                        continue
                    ents.append((s, i)); last = i
            entries_cache[(bname, tname)] = ents
            for ename, slp, tpp, tr in EXITS:
                trs = []
                for s, i in ents:
                    d = data[s]
                    r = exit_sim(d, i, slp, tpp, tr)
                    if not r:
                        continue
                    ex, j, mfe, why = r
                    T = d[i][0] + D
                    x = {"pnl": pnl(d[i][4], ex), "t": d[i][0], "out": d[j][0], "mfe": mfe, "why": why}
                    if s in pf and T >= pf_lo:
                        x["pf10"] = any(T <= q <= T + 10 * D for q in pf[s])
                    trs.append(x)
                st = stats(trs, mid)
                pfx = [x["pf10"] for x in trs if "pf10" in x]
                st["정점신호10일안"] = f"{sum(pfx)}/{len(pfx)}" if pfx else "-"
                out["res"][f"{bname}|{tname}|{ename}"] = st
        print("base", bname, "done", flush=True)
    # STRK
    if "STRKUSDT" in data:
        d = data["STRKUSDT"]; I = inds["STRKUSDT"]
        for i in range(len(d) - 12, len(d)):
            day = time.strftime("%Y-%m-%d", time.gmtime(d[i][0] / 1000))
            out["strk"].append({"day": day, "o": d[i][1], "h": d[i][2], "l": d[i][3], "c": d[i][4],
                                "bases(전날)": [b for b in BASES[1:] if base_ok(d, I, i - 1, b)],
                                "trig": [t for t in TRIGS if trig_ok(d, I, i, t)]})
    json.dump(out, open(os.path.join(HERE, "pump_prepump_long_study_2026_12_07.json"), "w", encoding="utf-8"), ensure_ascii=False)
    # 화면 요약: 바닥×방아쇠 별 가장 나은 청산 하나 + 대조군
    for key, v in out["res"].items():
        if v.get("n", 0) >= 20:
            print(f"{key:34s} n{v['n']:5d} 합{v['합계']:+9.0f} 건당{v['건당']:+6.2f} 승{v['승률']} 최악{v['최악']:+.0f} 낙폭{v['낙폭']:+.0f} 앞{v['앞']:+.0f} 뒤{v['뒤']:+.0f} MFE{v['MFE10평균%']} 정점{v['정점신호10일안']}")
    print("STRK", json.dumps(out["strk"], ensure_ascii=False))
    if "--cands" in sys.argv:
        c = current_candidates()
        json.dump(c, open(os.path.join(HERE, "pump_prepump_candidates_2026_12_07.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
        print("candidates", len(c))


if __name__ == "__main__":
    main()
