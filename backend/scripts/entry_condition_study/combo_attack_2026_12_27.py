"""묶음(ALL 7/7 통과)을 깨 보는 시험: C2·C3 를 2021~23 안 본 자료까지 채움 · C3 뺌 · 하나씩 뺌 · 몇 배로 드는지 · 오차 범위."""
import concurrent.futures as cf, os
import numpy as np
import combo_cost_study_2026_12_27 as K
M, B, N = K.M, K.B, K.N; CUT = M.A2 - M.A0


def hist(a):
    n, cost, dl = a; os.environ["PANEL1H"] = os.environ["P20"]; P = M.hourly(); s = M.A0 * 24 - P["t0"]; z = M.A2 * 24 - P["t0"]
    e = M.run_lots(n, P, cost, dl, s, z + 1)[0][::24]; return a, e[1:] / e[:-1] - 1


def st(r):
    return M.stats(np.cumprod(1 + np.append(0, r)), M.A0, 24)


def show(tag, r):
    x = st(r); print(f"{tag:26s} 연{x['cagr']*100:6.1f}% 샤프{x['sharpe']:5.2f} 24뒤{x['sh24']:5.2f} 낙폭{x['dd']*100:5.1f}% 이긴달{x['winm']*100:4.0f}% {x['years']}"); return x


def verdict(b, c2, d1):
    return sum([sum(v > 0 for v in b["years"].values()) >= 5, b["sharpe"] >= .8, b["sh24"] >= .5, b["dd"] <= .25, c2["cagr"] > 0, d1["cagr"] > 0, b["winm"] >= .55])


if __name__ == "__main__":
    os.environ["PANEL1H"] = os.environ["P1"]; KS = ((0.001, 0), (0.002, 0), (0.001, 1)); R = {}
    with cf.ProcessPoolExecutor(6) as ex:
        f1 = [ex.submit(K.job, (k, c, d)) for c, d in KS for k in ("old", "new", "C2", "C3")]; f2 = [ex.submit(hist, (n, c, d)) for c, d in KS for n in ("C2", "C3")]
        for f in f1:
            (k, c, d), o = f.result(); R.setdefault((c, d), {}).update(o)
        for f in f2:
            (n, c, d), r = f.result(); R[(c, d)][n][:len(r[:CUT])] = r[:CUT]
    pick = lambda key, drop=(): {n: v for n, v in R[key].items() if n not in drop}
    for tag, drop in (("ALL (C2·C3 전 기간)", ()), ("C3 뺌", ("C3",)), ("C2·C3 뺌(일봉 8개)", ("C2", "C3"))):
        rr = [K.combo(pick(k, drop)) for k in KS]; x = show(tag, rr[0]); y, w = st(rr[1]), st(rr[2]); print("     비용2배", y["cagr"], y["sharpe"], "하루늦게", w["cagr"], w["sharpe"], "→ 합격", verdict(x, y, w), "/7")
        g = np.random.default_rng(3)
        for lab, r in (("전체", rr[0]), ("2024~", rr[0][CUT:])):
            n = len(r); m = [np.concatenate([r[s:s + 20] for s in g.integers(0, n - 20, n // 20 + 1)])[:n].mean() * 365 for _ in range(3000)]; print("     연평균 90% 범위", lab, np.round(np.percentile(m, [5, 95]) * 100, 1).tolist(), "0 이하 확률", round(float(np.mean(np.array(m) <= 0)), 3))
    base = R[(0.001, 0)]
    for n in base:
        show("하나 뺌: " + n, K.combo(pick((0.001, 0), (n,))))
    mult = {}
    for n, r in base.items():
        k = np.array([min(0.15 / max(r[i - 90:i].std() * 365 ** 0.5, 1e-9), 3) if np.any(r[i - 90:i]) else 0 for i in range(90, N)]); mult[n] = round(float(k.mean()), 2)
    print("로직별 평균 배수", mult)
    Z = np.array([K.scale(r, 0.15, 3) for r in base.values()]); on = np.array([[i >= 90 and np.any(r[max(0, i - 90):i]) for i in range(N)] for r in base.values()]); a = (Z * on).sum(0) / np.maximum(on.sum(0), 1)
    k = [min(0.15 / max(a[i - 90:i].std() * 365 ** 0.5, 1e-9), 3) for i in range(180, N)]; print("묶음 배수 평균", round(float(np.mean(k)), 2), "→ 로직 몫 1/켜진 수", round(float((1 / np.maximum(on.sum(0), 1))[180:].mean()), 3))
