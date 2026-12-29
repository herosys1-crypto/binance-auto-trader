"""🧺 Fix 603 분산 묶음 — 일봉 로직 8개의 목표 비중 계산 (2026-12-30 사장님 「응, 8개 로직 묶음 실매매용으로 개발하고 시험해줘」).

주문·DB·네트워크·시계 없음. 일봉과 펀딩만 받아 「오늘 시가에 들고 있어야 할 종목별 순비중(자본 대비 · + LONG / − SHORT)」을 낸다.
원본 = scripts/entry_condition_study/ 의 basket_ls · breakout_trail · ai_six · combo_cost · bundle_one_account (D-247 · D-256). 식·숫자를 하나도 바꾸지 않았고
tests/test_fix603_bundle_logics.py 가 같은 자료에서 두 코드의 답이 같은지 비교한다. 숫자는 모두 Claude가 정함 — 결과를 보고 고치지 않는다.
  BRK 돌파+추적손절 · T 추세 · M 상대강도 · X 복권 회피 · C1 28일 강도 5+5 · G1 펀딩 캐리 · G2 베타중립 모멘텀 · G3 메이저 추세
상태를 저장하지 않는다: 최근 WINDOW 일을 매번 처음부터 다시 돌려 같은 자료면 늘 같은 답을 낸다. 장중 손절도 일봉으로 되짚어 다음 날 시가에 반영된다.

자료 모양 P: syms · t0(첫 행의 날 번호) · O H L C Q(날 × 종목 · 없으면 NaN · 마지막 행 = 오늘, 시가만 있음) · sig cs bar cb(펀딩 합·건수) · end(마지막으로 거래된 행)
"""
from __future__ import annotations

import numpy as np

DAY = 86_400_000
WINDOW = 499                 # 거래소에서 무게 2 로 받는 최대 일봉 수 (Claude가 정함)
START = 130                  # 이 행부터 로직을 돌린다 (상장 130일 조건·120일 수익률에 필요한 앞부분)
MIN_ROWS = START + 70 + 90 + 90 + 1      # 바구니 변동성(200행부터) + 로직 몫 90일 + 묶음 몫 90일
NAMES = ("BRK", "T", "M", "X", "C1", "G1", "G2", "G3")
STABLE = frozenset({"USDCUSDT", "BUSDUSDT", "TUSDUSDT", "FDUSDUSDT", "USDPUSDT", "BTCDOMUSDT", "DEFIUSDT", "FOOTBALLUSDT", "BLUEBIRDUSDT", "BTCSTUSDT", "DAIUSDT", "EURUSDT"})
COST = 0.001
G2_EPOCH = 18631             # 2021-01-04 (월) — 격주 재조정 기준일
G3_EPOCH = 18628             # 2021-01-01


# ───────────── 자료 → 표
def panel(bars: dict[str, list], funding: dict[str, list], today: int) -> dict:
    """bars = {종목: [[여는 시각 ms, 시, 고, 저, 종, 거래대금], …]} (오늘 봉은 시가만 쓴다) · funding = {종목: (시각 h 배열, 비율 배열)} · today = 오늘 0시 ms."""
    syms = sorted(bars)
    d1 = today // DAY
    t0 = d1 - WINDOW + 1
    n, m = WINDOW, len(syms)
    A = {k: np.full((n, m), np.nan) for k in "OHLCQ"}
    for j, s in enumerate(syms):
        for b in bars[s]:
            i = int(b[0]) // DAY - t0
            if 0 <= i < n:
                A["O"][i, j] = float(b[1])
                if i < n - 1:
                    A["H"][i, j], A["L"][i, j], A["C"][i, j], A["Q"][i, j] = (float(x) for x in b[2:6])
    sig, bar, cs, cb = (np.zeros((n, m)) for _ in range(4))
    for j, s in enumerate(syms):
        if s not in funding:
            continue
        h, r = np.asarray(funding[s][0], dtype=np.int64) - t0 * 24, np.asarray(funding[s][1], dtype=float)
        for M, K, i in ((sig, cs, h // 24), (bar, cb, (h - 1) // 24)):
            ok = (i >= 0) & (i < n - 1)                             # 오늘 것은 쓰지 않는다
            np.add.at(M[:, j], i[ok], r[ok])
            np.add.at(K[:, j], i[ok], 1)
    P = {"syms": syms, "t0": t0, **A, "sig": sig, "bar": bar, "cs": cs, "cb": cb}
    P["end"] = last_row(A["O"], A["C"])
    return P


def last_row(O, C):
    """종목마다 마지막으로 거래된 행 — 오늘 시가가 있으면 오늘."""
    ok = np.isfinite(C)
    end = np.where(ok.any(0), len(C) - 1 - ok[::-1].argmax(0), -1)
    return np.where(np.isfinite(O[-1]), len(C) - 1, end)


# ───────────── 굴림 계산
def roll(a, w, f):
    o = np.full(a.shape, np.nan)
    if len(a) >= w:
        with np.errstate(all="ignore"):
            o[w - 1:] = f(np.lib.stride_tricks.sliding_window_view(a, w, axis=0), axis=-1)
    return o


def _sd1(v, axis):
    return np.std(v, axis=axis, ddof=1)


def _back(M, w):
    o = np.zeros(M.shape)
    if len(M) >= w:
        o[w - 1:] = roll(M, w, np.sum)[w - 1:]
    return o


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


def features(P) -> dict:
    C, Q, sig, cs = P["C"], P["Q"], P["sig"], P["cs"]
    fin = np.isfinite(C)
    lr, sr, m28 = (np.full(C.shape, np.nan) for _ in range(3))
    with np.errstate(all="ignore"):
        lr[1:], sr[1:], m28[28:] = np.log(C[1:] / C[:-1]), C[1:] / C[:-1] - 1, C[28:] / C[:-28] - 1
    q30m = np.nan_to_num(roll(Q, 30, np.mean))
    x = {"age": np.cumsum(fin, 0), "q30": np.nan_to_num(roll(Q, 30, np.median)), "q60": np.nan_to_num(roll(Q, 60, np.median)), "v20": roll(lr, 20, _sd1), "v30": roll(lr, 30, _sd1),
         "v20s": roll(sr, 20, _sd1), "lr": lr, "f14": _back(sig, 14), "n14": _back(cs, 14), "fs7": _back(sig, 7), "n7": _back(cs, 7), "n30": _back(cs, 30), "m28": m28, "liq": q30m,
         "ok": (_back(fin.astype(float), 90) == 90) & (q30m >= 1e7)}
    for w in (8, 24, 16, 48, 32, 96):
        e, cur, al = np.full(C.shape, np.nan), np.full(C.shape[1], np.nan), 2 / (w + 1)
        for i in range(len(C)):
            cur = np.where(fin[i], np.where(np.isfinite(cur), cur + al * (C[i] - cur), C[i]), cur)
            e[i] = cur
        x[f"e{w}"] = e
    return x


# ───────────── 바구니 셋 (T·M·X)
def _rank01(x):
    r = np.full(len(x), np.nan)
    ok = np.where(np.isfinite(x))[0]
    r[ok[np.argsort(x[ok], kind="stable")]] = np.arange(len(ok)) / max(len(ok) - 1, 1)
    return r


def basket_weights(C, Q) -> dict:
    n, m = C.shape
    R = np.full_like(C, np.nan)
    R[1:] = C[1:] / C[:-1] - 1
    vol, liq, mx, age = roll(R, 30, np.std), roll(Q, 30, np.median), roll(R, 28, np.max), np.cumsum(np.isfinite(C), axis=0)

    def mom(k):
        z = np.full_like(C, np.nan)
        z[k:] = C[k:] / C[:-k] - 1
        return z
    m14, m20, m28, m60, m120 = (mom(k) for k in (14, 20, 28, 60, 120))
    W = {k: np.zeros((n, m)) for k in "TMX"}
    for i in range(130, n):
        ok = np.isfinite(C[i]) & np.isfinite(vol[i]) & (vol[i] > 0.003) & (age[i] >= 130) & (liq[i] >= 1e7) & np.isfinite(m120[i]) & np.isfinite(m60[i]) & np.isfinite(m20[i])
        ids = np.where(ok)[0]
        if len(ids) < 15:
            continue
        ids = ids[np.argsort(-liq[i, ids], kind="stable")]
        a = ids[:30]
        s = (np.sign(m20[i, a]) + np.sign(m60[i, a]) + np.sign(m120[i, a])) / 3
        W["T"][i, a] = s / vol[i, a] / np.sum(1 / vol[i, a])
        b = ids[:60]
        k = max(3, int(round(len(b) * 0.2)))
        for name, sc in (("M", _rank01(m14[i, b]) + _rank01(m28[i, b])), ("X", -(_rank01(mx[i, b]) + _rank01(vol[i, b])))):
            o = np.argsort(sc, kind="stable")
            for side, g in ((1, b[o[-k:]]), (-1, b[o[:k]])):
                iv = 1 / vol[i, g]
                W[name][i, g] += side * iv / iv.sum() / 2
    for name in "MX":                                       # 7일에 나눠 교체
        c = np.cumsum(W[name], axis=0)
        W[name][7:] = (c[7:] - c[:-7]) / 7
    return W


def basket_run(W, P, cost):
    """전날 비중을 오늘 시가에 든다 → (하루 수익, 든 비중)."""
    O, C = P["O"], P["C"]
    F = np.where(P["cb"] > 0, P["bar"], np.nan)
    nxt = np.full_like(O, np.nan)
    nxt[:-1] = O[1:]
    ret = np.nan_to_num(np.where(np.isfinite(nxt), nxt, C) / O - 1)
    H = np.zeros(O.shape)
    H[1:] = W[:-1]
    H = np.where(np.isfinite(O), H, 0)
    turn = np.abs(np.diff(H, axis=0, prepend=np.zeros((1, O.shape[1]))))
    fund = np.where(np.isfinite(F), H * np.nan_to_num(F), np.maximum(H, 0) * 0.0003)
    return (H * ret - turn * cost - fund).sum(1), H


def basket_scaled(W, P):
    r0, _ = basket_run(W, P, 0.0)
    k = np.zeros(len(r0))
    for i in range(200, len(r0)):
        sd = r0[i - 60:i].std() * np.sqrt(365)
        k[i] = 0.15 / sd if sd > 0 else 0
    g = np.abs(W).sum(1)
    return W * np.minimum(k, np.where(g > 0, 2.0 / np.maximum(g, 1e-9), 0))[:, None]


# ───────────── BRK 돌파 + 따라가는 손절
def run_brk(P, cost=COST):
    O, Hi, Lo, C, Q = (P[k] for k in "OHLCQ")
    F = np.where(P["cb"] > 0, P["bar"], np.nan)
    n, m = C.shape
    pc = np.vstack([np.full((1, m), np.nan), C[:-1]])
    atr = roll(np.maximum(Hi - Lo, np.maximum(np.abs(Hi - pc), np.abs(Lo - pc))), 20, np.mean)
    liq, sma, age = roll(Q, 30, np.median), roll(C, 100, np.mean), np.cumsum(np.isfinite(C), axis=0)
    hh, ll = {k: roll(C, k, np.max) for k in (20, 55)}, {k: roll(C, k, np.min) for k in (20, 55)}
    eq, pos, pend, ret, REC = 1.0, {}, {}, np.zeros(n), np.zeros((n, m))
    for i in range(START - 5, n):
        eq0, day = eq, 0.0
        for key, (side, dist) in pend.items():                      # 1) 시가 진입
            j = key[0]
            if key in pos or not np.isfinite(O[i, j]) or sum(p["side"] == side for p in pos.values()) >= 16:
                continue
            q = min(0.0025 / dist, 0.10) * eq0
            if sum(p["qty"] * p["last"] for p in pos.values()) + q > 2.0 * eq0:
                continue
            px = O[i, j]
            pos[key] = {"side": side, "qty": q / px, "last": px, "best": px, "stop": px * (1 - side * dist)}
            day -= q * cost
        pend = {}
        for (j, _k), p in pos.items():
            REC[i, j] += p["side"] * p["qty"] * p["last"] / eq0
        for key in list(pos):                                       # 2) 장중 손절 · 평가
            p, j = pos[key], key[0]
            s, dead = p["side"], not np.isfinite(O[i, j])
            if dead:
                out = p["last"]
            else:
                hit = Lo[i, j] <= p["stop"] if s > 0 else Hi[i, j] >= p["stop"]
                gap = O[i, j] <= p["stop"] if s > 0 else O[i, j] >= p["stop"]
                out = (O[i, j] if gap else p["stop"]) if hit else None
            mark = out if out is not None else C[i, j]
            x = s * p["qty"] * (mark - p["last"])
            if not dead:
                x -= p["qty"] * p["last"] * (s * F[i, j] if np.isfinite(F[i, j]) else (0.0003 if s > 0 else 0.0))
            if out is not None:
                x -= p["qty"] * mark * cost * 2
            day += x
            p["last"] = mark
            if out is not None:
                del pos[key]
            elif np.isfinite(atr[i, j]):
                p["best"] = max(p["best"], C[i, j]) if s > 0 else min(p["best"], C[i, j])
                t = p["best"] - s * 3.0 * atr[i, j]
                p["stop"] = max(p["stop"], t) if s > 0 else min(p["stop"], t)
        eq = eq0 + day
        ret[i] = eq / eq0 - 1
        ok = np.isfinite(C[i]) & np.isfinite(atr[i]) & np.isfinite(sma[i]) & (age[i] >= 130) & (liq[i] >= 1e7)      # 3) 마감 뒤 신호 → 다음 시가
        ids = np.where(ok)[0]
        for j in ids[np.argsort(-liq[i, ids], kind="stable")][:30]:
            for k in (20, 55):
                dist = 3.0 * atr[i, j] / C[i, j]
                if (j, k) in pos or not 0.01 < dist < 0.9:
                    continue
                if C[i, j] > hh[k][i - 1, j] and C[i, j] > sma[i, j]:
                    pend[(j, k)] = (1, dist)
                elif C[i, j] < ll[k][i - 1, j] and C[i, j] < sma[i, j]:
                    pend[(j, k)] = (-1, dist)
    return ret, REC


# ───────────── C1 28일 상대 강도 5+5 (주간)
def run_c1(P, X, cost=COST):
    O, C, bar, cb, end, t0 = P["O"], P["C"], P["bar"], P["cb"], P["end"], P["t0"]
    n, m = C.shape
    isb = np.arange(m) != P["syms"].index("BTCUSDT")
    cash, lots, last, ban = 5000.0, [], np.full(m, np.nan), {}
    E, REC = np.full(n, 5000.0), np.zeros((n, m))

    def equity():
        return cash + sum(l["q"] * last[l["j"]] for l in lots)

    def close(l, stop=False):
        nonlocal cash
        v = l["q"] * last[l["j"]]
        cash += v - abs(v) * cost * (2 if stop else 1)
        lots.remove(l)
    for i in range(START, n):
        last = np.where(np.isfinite(O[i]), O[i], last)
        for l in list(lots):
            if i > end[l["j"]]:
                close(l, True)
        eq = equity()
        E[i] = eq
        g = sum(abs(l["q"] * last[l["j"]]) for l in lots)
        if eq > 0 and g > 2 * eq:
            k = 1.8 * eq / g
            for l in lots:
                v = l["q"] * last[l["j"]]
                cash += (1 - k) * v - (1 - k) * abs(v) * cost
                l["q"] *= k
        s = i - 1
        for l in list(lots):
            c = C[s, l["j"]] if np.isfinite(C[s, l["j"]]) else last[l["j"]]
            if (c / l["e"] - 1) * np.sign(l["q"]) <= -0.15:
                ban[(l["j"], np.sign(l["q"]))] = i + 7
                close(l, True)
            elif i - l["i"] >= 28:
                close(l)
        if (t0 + i) % 7 == 4:                                       # 1970-01-05 = 월요일(4)
            ids = np.where(X["ok"][s] & isb & np.isfinite(X["m28"][s]))[0]
            ids = ids[np.argsort(-X["liq"][s, ids], kind="stable")][:40]
            if len(ids) >= 20:
                o = ids[np.argsort(-X["m28"][s, ids], kind="stable")]
                pick = [(int(j), 1) for j in o[:5]] + [(int(j), -1) for j in o[::-1][:5]]
                for l in list(lots):
                    if (l["j"], int(np.sign(l["q"]))) not in pick:
                        close(l)
                have, eq = {(l["j"], int(np.sign(l["q"]))) for l in lots}, equity()
                for j, sd in pick:
                    p, notional = O[i, j], 0.08 * eq
                    if (j, sd) not in have and ban.get((j, sd), 0) <= i and np.isfinite(p) and notional >= 5:
                        cash -= sd * notional + notional * cost
                        lots.append({"j": j, "q": sd * notional / p, "e": p, "i": i})
        e = equity()
        for l in lots:
            REC[i, l["j"]] += l["q"] * last[l["j"]] / e
        for l in lots:                                              # 그날 펀딩
            v = l["q"] * last[l["j"]]
            cash -= bar[i, l["j"]] * v if cb[i, l["j"]] else 0.0003 * max(v, 0)
        last = np.where(np.isfinite(C[i]), C[i], last)
    return _rets(E), REC


# ───────────── G1·G2·G3 목표 비중
def run_g(name, P, X, cost=COST):
    O, H, L, C, bar, cb, end, t0, syms = P["O"], P["H"], P["L"], P["C"], P["bar"], P["cb"], P["end"], P["t0"], P["syms"]
    n, m = C.shape
    q, ref, sl, last = (np.zeros(m) for _ in range(4))
    cash, hwm, low, uni = 5000.0, 5000.0, False, None
    E, REC = np.full(n, 5000.0), np.zeros((n, m))
    nost, btc = np.array([s not in STABLE for s in syms]), syms.index("BTCUSDT")
    dn, up = {"G1": (0.90, 0.95), "G2": (0.88, 0.94), "G3": (0.85, 0.93)}[name]

    def trade(j, tgt, p, c):
        nonlocal cash
        v = (tgt - q[j]) * p
        cash -= v + abs(v) * c
        q[j] = tgt

    def rank(x, ids, rev):
        o = ids[np.argsort(-x[ids] if rev else x[ids], kind="stable")]
        r = np.full(m, 10 ** 6)
        r[o] = np.arange(1, len(o) + 1)
        return r

    def choose(k, held, elig, r, buf, bad=()):
        s = sorted([j for j in np.where(held & elig)[0] if r[j] <= buf and j not in bad], key=lambda j: r[j])[:k]
        for j in sorted(np.where(elig & ~held)[0], key=lambda j: r[j]):
            if len(s) >= k:
                break
            if j not in bad:
                s.append(int(j))
        return [int(j) for j in s]
    for i in range(START, n):
        p = np.where(np.isfinite(O[i]), O[i], last)
        for j in np.where((q != 0) & (i > end))[0]:
            trade(j, 0.0, last[j], 2 * cost)
        eq = cash + float(q @ p)
        E[i], hwm, s, T = eq, max(hwm, eq), i - 1, t0 + i
        reb = {"G1": T % 7 == 4, "G2": (T - G2_EPOCH) % 14 == 0, "G3": (T - G3_EPOCH) % 3 == 0}[name]
        if name == "G3" and (uni is None or str(np.datetime64(T, "D")).endswith("-01")):
            ids = np.where((X["age"][s] >= 120) & (X["q60"][s] >= 5e7) & (X["n30"][s] >= 60) & nost & np.isfinite(C[s]))[0]
            uni = ids[np.argsort(-X["q60"][s, ids], kind="stable")][:15]
        if reb and eq > 0:
            low = eq <= dn * hwm or (low and eq < up * hwm)
            w, lo, cut = np.zeros(m), 5 / eq, 0.5 if low else 1
            if name == "G3":
                for j in uni:
                    v = X["v20s"][s, j]
                    if not np.isfinite(v) or not np.isfinite(C[s, j]):
                        continue
                    sc = np.mean([np.clip((X[f"e{f}"][s, j] - X[f"e{g}"][s, j]) / (C[s, j] * max(v, 0.01) * g ** 0.5) / 0.5, -1, 1) for f, g in ((8, 24), (16, 48), (32, 96))])
                    if abs(sc) < 0.2:
                        continue
                    y = X["fs7"][s, j] * 365 / 7
                    k = (0.25 if y > 0.5 else 0.6 if y > 0.25 else 1.0) if sc > 0 else (0.0 if y < -0.15 else 0.5 if y < 0 else 1.0)
                    w[j] = np.clip(sc * k * (0.08 if low else 0.16) / (len(uni) * max(v * 365 ** 0.5, 0.2)) * 2.5, -0.2, 0.2)
                g = np.abs(w).sum()
                w = w * (1.5 / g if g > 1.5 else 1)
                w[np.abs(w) < lo] = 0
                band = 0.03
            elif name == "G1":
                av = X["v20"][s] * 365 ** 0.5
                ids = np.where((X["age"][s] >= 60) & (X["q30"][s] >= 2e7) & (X["n14"][s] >= 30) & nost & (av >= 0.15) & (av <= 1.8) & np.isfinite(C[s]))[0]
                ids = ids[np.argsort(-X["q30"][s, ids], kind="stable")][:60]
                u = np.zeros(m, bool)
                u[ids] = True
                sc = X["f14"][s] / X["v20"][s]
                se, le = u & (X["f14"][s] > 0) & (C[s] / C[s - 7] - 1 <= 0.35), u & (C[s] / C[s - 14] - 1 >= -0.25)
                k = min(10, se.sum(), le.sum())
                S_, L_ = [], []
                if k >= 5:
                    S_ = choose(k, q < 0, se, rank(sc, ids, True), 20)
                    L_ = choose(k, q > 0, le, rank(sc, ids, False), 20, set(S_))
                    if X["f14"][s, S_].mean() - X["f14"][s, L_].mean() < 0.002:
                        S_, L_ = [], []
                for g, sd in ((S_, -1), (L_, 1)):
                    w[g] = sd * fill(1 / X["v20"][s, g], 0.6 * cut, max(lo, 0.02), 0.10)
                band = max(lo, 0.02)
            else:
                v = X["v30"][s]
                av = v * 365 ** 0.5
                ids = np.where((X["age"][s] >= 90) & (X["q30"][s] >= 1e7) & nost & (av >= 0.15) & (av <= 2.0) & np.isfinite(C[s]) & np.isfinite(C[s - 60]) & np.isfinite(C[s - 30]) & np.isfinite(C[s - 5]))[0]
                ids = ids[np.argsort(-X["q30"][s, ids], kind="stable")][:80]
                u = np.zeros(m, bool)
                u[ids] = True
                sc = 0.5 * (C[s - 5] / C[s - 60] - 1) / (v * 55 ** 0.5) + 0.5 * (C[s - 5] / C[s - 30] - 1) / (v * 25 ** 0.5)
                R = X["lr"][s - 59:s + 1]
                x, be = R[:, btc] - R[:, btc].mean(), np.ones(m)
                for j in ids:
                    ok = np.isfinite(R[:, j])
                    be[j] = np.clip((x[ok] * (R[ok, j] - R[ok, j].mean())).sum() / (x[ok] ** 2).sum(), 0.5, 2.5)
                be[btc] = 1
                r5, fv, f7 = C[s] / C[s - 5] - 1, X["n7"][s] >= 15, X["fs7"][s]
                le, se = u & (r5 >= -0.25) & (~fv | (f7 <= 0.007)), u & fv & (f7 >= -0.0035) & (r5 <= 0.30)
                k = min(10, se.sum(), le.sum())
                if k >= 5:
                    L_ = choose(k, q > 0, le, rank(sc, ids, True), 25)
                    S_ = choose(k, q < 0, se, rank(sc, ids, False), 25, set(L_))
                    wl, pj = fill(1 / v[L_], 0.8, max(lo, 0.03), 0.12), 1 / v[S_]
                    pj = pj / pj.sum()
                    ts = np.clip((wl @ be[L_]) / (pj @ be[S_]), 0.45, 0.85)
                    w[L_], w[S_] = wl * cut, -fill(pj, ts, max(lo, 0.02), 0.10) * cut
                band = max(lo, 0.025)
            for j in np.where((w != 0) | (q != 0))[0]:
                if not np.isfinite(O[i, j]):
                    continue
                cur = q[j] * O[i, j] / eq
                if w[j] and cur and np.sign(w[j]) == np.sign(cur) and abs(w[j] - cur) < band:
                    if name != "G3":
                        ref[j] = O[i, j]
                    continue
                if w[j] and (name != "G3" or np.sign(cur) != np.sign(w[j])):
                    ref[j] = O[i, j]
                    sl[j] = np.clip(4 * X["v20s"][s, j], 0.12, 0.25) if name == "G3" else 0
                trade(j, w[j] * eq / O[i, j], O[i, j], cost)
        REC[i] = q * p / eq
        for j in np.where(q != 0)[0]:                               # 장중 손절 → 그날 펀딩은 다 낸 것으로(보수)
            v = q[j] * p[j]
            cash -= bar[i, j] * v if cb[i, j] else 0.0003 * max(v, 0)
            if not np.isfinite(C[i, j]):
                continue
            last[j] = C[i, j]
            k = sl[j] if name == "G3" else (0.25 if q[j] > 0 or name == "G1" else 0.30)
            lv = ref[j] * (1 - k if q[j] > 0 else 1 + k)
            if (L[i, j] <= lv) if q[j] > 0 else (H[i, j] >= lv):
                trade(j, 0.0, min(lv, O[i, j]) if q[j] > 0 else max(lv, O[i, j]), 2 * cost)
    return _rets(E), REC


def _rets(E):
    r = np.zeros(len(E))
    r[:-1] = E[1:] / E[:-1] - 1
    return r


# ───────────── 묶기
def _mult(r, i):
    sd = r[i - 90:i].std() * 365 ** 0.5
    return min(0.15 / sd, 3) if sd > 1e-6 else 0.0


def run_all(P) -> dict:
    """{로직: (하루 수익, 시가 직후 비중)}."""
    with np.errstate(all="ignore"):
        X = features(P)
        W = basket_weights(P["C"], P["Q"])
        out = {"BRK": run_brk(P), **{k: basket_run(basket_scaled(W[k], P), P, COST) for k in "TMX"}, "C1": run_c1(P, X), **{k: run_g(k, P, X) for k in ("G1", "G2", "G3")}}
    return {k: (np.nan_to_num(r), np.nan_to_num(h)) for k, (r, h) in out.items()}


def combine(R: dict):
    """마지막 행(오늘 시가)의 순 목표 비중 — 어제까지 끝난 수익만 쓴다. (비중, 로직별 몫)."""
    n, m = next(iter(R.values()))[1].shape
    if n < MIN_ROWS:
        raise ValueError(f"일봉이 {n}행 — 최소 {MIN_ROWS}행 필요")
    i = n - 1
    names = list(R)
    k = {q: np.array([_mult(R[q][0], d) if d >= 90 else 0.0 for d in range(n)]) for q in names}
    on = {q: np.array([d >= 90 and bool(np.any(R[q][0][max(0, d - 90):d])) for d in range(n)]) for q in names}
    cnt = np.maximum(sum(on[q].astype(int) for q in names), 1)
    mix = sum(R[q][0] * k[q] * on[q] for q in names) / cnt
    c = _mult(mix, i) / cnt[i]
    share = {q: float(c * k[q][i] * on[q][i]) for q in names}
    return sum(share[q] * R[q][1][i] for q in names), share


def targets(P) -> tuple[dict[str, float], dict]:
    """오늘 시가에 들고 있어야 할 {종목: 순비중} 과 설명."""
    if "BTCUSDT" not in P["syms"] or not np.isfinite(P["O"][-1, P["syms"].index("BTCUSDT")]):
        raise ValueError("BTCUSDT 자료 없음")
    R = run_all(P)
    w, share = combine(R)
    if not np.all(np.isfinite(w)):
        raise ValueError("비중에 숫자가 아닌 값")
    i = len(P["O"]) - 1
    return ({s: float(w[j]) for j, s in enumerate(P["syms"]) if w[j] != 0 and np.isfinite(P["O"][i, j])},
            {"share": {k: round(v, 3) for k, v in share.items()}, "gross": round(float(np.abs(w).sum()), 3), "net": round(float(w.sum()), 3)})
