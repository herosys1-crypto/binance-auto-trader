"""「일반 SHORT 손절 → LONG 뒤집기」(1시간 꺾임 · SHORT 손절 15 익절 20 · LONG 손절 25 익절 100 · 마지막 없음) 깨 보기 (2027-01-01).

고정(돌리기 전 · Claude가 정함). 다섯 가지를 모두 넘어야 가상매매 후보:
 A 비용 왕복 0.6% 로 올려도 두 기간 평균 > 0 이고 24~26 하한 > 0   B 모든 진입을 한 시간 늦춰도 두 기간 평균 > 0
 C 이웃 14칸(한 번에 하나만 바꿈) 중 80% 이상이 두 기간 평균 > 0   D 2024·2025·2026 해마다 평균 > 0
 E 계좌(동시 10자리, 자리마다 자본의 10%, 0.2% 비용) 두 기간 이익이고 낙폭 40% 이하
 참고: LONG 없이 SHORT 만 · LONG 만 · 비용 1%. 주문 없음."""
import os, sys, importlib.util, time
import numpy as np
from concurrent.futures import ProcessPoolExecutor
HERE = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, HERE)
s = open(os.path.join(HERE, "tier_flip_long_study_2027_01_01.py"), encoding="utf-8").read()
def r(a, b, n=1):
    global s
    assert s.count(a) == n, (a, s.count(a)); s = s.replace(a, b)
r("        p = .2", "        p = G['P']"); r("sl = .15 if lx == \"익절30\" else .25", "sl = G['LS']"); r('"익절100": 1.', '"익절100": G["LT"]'); r("MULT[st]", "(G['M'] if st == 0 else MULT[st])", 1)
r("r - .002 + fd", "r - G['C'] + fd", 2); r("w = min(720, n)", "w = min(G['W'], n)"); r("e = o[t + 1]; tp", "t += G['D']\n            if t >= n - 2: break\n            e = o[t + 1]; tp"); r("e = o[i + 1]; b = i + 1;", "i = min(i + G['D'], n - 3); e = o[i + 1]; b = i + 1;")
r("CFG = [", "G = dict(P=.2, LS=.25, LT=1., M=3, C=.002, W=720, D=0)\nCFG = [")
V = importlib.util.module_from_spec(importlib.util.spec_from_loader("tfv", loader=None)); exec(compile(s, "tfv", "exec"), V.__dict__)
B = {}; RUN = {"기본": {}, "비용0.6": dict(C=.006), "비용1.0": dict(C=.01), "1시간 늦게": dict(D=1), "SHORT손절10": dict(S=.10), "SHORT손절12": dict(S=.12), "SHORT손절18": dict(S=.18), "SHORT손절20": dict(S=.20), "SHORT익절15": dict(P=.15), "SHORT익절30": dict(P=.3),
     "LONG손절20": dict(LS=.2), "LONG손절30": dict(LS=.3), "LONG익절70": dict(LT=.7), "LONG익절150": dict(LT=1.5), "배수2.5": dict(M=2.5), "배수4": dict(M=4), "저가20일": dict(W=480), "저가45일": dict(W=1080)}


def job(a):
    j, k = a; g = dict(RUN[k]); V.CFG = [(1, g.pop("S", .15), "익절100", 0)]; V.G = dict(P=.2, LS=.25, LT=1., M=3, C=.002, W=720, D=0, **{}) | g; return k, V.sym(j)


def stat(X):
    q = np.array([sum(l[4] for l in L) * 100 for _, _, L in X]); w = np.array([L[0][1] // 604800 for _, _, L in X]); u, z = np.unique(w, return_inverse=True); A, N = np.bincount(z, q), np.bincount(z); ix = np.random.default_rng(4).integers(0, len(u), (3000, len(u))); return len(q), q.mean(), np.quantile(A[ix].sum(1) / N[ix].sum(1), .1)


def account(T, slots=10):
    eq = pk = 1.; dd = 0.; op = []; skip = 0
    for b, e, x in sorted(T):
        for y in sorted([y for y in op if y[0] <= b]): eq += y[1]; pk = max(pk, eq); dd = max(dd, 1 - eq / pk); op.remove(y)
        if len(op) < slots: op.append((e, x * eq / slots))
        else: skip += 1
    for y in sorted(op): eq += y[1]; pk = max(pk, eq); dd = max(dd, 1 - eq / pk)
    yr = (max(t[1] for t in T) - min(t[0] for t in T)) / 31557600; return f"연 {(max(eq, 1e-9) ** (1 / yr) - 1) * 100:+.1f}% 낙폭 {dd * 100:.0f}% 못 탄 것 {skip}/{len(T)}", eq > 1 and dd <= .4


def main():
    R = {}
    with ProcessPoolExecutor(6) as ex:
        for k, x in ex.map(job, [(j, k) for k in RUN for j in range(len(V.J["syms"]))], chunksize=24): R.setdefault(k, []).extend(x)
    P1, P2 = (1609459200, 1704067200), (1704067200, 1796083200 - 14 * 86400); f = lambda k, p: [x for x in R[k] if p[0] <= x[2][0][1] < p[1]]; Z = {}
    for k in RUN: Z[k] = (stat(f(k, P1)), stat(f(k, P2))); print(f"{k:10s} 21~23 {Z[k][0][0]:4d}번 {Z[k][0][1]:+6.2f} (하한 {Z[k][0][2]:+.2f}) | 24~26 {Z[k][1][0]:4d}번 {Z[k][1][1]:+6.2f} (하한 {Z[k][1][2]:+.2f})")
    pos = lambda k: Z[k][0][1] > 0 and Z[k][1][1] > 0; nb = list(RUN)[4:]
    yr = {y: round(float(np.mean([sum(l[4] for l in x[2]) * 100 for x in R["기본"] if time.gmtime(x[2][0][1]).tm_year == y])), 2) for y in range(2021, 2027)}; print("해마다", yr)
    acc = [account([(l[1], l[2], l[4]) for x in f("기본", p) for l in x[2]]) for p in (P1, P2)]; print("계좌", acc[0][0], "|", acc[1][0])
    for nm, g in (("SHORT만", (0, 1, 2)), ("LONG만", (4,))):
        a = [[(l[1], l[2], l[4]) for x in f("기본", p) for l in x[2] if l[0] in g] for p in (P1, P2)]; print("참고", nm, [f"{len(t)}건 {np.mean([q[2] for q in t])*100:+.2f}% " + account(t)[0] for t in a])
    X = [(l[4], x[1], time.strftime("%y-%m", time.gmtime(l[1]))) for x in f("기본", P2) for l in x[2] if l[0] == 4]; X.sort(reverse=True); print("LONG 24~26 이김", f"{np.mean([a[0] > 0 for a in X])*100:.0f}% 큰 것", [(a[1], f"{a[0]*100:+.0f}%", a[2]) for a in X[:6]], "+100% 찍은 것", sum(a[0] > .9 for a in X))
    res = dict(A=pos("비용0.6") and Z["비용0.6"][1][2] > 0, B=pos("1시간 늦게"), C=f"{sum(map(pos, nb))}/{len(nb)}", D=all(yr[y] > 0 for y in (2024, 2025, 2026)), E=acc[0][1] and acc[1][1]); print(res)


if __name__ == "__main__": main()
