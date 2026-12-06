"""장기 하락 뒤 급등 시작 LONG — 2부: 주봉 바닥 · 4H vs 1D 방아쇠 · STRK/POWER 사례 · 현재 후보(주봉 포함)
(2026-12-07 사장님 POWERUSDT 차트 「이것들은 최고 4시간과 1봉 주봉으로 찾아 하는것 같은데」). 연구 전용 · 주문 없음.
1부 = pump_prepump_long_study_2026_12_07.py (일봉 바닥·방아쇠·청산 정의·비용 같음).

주봉 = 일봉을 월요일 0시(UTC) 시작 주로 묶음 · 진입일 마감 전에 끝난 주만 씀(미래 없음).
  Wm  : 주봉 MACD 선 < 0 이고 히스토그램이 지난주보다 큼(시그널 쪽으로 올라오는 중)
  Wx  : 주봉 MACD 선 < 0 이고 MACD 선 > 시그널(골든)      Wr : 주봉 RSI14 ≤ 40
  Wd  : 52주 최고가 대비 종가 낙폭 ≥ 80%                  Wsq: 주봉 볼밴(20,2) 폭이 지난 52주 하위 20%
4H 방아쇠(180일 1시간봉 구간만): 4H 종가 > 4H 볼밴 상단 · 양봉 · 4H 거래대금 ≥ 20봉 평균 × k (k 3·5) · 바닥 = 전날 마감 일봉 기준.
"""
import glob
import json
import os
import sys
import time
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import pump_prepump_long_study_2026_12_07 as P  # noqa: E402

D, H = P.D, P.H
WK = 7 * D


def week_key(t):
    day = t // D
    return ((day + 3) // 7) * 7 - 3          # 1970-01-01 = 목요일 → 월요일 시작


def weekly(d):
    w = {}
    for t, o, h, l, c, v in d:
        k = week_key(t)
        a = w.get(k)
        if a is None:
            w[k] = [k * D, o, h, l, c, v, 1]
        else:
            a[2] = max(a[2], h); a[3] = min(a[3], l); a[4] = c; a[5] += v; a[6] += 1
    return [w[k] for k in sorted(w)]


def w_ind(wb):
    c = [x[4] for x in wb]
    def ema(xs, k):
        a = 2 / (k + 1); e = None; out = []
        for x in xs:
            e = x if e is None else e + a * (x - e); out.append(e)
        return out
    m = [a - b for a, b in zip(ema(c, 12), ema(c, 26))]
    s = ema(m, 9)
    hist = [a - b for a, b in zip(m, s)]
    rsi = [None] * len(c); ag = al = None
    for i in range(1, len(c)):
        ch = c[i] - c[i - 1]; g, l_ = max(ch, 0), max(-ch, 0)
        if i <= 14:
            ag = (ag or 0) + g / 14; al = (al or 0) + l_ / 14
        else:
            ag = (ag * 13 + g) / 14; al = (al * 13 + l_) / 14
        if i >= 14:
            rsi[i] = 100 if al == 0 else 100 - 100 / (1 + ag / al)
    bbw = [None] * len(c)
    for i in range(19, len(c)):
        x = c[i - 19:i + 1]; mu = sum(x) / 20; sd = (sum((y - mu) ** 2 for y in x) / 20) ** .5
        bbw[i] = 4 * sd / mu if mu else None
    return {"macd": m, "sig": s, "hist": hist, "rsi": rsi, "bbw": bbw}


def w_flags(wb, W, j):
    """j = 마지막으로 끝난 주 인덱스."""
    if j < 30:
        return set()
    f = set()
    if W["macd"][j] < 0 and W["hist"][j] > W["hist"][j - 1]:
        f.add("Wm")
    if W["macd"][j] < 0 and W["macd"][j] > W["sig"][j]:
        f.add("Wx")
    if W["rsi"][j] is not None and W["rsi"][j] <= 40:
        f.add("Wr")
    hi52 = max(x[2] for x in wb[max(0, j - 51):j + 1])
    if 1 - wb[j][4] / hi52 >= 0.8:
        f.add("Wd")
    ws = [x for x in W["bbw"][max(0, j - 51):j + 1] if x is not None]
    if W["bbw"][j] is not None and ws and sorted(ws).index(W["bbw"][j]) <= 0.2 * len(ws):
        f.add("Wsq")
    return f


WBASES = ["Wm", "Wx", "Wr", "Wd", "Wsq", "Wm+Wr", "Wm+Wd", "Wm+Wr+Wd", "Wx+Wd", "dd80", "dd80+Wm", "dd80+Wr", "dd70+dry", "dd70+dry+Wm"]
DTRIG = ["vol3", "vol5", "obv30", "bbup+vol3"]


def main():
    data = P.load_daily()
    out = {"daily_weekly": {}, "h4": {}, "cases": {}, "cands": []}
    t0 = min(d[0][0] for d in data.values()); t1 = max(d[-1][0] for d in data.values()); mid = (t0 + t1) / 2
    prep = {}
    for s, d in data.items():
        I = P.ind(d)
        wb = weekly(d); W = w_ind(wb)
        wstart = [x[0] for x in wb]
        wcache = {}
        wf = []
        j = -1
        for i in range(len(d)):
            while j + 1 < len(wb) and wstart[j + 1] + WK <= d[i][0] + D:
                j += 1
            if j not in wcache:
                wcache[j] = w_flags(wb, W, j) if j >= 0 else set()
            wf.append(wcache[j])
        # 일 i 진입 판정용 묶음: 전날(i-1) 바닥 조각 + 오늘 방아쇠
        fl = [None] * len(d)
        for i in range(121, len(d) - 1):
            f = set(wf[i - 1])
            for part in ("dd60", "dd70", "dd80"):
                if P.base_ok(d, I, i - 1, part):
                    f.add(part)
            if _dry(I, i - 1):
                f.add("dry")
            for t in DTRIG:
                if P.trig_ok(d, I, i, t):
                    f.add("T:" + t)
            fl[i] = f
        prep[s] = (d, I, wf, fl)
    print("weekly prep", len(prep), flush=True)
    for bname in WBASES:
        need = set(bname.split("+"))
        for tname in DTRIG + ["(바닥만)"]:
            need2 = need | ({"T:" + tname} if tname != "(바닥만)" else set())
            for ename, slp, tpp, tr in (P.EXITS[3], P.EXITS[4]):
                trs = []
                for s, (d, I, wf, fl) in prep.items():
                    last = -10 ** 9
                    for i in range(121, len(d) - 1):
                        if i - last < P.COOLDOWN or not need2 <= fl[i]:
                            continue
                        r = P.exit_sim(d, i, slp, tpp, tr)
                        if not r:
                            continue
                        ex, jx, mfe, why = r
                        trs.append({"pnl": P.pnl(d[i][4], ex), "t": d[i][0], "out": d[jx][0], "mfe": mfe})
                        last = i
                st = P.stats(trs, mid)
                out["daily_weekly"][f"{bname}|{tname}|{ename}"] = st
                if st.get("n", 0) >= 15:
                    print(f"{bname:12s}|{tname:9s}|{ename:10s} n{st['n']:5d} 합{st['합계']:+8.0f} 건당{st['건당']:+6.2f} 승{st['승률']} 최악{st['최악']:+.0f} 낙폭{st['낙폭']:+.0f} 앞{st['앞']:+.0f} 뒤{st['뒤']:+.0f} MFE{st['MFE10평균%']} 연도{st['연도']}", flush=True)
    h4(prep, out)
    cases(out)
    json.dump(out, open(os.path.join(HERE, "pump_prepump_weekly_4h_2026_12_07.json"), "w", encoding="utf-8"), ensure_ascii=False, default=str)


def _dry(I, i):
    if i < 90:
        return False
    v20 = sum(I["v"][i - 19:i + 1]) / 20; v90 = sum(I["v"][i - 89:i + 1]) / 90
    return v90 > 0 and v20 <= 0.7 * v90


def agg4(rows):
    b, cur = [], None
    for t, o, h, l, c, v in rows:
        k = (t // H // 4) * 4 * H
        if cur is None or cur[0] != k:
            if cur and cur[6] == 4:
                b.append(cur)
            cur = [k, o, h, l, c, v, 1]
        else:
            cur[2] = max(cur[2], h); cur[3] = min(cur[3], l); cur[4] = c; cur[5] += v; cur[6] += 1
    if cur and cur[6] == 4:
        b.append(cur)
    return b


def h4(prep, out):
    """180일 구간: 4H 방아쇠 vs 1D 방아쇠 (같은 일봉 바닥)."""
    res = {}
    first_cmp = []
    for bname in ("dd80", "dd70+dry", "dd70"):
        for k in (3, 5):
            tr4, trd = [], []
            for f in glob.glob(os.path.join(P.M.D, "*.json")):
                s = os.path.basename(f)[:-5]
                if s not in prep:
                    continue
                d, I, wf, fl = prep[s]
                rows = json.load(open(f))
                if len(rows) < 240:
                    continue
                b = agg4(rows)
                didx = {x[0]: n for n, x in enumerate(d)}
                hidx = {r[0]: n for n, r in enumerate(rows)}
                last4 = -10 ** 18
                fires4 = []
                for i in range(25, len(b)):
                    T = b[i][0] + 4 * H
                    di = didx.get((b[i][0] // D) * D)
                    if di is None or di < 121:
                        continue
                    base = all((_dry(I, di - 1) if part == "dry" else P.base_ok(d, I, di - 1, part)) for part in bname.split("+"))
                    if not base:
                        continue
                    cs = [x[4] for x in b[i - 19:i + 1]]; mu = sum(cs) / 20; sd = (sum((y - mu) ** 2 for y in cs) / 20) ** .5
                    avg = sum(x[5] for x in b[i - 20:i]) / 20
                    if not (b[i][4] > mu + 2 * sd and b[i][4] > b[i][1] and avg > 0 and b[i][5] >= k * avg):
                        continue
                    if T - last4 < P.COOLDOWN * D:
                        continue
                    last4 = T
                    e = b[i][4]
                    j = hidx.get(T)
                    if j is None:
                        continue
                    r = _exit_h(rows, j, e, T)
                    if r:
                        tr4.append({**r, "t": T, "sym": s, "e": e}); fires4.append((T, e))
                # 같은 구간의 1D 방아쇠
                lastd = -10 ** 9
                t_lo = rows[0][0] + 30 * D
                for i in range(121, len(d) - 1):
                    if d[i][0] < t_lo or i - lastd < P.COOLDOWN:
                        continue
                    base = all((_dry(I, i - 1) if part == "dry" else P.base_ok(d, I, i - 1, part)) for part in bname.split("+"))
                    if not base or not P.trig_ok(d, I, i, f"bbup+vol{k}" if f"bbup+vol{k}" in ("bbup+vol3",) else f"vol{k}"):
                        continue
                    lastd = i
                    T = d[i][0] + D; e = d[i][4]
                    j = hidx.get(T)
                    if j is None:
                        continue
                    r = _exit_h(rows, j, e, T)
                    if r:
                        trd.append({**r, "t": T, "sym": s, "e": e})
                        near = [x for x in fires4 if abs(x[0] - T) <= 3 * D]
                        if near and bname == "dd70" and k == 3:
                            first_cmp.append({"sym": s, "4H_먼저_시간": round((T - near[0][0]) / H, 1), "가격차%": round((e / near[0][1] - 1) * 100, 1)})
            mid = (min([x["t"] for x in tr4 + trd] or [0]) + max([x["t"] for x in tr4 + trd] or [0])) / 2
            res[f"{bname}|4H bbup+vol{k}"] = P.stats([{**x, "out": x["out"]} for x in tr4], mid)
            res[f"{bname}|1D {'bbup+vol3' if k == 3 else 'vol5'}"] = P.stats(trd, mid)
            for kk in (f"{bname}|4H bbup+vol{k}", f"{bname}|1D {'bbup+vol3' if k == 3 else 'vol5'}"):
                v = res[kk]
                if v.get("n"):
                    print(f"[180일] {kk:24s} n{v['n']} 합{v['합계']:+.0f} 건당{v['건당']:+.2f} 승{v['승률']} 최악{v['최악']:+.0f} 낙폭{v['낙폭']:+.0f} 앞{v['앞']:+.0f} 뒤{v['뒤']:+.0f} MFE{v['MFE10평균%']}", flush=True)
    out["h4"] = res
    out["h4_vs_1d_first"] = first_cmp
    if first_cmp:
        ahead = [x["4H_먼저_시간"] for x in first_cmp]
        print(f"[같은 급등에서 4H vs 1D] n{len(first_cmp)} 4H 가 먼저인 건 {sum(a > 0 for a in ahead)} · 평균 {sum(ahead) / len(ahead):.1f}시간 먼저 · "
              f"1D 진입가가 평균 {sum(x['가격차%'] for x in first_cmp) / len(first_cmp):+.1f}% 높음", flush=True)


def _exit_h(rows, j, e, T, slp=0.15, tpp=0.50):
    sl, tp = e * (1 - slp), e * (1 + tpp); mfe = 0.0
    for q in range(j, min(len(rows), j + 30 * 24)):
        t, o, h, l, c, _ = rows[q]
        if q < j + 240:
            mfe = max(mfe, h / e - 1)
        if l <= sl:
            return {"pnl": P.pnl(e, min(o, sl)), "out": t + H, "mfe": mfe}
        if h >= tp:
            return {"pnl": P.pnl(e, tp), "out": t + H, "mfe": mfe}
    if j + 30 * 24 < len(rows):
        return {"pnl": P.pnl(e, rows[j + 30 * 24 - 1][4]), "out": rows[j + 30 * 24 - 1][0] + H, "mfe": mfe}
    return None


def fetch(url):
    with urllib.request.urlopen(url, timeout=20) as r:
        return json.loads(r.read())


def kl(sym, iv, lim):
    k = fetch(f"https://fapi.binance.com/fapi/v1/klines?symbol={sym}&interval={iv}&limit={lim}")
    return [[int(r[0]), float(r[1]), float(r[2]), float(r[3]), float(r[4]), float(r[7])] for r in k]


def cases(out):
    for sym in ("STRKUSDT", "POWERUSDT"):
        d = kl(sym, "1d", 400)[:-1]
        wb = kl(sym, "1w", 99)[:-1]
        b4 = kl(sym, "4h", 300)[:-1]
        I = P.ind(d); W = w_ind(wb)
        rows = []
        for i in range(len(d) - 8, len(d)):
            j = max(q for q in range(len(wb)) if wb[q][0] + WK <= d[i][0] + D)
            rows.append({"day": time.strftime("%m-%d", time.gmtime(d[i][0] / 1000)), "o": d[i][1], "h": d[i][2], "l": d[i][3], "c": d[i][4],
                         "일봉바닥(전날)": [b for b in P.BASES[1:] if P.base_ok(d, I, i - 1, b)] + (["dry"] if _dry(I, i - 1) else []),
                         "주봉": sorted(w_flags(wb, W, j)), "1D방아쇠": [t for t in P.TRIGS if P.trig_ok(d, I, i, t)],
                         "이후최고": round(max(x[2] for x in d[i + 1:]) / d[i][4] - 1, 2) if i + 1 < len(d) else None})
        h4rows = []
        for i in range(len(b4) - 30, len(b4)):
            cs = [x[4] for x in b4[i - 19:i + 1]]; mu = sum(cs) / 20; sd = (sum((y - mu) ** 2 for y in cs) / 20) ** .5
            avg = sum(x[5] for x in b4[i - 20:i]) / 20
            k = b4[i][5] / avg if avg else 0
            if b4[i][4] > mu + 2 * sd and b4[i][4] > b4[i][1] and k >= 3:
                h4rows.append({"4H마감": time.strftime("%m-%d %H:%M", time.gmtime((b4[i][0] + 4 * H) / 1000)), "c": b4[i][4], "거래대금배수": round(k, 1),
                               "이후최고": round(max(x[2] for x in b4[i + 1:]) / b4[i][4] - 1, 2) if i + 1 < len(b4) else None})
        out["cases"][sym] = {"daily": rows, "h4_fires": h4rows}
        print(sym, json.dumps(rows, ensure_ascii=False))
        print(sym, "4H 방아쇠", json.dumps(h4rows, ensure_ascii=False))
        time.sleep(0.3)
    # 현재 후보: 1부 후보 파일(일봉 바닥) + 주봉 판정
    cf = os.path.join(HERE, "pump_prepump_candidates_2026_12_07.json")
    if os.path.exists(cf):
        cands = json.load(open(cf, encoding="utf-8"))
        for c in cands:
            try:
                wb = kl(c["sym"], "1w", 99)[:-1]
            except Exception:  # noqa: BLE001
                continue
            time.sleep(0.12)
            if len(wb) < 35:
                c["주봉"] = "자료 부족"
                continue
            c["주봉"] = sorted(w_flags(wb, w_ind(wb), len(wb) - 1))
        json.dump(cands, open(cf, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
        out["cands"] = len(cands)


if __name__ == "__main__":
    main()
