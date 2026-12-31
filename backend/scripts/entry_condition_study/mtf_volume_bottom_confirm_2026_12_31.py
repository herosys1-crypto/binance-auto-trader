"""「4시간 급락 저점 + 15분봉 거래량 3배 저점 뒤 되돌림 LONG」(D) 확인 — 앞 시험에서 뽑히지 않은 나머지 자리만 (2026-12-31).

사전등록(돌리기 전 고정 · Claude가 정함): 규칙·비용은 mtf_4h_15m_study 의 D 그대로. 주 판정 = 익절 2배, 참고 = 3배·48시간.
 통과 = 안 쓴 자리의 2021~23 과 2024~26 이 **둘 다** ① 평균 > 0 ② 같은 자리의 무작위 진입보다 좋음 + 합쳐서 ③ 월 묶음 90% 하한 > 0 ④ 좋은 3개월 빼도 이익 ⑤ 진입·청산에 0.1%씩 더 불리해도(합 0.2%) 이익.
주문 없음 · 연구 전용. 실행: events | fetch | run"""
import concurrent.futures as cf, json, os, sys
import numpy as np
import mtf_4h_15m_study_2026_12_31 as M
A = os.path.join(M.OUT, "mtf_ev.json"); B = os.path.join(M.OUT, "mtf_ev2.json")


def events():
    import random
    old = {tuple(e) for e in json.load(open(A))}; perm = np.random.default_rng
    class Id:                                                              # 뽑지 않고 전부 — 앞에서 쓴 것만 뺀다
        def permutation(self, n): return np.arange(n)
    M.np.random.default_rng = lambda *a: Id(); s = open(M.__file__, encoding="utf-8").read(); g = dict(M.__dict__, EV=B); src = s[s.index("def events():"):s.index("def get(a):")].replace("[:800]", "")
    exec(src, g); g["events"](); M.np.random.default_rng = perm
    E = [e for e in json.load(open(B)) if e[1] == 1 and tuple(e) not in old]; json.dump(E, open(B, "w")); print("안 쓴 LONG 자리", len(E))


def run():
    E = json.load(open(B)); R = []
    with cf.ProcessPoolExecutor(6) as ex:
        for x in ex.map(M.job, E, chunksize=60): R += [y for y in x if y[0] in "DR"]
    rng = np.random.default_rng(1)
    for tp in (2, 3, 0):
        w = [x for x in R if x[0] == "D" and x[2] == tp]; y, r = np.array([x[3] for x in w]), np.array([x[4] for x in w]); q = np.array([[x[3], x[4]] for x in R if x[0] == "R" and x[2] == tp]); out = []
        for a, b in ((0, M.S1), (M.S1, 9e9)): k = (y >= a) & (y < b); m = (q[:, 0] >= a) & (q[:, 0] < b); out.append((k.sum(), r[k].mean(), (r[k] > 0).mean(), q[m, 1].mean()))
        u, z = np.unique(y // 2629800, return_inverse=True); C, N = np.bincount(z, r), np.bincount(z); ix = rng.integers(0, len(u), (4000, len(u))); lo = np.quantile(C[ix].sum(1) / N[ix].sum(1), .05); kp = ~np.isin(z, np.argsort(-C)[:3]); yr = {v: round(r[(y >= s) & (y < s + 31557600)].mean() * 100, 2) for v, s in zip(range(2021, 2027), range(1609459200, 1609459200 + 6 * 31557600, 31557600))}
        ok = [out[0][1] > 0 and out[1][1] > 0, all(o[1] > o[3] for o in out), lo > 0, r[kp].mean() > 0, r.mean() > .002]
        print(f"익절{tp}: " + " | ".join(f"{n} {o[0]}건 승률 {o[2]*100:.0f}% {o[1]*100:+.2f}% (무작위 {o[3]*100:+.2f}%)" for n, o in zip(("21~23", "24~26"), out)) + f" | 합 {r.mean()*100:+.2f}% 하한 {lo*100:+.2f} 3개월빼면 {r[kp].mean()*100:+.2f} 이길때 {r[r>0].mean()*100:+.1f} 질때 {r[r<=0].mean()*100:+.1f} 최악 {r.min()*100:.0f} 해 {yr} {[int(v) for v in ok]}{' 통과' if all(ok) else ''}")


if __name__ == "__main__":
    M.EV = B
    {"events": events, "fetch": M.fetch, "run": run}[sys.argv[1]]()
