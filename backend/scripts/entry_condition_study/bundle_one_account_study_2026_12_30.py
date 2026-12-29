"""8개 로직 묶음을 「한 계좌 · 하루 한 번 주문」으로 돌리면? (2026-12-30 사장님 「자동매매로 안정적인 수익을 만들수 있게 해줘」).

D-247 의 묶음 성적은 로직마다 따로 산 것으로 계산했다. 여기서는 종목별로 상쇄한 순 목표 비중을 한 계좌가 하루 한 번 맞춘다.
사전등록(돌리기 전 커밋 · 숫자는 Claude가 정함):
  로직 = D-247 의 일봉 8개 그대로(BRK·T·M·X·C1·G1·G2·G3), 몫 = combo_cost_study 와 같은 식(직전 90일 변동성, 연 15%, 배수 상한 3·3).
  체결 = UTC 일봉 시가 한 번 · 장중 손절 없음(로직이 장중에 손절한 벌은 다음 날 시가에 정리된다 = 불리할 수도 있는 실제 방식).
  총 명목 ≤ 자본 2배 · 차이가 max(최소 주문, 자본 0.5%) 이상일 때만 주문 · 최소 주문 5 USDT(BTC 100 · ETH 20 으로 잡음) · 전량 정리는 언제나 가능.
  비용 한 쪽 0.10%(상장폐지 0.20%) · 펀딩 실제 기록, 없으면 LONG 하루 0.03% 냄.
주 판정 = 자본 3,000 USDT. 합격 7개 = 플러스인 해 ≥5/6 · 샤프 ≥0.8 · 2024 이후 샤프 ≥0.5 · 낙폭 ≤25% · 비용 2배 플러스 · 하루 늦어도 플러스 · 이긴 달 ≥55%.
참고(판정 아님): 자본 300·1,000·10,000. 값을 바꿔 다시 고르지 않는다. 이미 본 자료라 통과해도 그림자까지만.
주문·DB·키 없음.
"""
import concurrent.futures as cf, inspect, os, sys, warnings
import numpy as np
warnings.filterwarnings("ignore"); np.seterr(all="ignore"); sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import combo_cost_study_2026_12_27 as K
M, B, X = K.M, K.B, K.X; N = K.N
NAMES = ("BRK", "T", "M", "X", "C1", "G1", "G2", "G3")


def patched(mod, fn, old, new):
    s = inspect.getsource(fn); assert s.count(old) == 1, old
    ns = dict(vars(mod)); exec(s.replace(old, new), ns); return ns[fn.__name__]


def job(k):
    """→ {이름: (일수익 N, 시가 직후 비중 N×종목)}, 종목"""
    out = {}
    if k == "old":
        syms, t0, O, H, L, C, Q, _ = X.panel(True); _, F, _, cb = M.funding(syms, t0 * 24, len(C), 24); F = np.where(cb > 0, F, np.nan); s = M.A0 - t0
        HB = np.zeros(C.shape); f = patched(X, X.simulate, "        # 2) 장중 손절 · 평가\n", "        for (j_, _k), p_ in pos.items():\n            REC[i, j_] += p_['side'] * p_['qty'] * p_['last'] / eq0\n"); f.__globals__["REC"] = HB
        out["BRK"] = (f(O, H, L, C, Q, F, s, 0.001, 0)[0][s:s + N], HB[s:s + N]); W = B.raw_weights(C, Q)
        for n in "TMX":
            r, _, h = B.pnl(B.scaled(W[n], O, C, F, 0.001, 0), O, C, F, 0.001, 0); out[n] = (r[s:s + N], h[s:s + N])
        return syms, out, None
    P = M.daily(); m = len(P["syms"]); a = M.A0 - P["t0"]; z = min(len(P["C"]), M.A1 - P["t0"])
    for n in ([k] if k != "C1" else ["C1"]):
        REC = np.zeros((N, m))
        if n == "C1":
            class L2(M.Lots):
                def carry(s, i):
                    e = s.equity(i)
                    for l in s.lots:
                        REC[i - a, l["j"]] += l["q"] * s.px(i, l["j"]) / e
                    super().carry(i)
            M.Lots = L2; E, _ = M.run_lots(n, P, 0.001, 0, a, z)
        else:
            f = patched(M, M.run_g, '        st["gross"].append(', '        REC[i - a] = q * p / eq\n        st["gross"].append('); f.__globals__["REC"] = REC; E, _ = f(n, P, 0.001, 0, a, z)
        r = np.zeros(N); x = E[1:] / E[:-1] - 1; r[:len(x)] = x; out[n] = (r, REC)
    s = slice(a, a + N)
    return P["syms"], out, ({"O": P["O"][s], "C": P["C"][s], "bar": P["bar"][s], "cb": P["cb"][s]} if k == "C1" else None)


def kof(r, i):
    sd = r[i - 90:i].std() * 365 ** 0.5
    return min(0.15 / sd, 3) if sd > 1e-6 else 0.0


def target(R, H):
    """날마다 순 목표 비중 (i 시가까지 끝난 수익만)."""
    T = np.zeros(H[NAMES[0]].shape); mix = K.combo(R); kk = {n: np.array([kof(R[n], i) if i >= 90 else 0 for i in range(N)]) for n in NAMES}
    Z = np.array([R[n] * kk[n] for n in NAMES]); on = np.array([[i >= 90 and np.any(R[n][max(0, i - 90):i]) for i in range(N)] for n in NAMES]); a = (Z * on).sum(0) / np.maximum(on.sum(0), 1)
    for i in range(180, N):
        c = kof(a, i) / max(on[:, i].sum(), 1)
        for q, n in enumerate(NAMES):
            if on[q, i]:
                T[i] += c * kk[n][i] * H[n][i]
    return T, mix


def account(T, D, syms, cap, cost=0.001, delay=0):
    O, C, bar, cb = D["O"], D["C"], D["bar"], D["cb"]; m = len(syms); lo = np.array([{"BTCUSDT": 100, "ETHUSDT": 20}.get(s, 5) for s in syms], float)
    q = np.zeros(m); last = np.zeros(m); cash = cap; E = np.zeros(N); st = {"orders": 0, "turn": 0.0, "pos": [], "gross": [], "net": [], "fund": 0.0, "skip": 0}
    for i in range(N):
        ok = np.isfinite(O[i]); p = np.where(ok, O[i], last); eq = cash + float(q @ p); E[i] = eq
        if eq <= 0:
            E[i:] = 0; break
        w = T[i - delay] if i >= delay else np.zeros(m); g = np.abs(w).sum(); w = w * (2 / g if g > 2 else 1)
        d = w * eq - q * p; go = ok & (np.abs(d) >= np.maximum(lo, 0.005 * eq)) | ok & (w == 0) & (q != 0); st["skip"] += int((ok & ~go & (w != 0) & (q == 0)).sum())
        dead = ~ok & (q != 0); d = np.where(go, d, 0); d[dead] = -(q * p)[dead]
        cash -= d.sum() + np.abs(d).sum() * cost + np.abs(d[dead]).sum() * cost
        q = np.where(go & (w == 0) | dead, 0, q + np.divide(d, p, out=np.zeros(m), where=p > 0)); v = q * p
        st["orders"] += int((d != 0).sum()); st["turn"] += np.abs(d).sum() / eq; st["pos"].append(int((q != 0).sum())); st["gross"].append(np.abs(v).sum() / eq); st["net"].append(v.sum() / eq)
        f = np.where(cb[i] > 0, bar[i] * v, 0.0003 * np.maximum(v, 0)).sum(); cash -= f; st["fund"] -= f / eq; last = np.where(np.isfinite(C[i]), C[i], last)
    y = (N - 180) / 365
    return E, {"주문/일": round(st["orders"] / (N - 180), 1), "회전/년": round(st["turn"] / y, 1), "종목": round(float(np.mean(st["pos"][180:])), 1), "총노출": round(float(np.mean(st["gross"][180:])), 2), "최대": round(float(np.max(st["gross"][180:])), 2),
               "순노출": round(float(np.mean(st["net"][180:])), 2), "펀딩/년": round(st["fund"] / y, 4), "작아서 못 산/일": round(st["skip"] / (N - 180), 1)}


if __name__ == "__main__":
    R, H, D, ref = {}, {}, None, None
    with cf.ProcessPoolExecutor(5) as ex:
        for syms, o, d in ex.map(job, ("old", "C1", "G1", "G2", "G3")):
            ref = ref or syms; assert syms == ref; D = d or D
            for n, (r, h) in o.items():
                R[n], H[n] = r, np.nan_to_num(h)
    T, mix = target(R, H); print("원래 묶음(따로 계산)", M.stats(np.cumprod(1 + np.append(0, mix)), M.A0, 24))
    np.savez_compressed(os.path.join(os.environ.get("OUTDIR", "."), "bundle_T.npz"), T=T.astype("f4"), mix=mix, syms=np.array(ref), **{k: v for k, v in D.items()})
    res = {}
    for cap in (3000.0, 300.0, 1000.0, 10000.0):
        for tag, c, dl in (("기본", 0.001, 0), ("비용2배", 0.002, 0), ("하루늦게", 0.001, 1)):
            E, inf = account(T, D, ref, cap, c, dl); s = M.stats(E, M.A0, 24); res[(cap, tag)] = s
            if cap == 3000 or tag == "기본":
                print(int(cap), tag, s, inf)
    b = res[(3000.0, "기본")]
    print("합격", [sum(v > 0 for v in b["years"].values()) >= 5, b["sharpe"] >= .8, b["sh24"] >= .5, b["dd"] <= .25, res[(3000.0, "비용2배")]["cagr"] > 0, res[(3000.0, "하루늦게")]["cagr"] > 0, b["winm"] >= .55])
