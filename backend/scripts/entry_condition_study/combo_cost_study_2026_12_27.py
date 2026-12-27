"""로직 묶기 + 비용 낮추기 (2026-12-27 사장님 「나는 이런 결과 보다는 보더 좋은 결과를 만들고 싶어」).

사전등록(돌리기 전 커밋): 좋은 것만 고르면 과거 맞추기라 **지금까지 만든 분산 로직 10개를 전부** 같은 위험으로 묶는다.
  BRK 돌파·추적손절 · T/M/X 바구니 셋 · C1 G1 G2 G3 (2021~) · C2 C3 (자료가 있는 2024~)
  각 로직을 직전 90일 변동성으로 나눠 같은 몫(하루 전까지 값만) → 평균 → 묶음도 직전 90일로 연 15% 변동성에 맞춤, 배수 상한 로직당 3·묶음 3.
주 판정 = ALL · 비용 0.10%. 합격 7개는 ai_six 와 같다. 참고: 비용 0.05%(지정가 체결 가정) · BRK 혼자.
한계: 몫 조정 거래비용·로직끼리 상쇄는 계산 안 함. 이 자료는 이미 본 것이라 통과해도 그림자까지만."""
import concurrent.futures as cf, sys, os, warnings
import numpy as np
warnings.filterwarnings("ignore"); np.seterr(all="ignore"); sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ai_six_logics_study_2026_12_27 as M, basket_ls_study_2026_12_27 as B, breakout_trail_study_2026_12_27 as X
N = M.A1 - M.A0


def job(a):
    k, cost, dl = a; out = {}
    if k == "old":
        syms, t0, O, H, L, C, Q, _ = X.panel(True); S, F, cs, cb = M.funding(syms, t0 * 24, len(C), 24); F = np.where(cb > 0, F, np.nan); s = M.A0 - t0
        out["BRK"] = X.simulate(O, H, L, C, Q, F, s, cost, dl)[0][s:s + N]; W = B.raw_weights(C, Q)
        for n in "TMX":
            out[n] = B.pnl(B.scaled(W[n], O, C, F, cost, dl), O, C, F, cost, dl)[0][s:s + N]
    else:
        h = k in ("C2", "C3"); P = M.hourly() if h else M.daily(); a0 = (M.A2 * 24 if h else M.A0) - P["t0"]; z = min(len(P["C"]), (M.A1 * 24 if h else M.A1) - P["t0"])
        for n in ([k] if h else ["C1", "G1", "G2", "G3"]):
            E, _ = (M.run_lots if n[0] == "C" else M.run_g)(n, P, cost, dl, a0, z); e = E[::24] if h else E; r = np.zeros(N); x = e[1:] / e[:-1] - 1; o = (M.A2 - M.A0) if h else 0; r[o:o + len(x)] = x; out[n] = r
    return a, out


def scale(r, tgt, cap):
    k = np.zeros(len(r))
    for i in range(90, len(r)):
        sd = r[i - 90:i].std() * 365 ** 0.5
        k[i] = min(tgt / sd, cap) if sd > 1e-6 else 0
    return r * k


def combo(R):
    Z = np.array([scale(r, 0.15, 3) for r in R.values()]); on = np.array([[i >= 90 and np.any(r[max(0, i - 90):i]) for i in range(N)] for r in R.values()])
    return scale((Z * on).sum(0) / np.maximum(on.sum(0), 1), 0.15, 3)


if __name__ == "__main__":
    J = [(k, c, d) for c, d in ((0.001, 0), (0.002, 0), (0.001, 1), (0.0005, 0)) for k in ("old", "new", "C2", "C3")]; R = {}
    with cf.ProcessPoolExecutor(5) as ex:
        for (k, c, d), o in ex.map(job, J):
            R.setdefault((c, d), {}).update(o)
    T = {}
    for key, tag in (((0.001, 0), "기본"), ((0.002, 0), "비용2배"), ((0.001, 1), "하루늦게"), ((0.0005, 0), "비용절반")):
        r = combo(R[key]); T[tag] = M.stats(np.cumprod(1 + np.append(0, r)), M.A0, 24); print("ALL", tag, T[tag])
        b = scale(R[key]["BRK"], 0.15, 3); print("   BRK혼자", M.stats(np.cumprod(1 + np.append(0, b)), M.A0, 24))
        print("   각자 연%", {n: round(float(v[v != 0].mean() * 365 * 100), 1) for n, v in R[key].items()})
    A = np.corrcoef([v[M.A2 - M.A0:] for v in R[(0.001, 0)].values()]); print("상관 평균", round(float((A.sum() - len(A)) / (len(A) * (len(A) - 1))), 2)); print(list(R[(0.001, 0)]), np.round(A, 2).tolist())
    b = T["기본"]; print("합격", [sum(v > 0 for v in b["years"].values()) >= 5, b["sharpe"] >= .8, b["sh24"] >= .5, b["dd"] <= .25, T["비용2배"]["cagr"] > 0, T["하루늦게"]["cagr"] > 0, b["winm"] >= .55])
