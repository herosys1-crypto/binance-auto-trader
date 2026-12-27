"""Codex·Gemini 가 따로 낸 로직 6개 — 값 수정 없이 한 번만 시험 (2026-12-27 사장님 「…재미나이 antigravity gtpcodex에게 … 로직을 만들어달라고 해서 받아서 분석해줘」).

사전등록(결과를 보기 전에 커밋): 제안 원문 = C:/ai_hq/02_Output/Duel_Lab/profit_logic_20261227/answer_{codex,gemini}.md
  C1 상대 강도 바구니(28일, 주간, 5+5) · C2 지속 양펀딩 알트 SHORT + BTC LONG · C3 동시 급락 뒤 과매도 LONG + BTC SHORT 절반
  G1 펀딩 캐리 시장중립(주간, 10+10) · G2 베타중립 모멘텀(격주, 10+10) · G3 메이저 추세 + 변동성 목표 + 펀딩 과밀 감속(3일)
합격(모두): ① 플러스인 해 5/6 이상(C2·C3 은 2024~26 세 해 모두) ② 샤프 ≥0.8 ③ 2024 이후 샤프 ≥0.5 ④ 낙폭 ≤25% ⑤ 비용 2배 플러스 ⑥ 하루 늦은 진입 플러스 ⑦ 이긴 달 ≥55%
기간: 일봉 2021-01-01~2026-11-30(펀딩 공개 자료 끝) · 1시간봉 2024-01-01~2026-11-30. 6개를 함께 보므로 하나쯤 우연히 좋을 수 있다 — 통과해도 그림자까지만.
해석으로 정한 것: C2·C3 의 BTC 헤지는 짝지은 수량만큼 줄인다 · 폐지 종목은 마지막 종가 + 0.20% · 펀딩 기록 없는 날 LONG 0.03% 냄·SHORT 0
  · 하루 늦은 시험 = 진입 판단 자료와 재조정 날을 하루 미룸(청산은 제때, G 는 재조정 전체) · G1·G2 손절 기준가는 재조정마다 그날 시가로 새로 잡음.
주문·DB·키 없음.   실행: PANEL1H=<npy> py -3.14 ai_six_logics_study_2026_12_27.py [이름 …]
"""
from __future__ import annotations
import concurrent.futures as cf, json, os, sys
import numpy as np
HERE = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, HERE)
FULL = os.path.join(HERE, "cache_funding_full")
STAB = {"USDCUSDT", "BUSDUSDT", "TUSDUSDT", "FDUSDUSDT", "USDPUSDT", "DAIUSDT", "EURUSDT"}
HR = 3_600_000
day = lambda s: int(np.datetime64(s, "D").astype(int))
A0, A1, A2 = day("2021-01-01"), day("2026-12-01"), day("2024-01-01")


def funding(syms, t0h, n, step):
    """sig[i] = 봉 i 안에서 시작 시각 ≤ t < 끝 · bar[i] = 시작 < t ≤ 끝 (그 봉 동안 든 포지션이 냄). cnt = 건수(sig·bar)."""
    S, B, cs, cb = (np.zeros((n, len(syms)), "f8") for _ in range(4))
    for j, s in enumerate(syms):
        p = os.path.join(FULL, s + ".json")
        for t, r in (json.load(open(p)) if os.path.exists(p) else []):
            h = round(t / HR) - t0h
            for M, K, i in ((S, cs, h // step), (B, cb, (h - 1) // step)):
                if 0 <= i < n:
                    M[i, j] += r; K[i, j] += 1
    return S, B, cs, cb


def rs(a, w, f):
    o = np.full(a.shape, np.nan); v = np.lib.stride_tricks.sliding_window_view(a, w, axis=0)
    with np.errstate(all="ignore"):
        for k in range(0, len(v), 256):
            o[w - 1 + k:w - 1 + k + len(v[k:k + 256])] = f(v[k:k + 256], axis=-1)
    return o


sd1 = lambda v, axis: np.std(v, axis=axis, ddof=1)


def fill(raw, total, lo, hi):
    """raw 비례, 각자 [lo, hi], 합 = total (안 되면 가능한 만큼)."""
    raw = np.asarray(raw, float)
    if not len(raw):
        return raw
    a, b = 0.0, 1e9
    for _ in range(200):
        m = (a + b) / 2
        a, b = (m, b) if np.clip(raw * m, lo, hi).sum() < total else (a, m)
    return np.clip(raw * b, lo, hi)


# ───────────── 묶음 주문 엔진 (C1·C2·C3): 벌마다 (종목, 수량, 헤지 수량)
class Lots:
    def __init__(s, P, cost, btc):
        s.O, s.C, s.B, s.cb, s.cost, s.btc = P["O"], P["C"], P["bar"], P["cb"], cost, btc
        s.nofund = 24 // P["step"] if P["step"] == 24 else 0
        s.step = P["step"]; s.cash, s.lots, s.last = 5000.0, [], {}
        s.trades, s.fund, s.miss = [], 0.0, 0

    def px(s, i, j):
        v = s.O[i, j]
        if np.isfinite(v):
            s.last[j] = v
        return s.last[j]

    def equity(s, i):
        return s.cash + sum(l["q"] * s.px(i, l["j"]) + (l["h"] * s.px(i, s.btc) if l["h"] else 0) for l in s.lots)

    def open(s, i, j, side, notional, hedge):
        p = s.O[i, j]
        if not np.isfinite(p) or notional < 5:
            return
        q = side * notional / p; h = 0.0
        if hedge:
            b = s.px(i, s.btc); h = -side * hedge * notional / b; s.cash -= h * b + abs(h * b) * s.cost
        s.cash -= q * p + notional * s.cost
        s.lots.append({"j": j, "q": q, "e": p, "i": i, "h": h, "n": notional, "f": 0.0, "hb": s.px(i, s.btc) if h else 0})

    def close(s, i, l, stop=False):
        p = s.px(i, l["j"]); c = s.cost * (2 if stop else 1)
        s.cash += l["q"] * p - abs(l["q"] * p) * c; g = l["q"] * (p - l["e"])
        if l["h"]:
            b = s.px(i, s.btc); s.cash += l["h"] * b - abs(l["h"] * b) * s.cost; g += l["h"] * (b - l["hb"])
        s.lots.remove(l); s.trades.append((l["j"], l["i"], i, g / l["n"], l["f"] / l["n"], stop))

    def carry(s, i):
        """봉 i 동안의 펀딩 + 마지막 값 갱신."""
        for l in s.lots:
            for j, q in ((l["j"], l["q"]), (s.btc, l["h"])):
                if not q:
                    continue
                v = q * s.last.get(j, l["e"])
                f = s.B[i, j] * v
                if s.cb[i, j] == 0 and s.step == 24:
                    f = 0.0003 * max(v, 0); s.miss += 1
                s.cash -= f; s.fund -= f; l["f"] -= f
                if np.isfinite(s.C[i, j]):
                    s.last[j] = s.C[i, j]

    def dead(s, i, end):
        for l in list(s.lots):
            if i > end[l["j"]]:
                s.close(i, l, True)

    def lever(s, i, E):
        g = sum(abs(l["q"] * s.px(i, l["j"])) + abs(l["h"] * (s.px(i, s.btc) if l["h"] else 0)) for l in s.lots)
        if E > 0 and g > 2 * E:
            k = 1.8 * E / g
            for l in s.lots:
                p = s.px(i, l["j"]); b = s.px(i, s.btc) if l["h"] else 0
                s.cash += (1 - k) * (l["q"] * p + l["h"] * b) - (1 - k) * (abs(l["q"] * p) + abs(l["h"] * b)) * s.cost
                l["q"] *= k; l["h"] *= k


def last_bar(C):
    ok = np.isfinite(C); return np.where(ok.any(0), len(C) - 1 - ok[::-1].argmax(0), -1)


def run_lots(name, P, cost, delay, a, z):
    O, C, syms = P["O"], P["C"], P["syms"]; btc = syms.index("BTCUSDT"); X = P["x"]; end = P["end"]
    K = Lots(P, cost, btc); E = np.zeros(z - a); ban = {}; st = P["step"]; lag = delay * (24 // st if st == 1 else 1)
    isb = np.arange(len(syms)) != btc
    for i in range(a, z):
        K.dead(i, end)
        eq = K.equity(i); E[i - a] = eq; K.lever(i, eq); d = i - 1
        if name == "C1":
            for l in list(K.lots):
                c = K.last[l["j"]] if not np.isfinite(C[d, l["j"]]) else C[d, l["j"]]
                if (c / l["e"] - 1) * np.sign(l["q"]) <= -0.15:
                    ban[(l["j"], np.sign(l["q"]))] = i + 7; K.close(i, l, True)
                elif i - l["i"] >= 28:
                    K.close(i, l)
            if (P["t0"] + i - lag) % 7 == 4:                                    # 1970-01-05 = 월요일(4)
                s = d - lag; ids = np.where(X["ok"][s] & isb & np.isfinite(X["m28"][s]))[0]
                ids = ids[np.argsort(-X["liq"][s, ids], kind="stable")][:40]
                if len(ids) >= 20:
                    o = ids[np.argsort(-X["m28"][s, ids], kind="stable")]; want = {(int(j), 1) for j in o[:5]} | {(int(j), -1) for j in o[-5:]}
                    for l in list(K.lots):
                        if (l["j"], int(np.sign(l["q"]))) not in want:
                            K.close(i, l)
                    have = {(l["j"], int(np.sign(l["q"]))) for l in K.lots}; eq = K.equity(i)
                    for j, sd in [(int(j), 1) for j in o[:5]] + [(int(j), -1) for j in o[::-1][:5]]:
                        if (j, sd) not in have and ban.get((j, sd), 0) <= i:
                            K.open(i, j, sd, 0.08 * eq, 0)
        elif name == "C2":
            for l in list(K.lots):
                if np.isfinite(C[d, l["j"]]) and C[d, l["j"]] >= 1.12 * l["e"]:
                    K.close(i, l, True)
                elif i - l["i"] >= 14 * 24:
                    K.close(i, l)
            if (P["t0"] + i) % 24 == 0:
                s = d - lag; f7 = X["f7"][s]
                ok = X["ok"][s] & isb & (X["liq"][s] >= 2e7) & (f7 >= 0.0035)
                for k in range(7):
                    ok &= (X["f1"][s - 24 * k] > 0) & (X["n1"][s - 24 * k] >= 3)
                ids = np.where(ok)[0]; ids = ids[np.argsort(-f7[ids], kind="stable")][:5]
                keep = set(ids.tolist()) if len(ids) >= 3 else set()
                for l in list(K.lots):
                    if l["j"] not in keep:
                        K.close(i, l)
                have = {l["j"] for l in K.lots}; eq = K.equity(i)
                for j in ids if keep else []:
                    if j not in have:
                        K.open(i, int(j), -1, 0.08 * eq, 1.0)
        else:
            for l in list(K.lots):
                r = C[d, l["j"]] / l["e"] - 1
                if r <= -0.10 or r >= 0.15 or i - l["i"] >= 48:
                    ban[l["j"]] = i + 168; K.close(i, l, r <= -0.10)
            s = d - lag
            if len(K.lots) < 5 and C[s, btc] / C[s - 24, btc] - 1 <= -0.05:
                ids = np.where(X["ok31"][s] & isb & (X["liq"][s] >= 2e7))[0]
                ids = ids[np.argsort(-X["liq"][s, ids], kind="stable")][:40]
                if len(ids) >= 30:
                    r = C[s, ids] / C[s - 24, ids] - 1; m = np.median(r)
                    if m <= -0.08:
                        have = {l["j"] for l in K.lots}; eq = K.equity(i)
                        for k in np.argsort(r, kind="stable"):
                            j = int(ids[k])
                            if len(K.lots) >= 5 or r[k] > m - 0.10:
                                break
                            if C[s, j] > O[s, j] and j not in have and ban.get(j, 0) <= i:
                                K.open(i, j, 1, 0.08 * eq, 0.5)
        K.carry(i)
    return E, K


# ───────────── 목표 비중 엔진 (G1·G2·G3)
def run_g(name, P, cost, delay, a, z):
    O, H, L, C, X, syms, end = P["O"], P["H"], P["L"], P["C"], P["x"], P["syms"], P["end"]; m = len(syms); t0 = P["t0"]
    q = np.zeros(m); ref = np.zeros(m); sl = np.zeros(m); last = np.zeros(m); cash = 5000.0; hwm = 5000.0; low = False
    E = np.zeros(z - a); st = {"fund": 0.0, "stops": 0, "turn": 0.0, "miss": 0, "pnl": np.zeros(m), "reb": 0, "flat": 0, "gross": []}; uni = None
    nost = np.array([s not in STAB for s in syms]); btc = syms.index("BTCUSDT")
    dn, up, half = {"G1": (0.90, 0.95, 0.5), "G2": (0.88, 0.94, 0.5), "G3": (0.85, 0.93, 0.5)}[name]

    def trade(j, tgt, p, c):
        nonlocal cash
        v = (tgt - q[j]) * p; cash -= v + abs(v) * c; st["turn"] += abs(v) / eq; st["pnl"][j] -= v + abs(v) * c; q[j] = tgt

    def rank(x, ids, rev):
        o = ids[np.argsort(-x[ids] if rev else x[ids], kind="stable")]; r = np.full(m, 10 ** 6); r[o] = np.arange(1, len(o) + 1); return r

    def choose(k, held, elig, r, buf, bad=()):
        s = [j for j in np.where(held & elig)[0] if r[j] <= buf and j not in bad]; s = sorted(s, key=lambda j: r[j])[:k]
        for j in sorted(np.where(elig & ~held)[0], key=lambda j: r[j]):
            if len(s) >= k:
                break
            if j not in bad:
                s.append(int(j))
        return [int(j) for j in s]
    for i in range(a, z):
        p = np.where(np.isfinite(O[i]), O[i], last); eq = cash + float(q @ p)
        for j in np.where((q != 0) & (i > end))[0]:
            trade(j, 0.0, last[j], 2 * cost)
        eq = cash + float(q @ p); E[i - a] = eq; hwm = max(hwm, eq); b = i - delay; s = b - 1; T = t0 + b
        reb = {"G1": T % 7 == 4, "G2": (T - day("2021-01-04")) % 14 == 0 and T >= day("2021-01-04"), "G3": (T - A0) % 3 == 0}[name]
        if name == "G3" and (uni is None or np.datetime64(T, "D").astype(str).endswith("-01")):
            ids = np.where((X["age"][s] >= 120) & (X["q60"][s] >= 5e7) & (X["n30"][s] >= 60) & nost & np.isfinite(C[s]))[0]
            uni = ids[np.argsort(-X["q60"][s, ids], kind="stable")][:15]
        if reb and eq > 0:
            st["reb"] += 1; low = eq <= dn * hwm or (low and eq < up * hwm); w = np.zeros(m); lo = 5 / eq
            if name == "G3":
                w0 = np.zeros(m)
                for j in uni:
                    v = X["v20s"][s, j]
                    if not np.isfinite(v) or not np.isfinite(C[s, j]):
                        continue
                    sc = np.mean([np.clip((X[f"e{f}"][s, j] - X[f"e{g}"][s, j]) / (C[s, j] * max(v, 0.01) * g ** 0.5) / 0.5, -1, 1) for f, g in ((8, 24), (16, 48), (32, 96))])
                    if abs(sc) < 0.2:
                        continue
                    y = X["fs7"][s, j] * 365 / 7
                    k = (0.25 if y > 0.5 else 0.6 if y > 0.25 else 1.0) if sc > 0 else (0.0 if y < -0.15 else 0.5 if y < 0 else 1.0)
                    if P.get("nofm"):
                        k = 1.0
                    w0[j] = np.clip(sc * k * (0.08 if low else 0.16) / (len(uni) * max(v * 365 ** 0.5, 0.2)) * 2.5, -0.2, 0.2)
                g = np.abs(w0).sum(); w = w0 * (1.5 / g if g > 1.5 else 1); w[np.abs(w) < lo] = 0; band = 0.03
            elif name == "G1":
                av = X["v20"][s] * 365 ** 0.5
                ids = np.where((X["age"][s] >= 60) & (X["q30"][s] >= 2e7) & (X["n14"][s] >= 30) & nost & (av >= 0.15) & (av <= 1.8) & np.isfinite(C[s]))[0]
                ids = ids[np.argsort(-X["q30"][s, ids], kind="stable")][:60]; u = np.zeros(m, bool); u[ids] = True
                sc = X["f14"][s] / X["v20"][s]; se = u & (X["f14"][s] > 0) & (C[s] / C[s - 7] - 1 <= 0.35); le = u & (C[s] / C[s - 14] - 1 >= -0.25)
                k = min(10, se.sum(), le.sum()); S_, L_ = [], []
                if k >= 5:
                    S_ = choose(k, q < 0, se, rank(sc, ids, True), 20); L_ = choose(k, q > 0, le, rank(sc, ids, False), 20, set(S_))
                    if X["f14"][s, S_].mean() - X["f14"][s, L_].mean() < 0.002:
                        S_, L_ = [], []
                for g, sd in ((S_, -1), (L_, 1)):
                    w[g] = sd * fill(1 / X["v20"][s, g], 0.6 * (half if low else 1), max(lo, 0.02), 0.10)
                band = max(lo, 0.02)
            else:
                av = X["v30"][s] * 365 ** 0.5
                ids = np.where((X["age"][s] >= 90) & (X["q30"][s] >= 1e7) & nost & (av >= 0.15) & (av <= 2.0) & np.isfinite(C[s]) & np.isfinite(C[s - 60]) & np.isfinite(C[s - 30]) & np.isfinite(C[s - 5]))[0]
                ids = ids[np.argsort(-X["q30"][s, ids], kind="stable")][:80]; u = np.zeros(m, bool); u[ids] = True
                v = X["v30"][s]; sc = 0.5 * (C[s - 5] / C[s - 60] - 1) / (v * 55 ** 0.5) + 0.5 * (C[s - 5] / C[s - 30] - 1) / (v * 25 ** 0.5)
                R = X["lr"][s - 59:s + 1]; x = R[:, btc] - R[:, btc].mean(); be = np.ones(m)
                for j in ids:
                    y = R[:, j]; ok = np.isfinite(y); be[j] = np.clip((x[ok] * (y[ok] - y[ok].mean())).sum() / (x[ok] ** 2).sum(), 0.5, 2.5)
                be[btc] = 1; r5 = C[s] / C[s - 5] - 1; fv = X["n7"][s] >= 15; f7 = X["fs7"][s]
                le = u & (r5 >= -0.25) & (~fv | (f7 <= 0.007)); se = u & fv & (f7 >= -0.0035) & (r5 <= 0.30); k = min(10, se.sum(), le.sum())
                if k >= 5:
                    L_ = choose(k, q > 0, le, rank(sc, ids, True), 25); S_ = choose(k, q < 0, se, rank(sc, ids, False), 25, set(L_))
                    kk = half if low else 1; wl = fill(1 / v[L_], 0.8, max(lo, 0.03), 0.12); pj = 1 / v[S_]; pj = pj / pj.sum()
                    ts = np.clip((wl @ be[L_]) / (pj @ be[S_]), 0.45, 0.85); w[L_] = wl * kk; w[S_] = -fill(pj, ts, max(lo, 0.02), 0.10) * kk
                band = max(lo, 0.025)
            st["flat"] += not w.any()
            for j in np.where((w != 0) | (q != 0))[0]:
                if not np.isfinite(O[i, j]):
                    continue
                cur = q[j] * O[i, j] / eq
                if w[j] and cur and np.sign(w[j]) == np.sign(cur) and abs(w[j] - cur) < band:
                    if name != "G3":
                        ref[j] = O[i, j]
                    continue
                if w[j] and (name != "G3" or np.sign(cur) != np.sign(w[j])):
                    ref[j] = O[i, j]; sl[j] = np.clip(4 * X["v20s"][s, j], 0.12, 0.25) if name == "G3" else 0
                trade(j, w[j] * eq / O[i, j], O[i, j], cost)
        st["gross"].append(float(np.abs(q) @ p) / eq if eq > 0 else 0)
        for j in np.where(q != 0)[0]:                                            # 장중 손절 → 그날 펀딩은 다 낸 것으로(보수)
            v = q[j] * p[j]; f = P["bar"][i, j] * v
            if P["cb"][i, j] == 0:
                f = 0.0003 * max(v, 0); st["miss"] += 1
            cash -= f; st["fund"] -= f / eq; st["pnl"][j] -= f
            if not np.isfinite(C[i, j]):
                continue
            last[j] = C[i, j]; k = sl[j] if name == "G3" else (0.25 if q[j] > 0 or name == "G1" else 0.30)
            lv = ref[j] * (1 - k if q[j] > 0 else 1 + k)
            if (L[i, j] <= lv) if q[j] > 0 else (H[i, j] >= lv):
                trade(j, 0.0, min(lv, O[i, j]) if q[j] > 0 else max(lv, O[i, j]), 2 * cost); st["stops"] += 1
    return E, st


def stats(E, t0, step):
    k = 24 // step; e = E[::k]; r = e[1:] / e[:-1] - 1; d = (np.arange(len(r)) + t0).astype("datetime64[D]"); mo, yr = d.astype("datetime64[M]"), d.astype("datetime64[Y]")
    ms = np.array([np.prod(1 + r[mo == x]) - 1 for x in np.unique(mo)]); s = lambda x: float(x.mean() / x.std() * 365 ** 0.5) if x.std() > 0 else 0.0
    dd = float((1 - E / np.maximum.accumulate(E)).max()); L = r[d >= np.datetime64("2024-01-01")]
    return {"cagr": round(float((e[-1] / e[0]) ** (365 / len(r)) - 1), 4), "sharpe": round(s(r), 2), "sh24": round(s(L), 2), "dd": round(dd, 3), "winm": round(float((ms > 0).mean()), 3),
            "years": {str(y): round(float(np.prod(1 + r[yr == y]) - 1), 3) for y in np.unique(yr)}}


def daily():
    import breakout_trail_study_2026_12_27 as B
    syms, t0, O, H, L, C, Q, _ = B.panel(True); n = len(C)
    S, Bf, cs, cb = funding(syms, t0 * 24, n, 24); lr = np.full(C.shape, np.nan); sr = lr.copy()
    with np.errstate(all="ignore"):
        lr[1:] = np.log(C[1:] / C[:-1]); sr[1:] = C[1:] / C[:-1] - 1
    c = lambda M, w: np.vstack([np.zeros((w - 1, M.shape[1])), rs(M, w, np.sum)[w - 1:]])
    fin = np.isfinite(C); m28 = np.full(C.shape, np.nan); m28[28:] = C[28:] / C[:-28] - 1; q30m = rs(Q, 30, np.mean)
    x = {"age": np.cumsum(fin, 0), "q30": np.nan_to_num(rs(Q, 30, np.median)), "q60": np.nan_to_num(rs(Q, 60, np.median)), "v20": rs(lr, 20, sd1), "v30": rs(lr, 30, sd1), "v20s": rs(sr, 20, sd1), "lr": lr,
         "f14": c(S, 14), "n14": c(cs, 14), "fs7": c(S, 7), "n7": c(cs, 7), "n30": c(cs, 30), "m28": m28, "liq": np.nan_to_num(q30m), "ok": (c(fin.astype(float), 90) == 90) & (np.nan_to_num(q30m) >= 1e7)}
    for w in (8, 24, 16, 48, 32, 96):
        e = np.full(C.shape, np.nan); cur = np.full(C.shape[1], np.nan); al = 2 / (w + 1)
        for i in range(n):
            cur = np.where(np.isfinite(C[i]), np.where(np.isfinite(cur), cur + al * (C[i] - cur), C[i]), cur); e[i] = cur
        x[f"e{w}"] = e
    return {"syms": syms, "t0": t0, "O": O, "H": H, "L": L, "C": C, "bar": Bf, "cb": cb, "x": x, "step": 24, "end": last_bar(C)}


def hourly():
    f = os.environ["PANEL1H"]; A = np.load(f, mmap_mode="r"); J = json.load(open(f + ".json")); syms, t0 = J["syms"], J["t0"]; O, C, Q = (np.array(A[:, :, k], "f8") for k in (0, 3, 4)); n = len(C)
    bad = set(json.load(open(__import__("basket_ls_study_2026_12_27").KINDS))) | STAB; S, B, cs, cb = funding(syms, t0, n, 1); fin = np.isfinite(C)

    def cum(M, w):
        z = np.vstack([np.zeros((1, M.shape[1])), np.cumsum(M, 0)]); o = np.zeros(M.shape); o[w - 1:] = z[w:] - z[:-w]; return o
    good = np.array([s not in bad for s in syms]); isok = cum(fin.astype(float), 720) == 720; f1 = cum(B, 24)
    x = {"liq": cum(np.nan_to_num(Q), 720) / 30, "ok": isok & good, "ok31": (cum(fin.astype(float), 744) == 744) & good, "f1": f1, "n1": cum(cb, 24), "f7": cum(B, 168)}
    return {"syms": syms, "t0": t0, "O": O, "C": C, "bar": B, "cb": cb, "x": x, "step": 1, "end": last_bar(C)}


def job(a):
    names, h = a; P = hourly() if h else daily(); st = P["step"]; out = {}
    z = min(len(P["C"]), (A1 * 24 if h else A1) - P["t0"]); s = (A2 * 24 if h else A0) - P["t0"]; cut = os.environ.get("CUT")
    if cut:                                                                      # 미래 참조 점검: 뒤 자료를 지우고 같은 앞부분이 나오는지
        z = day(cut) * (24 if h else 1) - P["t0"]
        for k in "OHLC":
            if k in P:
                P[k][z:] = np.nan if os.environ.get("BLANK") else P[k][z:]
    for nm in names:
        fn = run_lots if nm[0] == "C" else run_g; r = {}
        for t, c, d in (("base", 0.001, 0), ("cost2x", 0.002, 0), ("delay1", 0.001, 1)):
            E, K = fn(nm, P, c, d, s, z); r[t] = stats(E, A2 if h else A0, st)
            if t == "base":
                r["end"] = float(E[-1])
                if nm[0] == "C":
                    g = np.array([x[3] for x in K.trades] or [0]); r["info"] = {"n": len(K.trades), "win": round(float((g > 0).mean()), 3), "avg%": round(float(g.mean()) * 100, 2), "avgfund%": round(float(np.mean([x[4] for x in K.trades] or [0])) * 100, 3), "stops": sum(x[5] for x in K.trades), "fund_usd": round(K.fund), "miss": K.miss}
                else:
                    o = np.argsort(-K["pnl"]); yrs = len(E) / 365
                    r["info"] = {"fund/yr": round(K["fund"] / yrs, 4), "turn/yr": round(K["turn"] / yrs, 1), "stops": K["stops"], "reb": K["reb"], "flat": K["flat"], "gross": round(float(np.mean(K["gross"])), 2), "miss": K["miss"], "top3": [(P["syms"][j], round(float(K["pnl"][j]))) for j in o[:3]], "worst3": [(P["syms"][j], round(float(K["pnl"][j]))) for j in o[-3:]]}
        if nm == "G3":
            P["nofm"] = True; r["no_fund_mult"] = stats(run_g(nm, P, 0.001, 0, s, z)[0], A0, st); P["nofm"] = False
        b = r["base"]; y = b["years"]; pos = sum(v > 0 for v in y.values())
        r["pass"] = [pos >= (3 if h else 5), b["sharpe"] >= 0.8, b["sh24"] >= 0.5, b["dd"] <= 0.25, r["cost2x"]["cagr"] > 0, r["delay1"]["cagr"] > 0, b["winm"] >= 0.55]; out[nm] = r
    return out


if __name__ == "__main__":
    want = sys.argv[1:] or ["C1", "G1", "G2", "G3", "C2", "C3"]; jobs = [([w], w in ("C2", "C3")) for w in want]; res = {}
    with cf.ProcessPoolExecutor(3) as ex:
        for o in ex.map(job, jobs):
            res.update(o)
    for k in want:
        r = res[k]; print(f"=== {k} 합격 {sum(r['pass'])}/7 {['O' if p else 'X' for p in r['pass']]}")
        for t, v in r.items():
            if t != "pass":
                print("   ", t, v)
    if not os.environ.get("CUT"):
        json.dump(res, open(os.path.join(HERE, "ai_six_logics_study_2026_12_27.json"), "w"), ensure_ascii=False, indent=1, default=str)
