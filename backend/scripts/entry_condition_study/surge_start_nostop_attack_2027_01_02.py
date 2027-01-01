"""급등 초입 LONG · 1배 · 손절 없음 깨 보기 (2027-01-02 사장님 「손절없이」).

사전등록(돌리기 전 고정 · Claude가 정함). 후보 = 30일 최고가를 종가로 처음 넘음 + 4시간 거래대금 5배 + 24시간 +30% + 30일 저가의 3배 미만 + 비트코인 20일 평균 위 → 다음 1시간봉 시가 LONG, 손절 없음, 30일. 익절 50 · 100 둘 다 본다.
 여섯 기준(익절마다 모두 넘어야 통과): ① 비용 0.6% 에서 두 기간 평균>0  ② 1시간 늦게 사도 두 기간 평균>0  ③ 이웃(상승 25·40% · 거래 3·8배 · 비트코인 10·50일 · 기간 20·45일 · 익절 ±20%p) 모두 두 기간 평균>0
   ④ 2021~26 가운데 이익인 해 5개↑  ⑤ 비트코인 조건까지 똑같이 맞춘 무작위 LONG 보다 24~26 에서 90% 하한으로 높음  ⑥ 1배 계좌(10칸 × 10%, 날마다 평가) 두 기간 이익이고 낙폭 40% 이하.
 참고(판정 아님): 기간을 60 · 90 · 180일, 끝까지로 늘리면 · 익절에 닿기 전 얼마나 빠지나. 주문 없음."""
import os, sys
import numpy as np
from concurrent.futures import ProcessPoolExecutor
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import surge_start_confirm_study_2027_01_02 as C
P, J, T0, SP = C.P, C.J, C.T0, C.SP; B0 = dict(rise=.3, vol=5, btc=20, hold=720, tp=.5, late=0, cost=.002, rnd=0)
V = {}
for tp in (.5, 1.):
    b = {**B0, "tp": tp}; q = f"익절{tp*100:.0f}"
    V.update({q: b, q + " 비용3배": {**b, "cost": .006}, q + " 1시간늦게": {**b, "late": 1}, q + " 상승25": {**b, "rise": .25}, q + " 상승40": {**b, "rise": .4}, q + " 거래3": {**b, "vol": 3}, q + " 거래8": {**b, "vol": 8}, q + " BTC10일": {**b, "btc": 10}, q + " BTC50일": {**b, "btc": 50}, q + " 20일": {**b, "hold": 480}, q + " 45일": {**b, "hold": 1080}, q + " 익절-20": {**b, "tp": tp - .2}, q + " 익절+20": {**b, "tp": tp + .2},
              q + " 무작위": {**b, "rnd": 1}, q + " (참고)60일": {**b, "hold": 1440}, q + " (참고)90일": {**b, "hold": 2160}, q + " (참고)180일": {**b, "hold": 4320}, q + " (참고)끝까지": {**b, "hold": 10 ** 6}, q + " (참고)BTC무관": {**b, "btc": 0}})
NV = list(V)


def job(j):
    A = np.load(P, mmap_mode="r"); x = np.asarray(A[:, j], "f8"); f = np.where(np.isfinite(x[:, 3]))[0]
    if len(f) < 768 or j == C.BT: return []
    b = np.asarray(A[:, C.BT, 3], "f8"); a0 = f[0]; x = x[a0:f[-1] + 1]; n = len(x); o, h, l, c, q = x.T; bad = ~np.isfinite(c); c = c[np.maximum.accumulate(np.where(bad, 0, np.arange(n)))]; o, h, l = (np.where(bad, c, z) for z in (o, h, l)); cq = np.r_[0, np.cumsum(np.nan_to_num(q))]
    b = np.nan_to_num(b); cb = np.r_[0, np.cumsum(b)]; i = np.arange(720, n - 3); g = i + a0; bull = {d: (b[g] > (cb[g + 1] - cb[np.maximum(g + 1 - d * 24, 0)]) / (d * 24)) if d else np.ones(len(i), bool) for d in (0, 10, 20, 50)}
    kf, rf = C.fund(J["syms"][j]); cf = np.r_[0, np.cumsum(rf)] if len(kf) else None; h30 = C.roll(h, 720, np.max); hh = np.r_[h30[0], h30[:-1]][i]; base = (c[i] < 3 * C.roll(l, 720, np.min)[i]) & (cq[i + 1] - cq[i - 23] >= 1e7) & ~bad[i] & ~bad[i + 1]
    v = ((cq[i + 1] - cq[i - 3]) / 4) / np.maximum((cq[i - 3] - cq[i - 171]) / 168, 1); r = c[i] / c[i - 24] - 1; out = []
    for m, k in enumerate(NV):
        p = V[k]; w = base & bull[p["btc"]]; w = w & ((i * 2654435761 + j * 40503) % 997 < 8) if p["rnd"] else w & (c[i] > hh) & (v >= p["vol"]) & (r >= p["rise"]); fr = 0
        for e in (i[w] + 1 + p["late"]).tolist():
            if e < fr: continue
            z = min(e + p["hold"], n); H = h[e:z] >= o[e] * (1 + p["tp"]); u = int(np.argmax(H)) if H.any() else z - e - 1; px = o[e] * (1 + p["tp"]) if H.any() else c[z - 1]; y = px / o[e] - 1 - p["cost"]
            if cf is not None: s, t = np.searchsorted(kf, [T0 + a0 + e + 1, T0 + a0 + e + u + 1]); y -= cf[t] - cf[s]
            fr = e + u + 1; out.append((m, j, (T0 + a0 + e) * 3600, (T0 + a0 + fr) * 3600, max(y, -1.) * 100, (l[e:e + u + 1].min() / o[e] - 1) * 100, float(H.any())))
    return out


def acct(X, lo, hi, pan, n=10, w=.1):
    q = sorted(map(tuple, X[:, 1:5]), key=lambda t: t[1]); op = []; eq = cash = 1.; i = 0; cu = []; c0 = {}; took = 0
    def px(j, t): return c0.setdefault(j, np.asarray(pan[:, j, 3], "f8"))[min(t, len(pan) - 1)]
    for d in range(lo // 86400, hi // 86400):
        z = (d + 1) * 86400
        while i < len(q) and q[i][1] < z:
            j, b, e, r = q[i]; i += 1
            if len(op) < n and all(j != p[0] for p in op): k = min(cash, eq * w); cash -= k; took += 1; op.append([j, b, e, r, k, float(pan[int(b // 3600) - T0, int(j), 0]), 1.])
        for p in [p for p in op if p[2] < z]: op.remove(p); cash += p[4] * (1 + p[3] / 100)
        for p in op:
            v = px(int(p[0]), z // 3600 - T0 - 1) / p[5]
            if np.isfinite(v): p[6] = v
        eq = cash + sum(p[4] * p[6] for p in op); cu.append(eq)
    u = np.array(cu); m = np.r_[1, u[29::30]]; dd = 1 - (u / np.maximum.accumulate(np.r_[1, u])[1:]); return f"{took}건 연 {100*(u[-1]**(365/len(u))-1):+.0f}% 낙폭 {dd.max()*100:.0f}% 이긴달 {np.mean(np.diff(m)>0)*100:.0f}% 최악달 {np.min(m[1:]/m[:-1]-1)*100:+.0f}%", u[-1] - 1, dd.max()


def main():
    with ProcessPoolExecutor(6) as ex: R = np.array([y for x in ex.map(job, range(len(J["syms"])), chunksize=4) for y in x], "f8")
    np.save(os.environ["OUTDIR"] + "/nostop.npy", R); R = R[(R[:, 2] >= 1609459200) & (R[:, 2] < 1796083200)]; rng = np.random.default_rng(3); pan = np.load(P, mmap_mode="r"); M = {}
    for m, k in enumerate(NV):
        X = R[R[:, 0] == m]; M[k] = X; s = []
        for g in (X[X[:, 2] < SP], X[X[:, 2] >= SP]): s.append(f"{len(g)}건 {g[:,4].mean():+.1f} 하한{C.boot(g[:,4], g[:,2], rng):+.1f} 이김{np.mean(g[:,4]>0)*100:.0f}% 익절{g[:,6].mean()*100:.0f}% 반토막{np.mean(g[:,5]<=-50)*100:.0f}% −80%↓{np.mean(g[:,5]<=-80)*100:.0f}% 보유{np.median(g[:,3]-g[:,2])/86400:.0f}일")
        print(f"  {k:18s}" + " | ".join(s))
    for q in ("익절50", "익절100"):
        two = lambda k: all(x[:, 4].mean() > 0 for x in (M[k][M[k][:, 2] < SP], M[k][M[k][:, 2] >= SP])); X = M[q]; yr = np.array([int(str(np.datetime64(int(t), "s"))[:4]) for t in X[:, 2]]); Y = {y: (int((yr == y).sum()), round(float(X[yr == y, 4].mean()), 1)) for y in np.unique(yr)}
        b, c = X[X[:, 2] >= SP], M[q + " 무작위"]; c = c[c[:, 2] >= SP]; d = C.boot(b[:, 4], b[:, 2], rng, c[:, 4], c[:, 2]); A = [acct(X[(X[:, 2] >= lo) & (X[:, 2] < hi)], lo, hi, pan) for lo, hi in ((1609459200, SP), (SP, 1796083200))]
        nb = [k for k in NV if k.startswith(q + " ") and any(t in k for t in ("상승", "거래", "일", "익절-", "익절+")) and "참고" not in k and "늦게" not in k]; ok = [two(q + " 비용3배"), two(q + " 1시간늦게"), all(map(two, nb)), sum(v[1] > 0 for v in Y.values()) >= 5, d > 0, all(a[1] > 0 and a[2] <= .4 for a in A)]
        print(f"\n## {q}: {['○' if x else '✗' for x in ok]} → {'통과' if all(ok) else '탈락'}\n   해마다 {({int(k): v for k, v in Y.items()})}\n   무작위(같은 BTC 조건) 24~26 {c[:,4].mean():+.1f}%, 차이 하한 {d:+.1f} · 이웃 실패 {[k for k in nb if not two(k)]}\n   계좌 21~23 {A[0][0]}\n   계좌 24~26 {A[1][0]}")


if __name__ == "__main__": main()
