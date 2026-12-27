"""짧게 자주·스윙 거래 찾기 (2026-12-27 사장님 「짧게 짧게 자주 거래할수 있는 방법을 스위거래도 좋아 찾아줘」).

사전등록(결과 보기 전 커밋). 1시간봉 2020~2026-11(상장폐지 포함)을 4시간봉으로 묶음. 대상 = 직전 30일 하루 평균 거래대금 상위 60(2천만 달러 이상).
가족 A(시장중립, 자주): 신호 9개 × 보유 5개(4·12·24·72·168시간) = 45칸. 신호 상위 10개 LONG·하위 10개 SHORT(또는 반대), 각 5%, 보유 시간만큼 겹쳐 나눠 교체.
   r4 r24 r72 r168(지난 수익률) · rv(24h 수익률×거래량 증가) · hi(7일 고점과의 거리) · fu(펀딩 3일 합) · vo(7일 변동성) · tk(24h 봉 안 종가 위치 평균)
가족 B(스윙, 방향): 돌파 진입+따라가는 손절(Fix 596 규칙 그대로)을 4h·8h·12h 봉에 = 3칸.
고르기 = 2020-07~2023-12 만: 방향(정/역)도 여기서 정함. 비용 한쪽 0.10% 뒤 샤프 ≥1.0 인 칸 중 신호가 다른 상위 3개까지.
확인 = 2024-01~2026-11 한 번: 샤프 ≥0.8 · 낙폭 ≤25% · 세 해 중 2해 이상 플러스 · 4시간 늦어도 플러스 → 모두 만족하면 그림자 후보.
참고로 비용 0.04%(지정가) 결과도 적되 판정에는 쓰지 않는다. 고른 칸이 없으면 「없음」으로 끝낸다."""
import concurrent.futures as cf, json, os, sys, warnings
import numpy as np
warnings.filterwarnings("ignore"); np.seterr(all="ignore"); sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ai_six_logics_study_2026_12_27 as M
HOLD = (1, 3, 6, 18, 42); H = lambda s: int(np.datetime64(s, "h").astype(int)); YR = 365 * 6


def load(k):
    f = os.environ["PANEL"]; A = np.load(f, mmap_mode="r"); J = json.load(open(f + ".json")); t0 = J["t0"]; n = len(A) // k * k; G = lambda c: np.array(A[:n, :, c], "f8").reshape(-1, k, A.shape[1])
    ff = lambda x: np.where(np.isfinite(x).any(1), np.take_along_axis(x, np.isfinite(x).argmax(1)[:, None], 1)[:, 0], np.nan)
    O, Hi, Lo, C, Q = ff(G(0)), np.nanmax(G(1), 1), np.nanmin(G(2), 1), ff(G(3)[:, ::-1]), np.nansum(G(4), 1); Q[~np.isfinite(C)] = np.nan
    S, B, _, _ = M.funding(J["syms"], t0, len(O), k); return J["syms"], t0, O, Hi, Lo, C, Q, S, B


def csum(x, w):
    z = np.vstack([np.zeros((1, x.shape[1])), np.cumsum(np.nan_to_num(x), 0)]); o = np.full(x.shape, np.nan); o[w - 1:] = z[w:] - z[:-w]; return o


def st(r, k0, per=YR):
    e = np.cumprod(1 + r); t = (np.arange(len(r)) * (8760 // per) + k0).astype("datetime64[h]"); y = t.astype("datetime64[Y]"); mo = t.astype("datetime64[M]")
    d = np.add.reduceat(r, np.arange(0, len(r), per // 365)); s = float(d.mean() / d.std() * 365 ** 0.5) if d.std() > 0 else 0
    return {"연": round(float(r.mean() * per) * 100, 1), "샤프": round(s, 2), "낙폭": round(float((1 - e / np.maximum.accumulate(e)).max()) * 100, 1), "이긴달": round(float(np.mean([r[mo == m].sum() > 0 for m in np.unique(mo)])) * 100),
            "해": {str(a): round(float(r[y == a].sum()) * 100, 1) for a in np.unique(y)}}


def famA(names):
    syms, t0, O, Hi, Lo, C, Q, S, B = load(4); n, m = C.shape; fin = np.isfinite(C); q30 = csum(Q, 180) / 30; age = csum(fin.astype(float), 180)
    el = fin & (age >= 180) & (q30 >= 2e7) & np.array([s not in M.STAB for s in syms]); R = np.full(C.shape, np.nan); R[1:] = C[1:] / C[:-1] - 1
    def ret(k):
        z = np.full(C.shape, np.nan); z[k:] = C[k:] / C[:-k] - 1; return z
    def sig(s):
        if s[0] == "r" and s != "rv":
            return ret({"r4": 1, "r24": 6, "r72": 18, "r168": 42}[s])
        if s == "rv":
            return ret(6) * np.clip(csum(Q, 6) / 1 / q30, 0.2, 5)
        if s == "hi":
            return C / M.rs(np.nan_to_num(Hi), 42, np.max) - 1
        if s == "fu":
            return csum(S, 18)
        if s == "vo":
            return M.rs(R, 42, np.std)
        return csum((C - Lo) / np.maximum(Hi - Lo, 1e-12), 6)
    nx = np.vstack([O[1:], C[-1:]]); nx = np.where(np.isfinite(nx), nx, C); ro = np.nan_to_num(nx / O - 1); out = {}
    for s in names:
        X = sig(s); X = np.where(el, X, np.nan); W = np.zeros((n, m), "f4")
        for i in range(180, n):
            ids = np.where(np.isfinite(X[i]))[0]
            if len(ids) < 30:
                continue
            ids = ids[np.argsort(-q30[i, ids], kind="stable")[:60]]; o = ids[np.argsort(-X[i, ids], kind="stable")]; W[i, o[:10]] = 0.05; W[i, o[-10:]] = -0.05
        for h in HOLD:
            cs = np.vstack([np.zeros((h, m)), np.cumsum(W, 0)]); K = (cs[h:] - cs[:-h]) / h
            for dl in (0, 1):
                P = np.zeros((n, m)); P[1 + dl:] = K[:n - 1 - dl]; P = np.where(np.isfinite(O), P, 0); out[(s, h, dl)] = ((P * ro).sum(1), np.abs(np.diff(P, axis=0, prepend=0)).sum(1), (P * B).sum(1))
    return t0, out


def famB(k):
    import breakout_trail_study_2026_12_27 as X
    syms, t0, O, Hi, Lo, C, Q, S, F = load(k); s = (H("2020-07-01") - t0) // k; z = {}
    for c, d in ((0.001, 0), (0.001, 1), (0.0004, 0)):
        r, _, _, tr = X.simulate(O, Hi, Lo, C, Q * (24 // k), F, s, c, d); z[(c, d)] = (r, len(tr), float(np.mean([t[1] - t[0] for t in tr])) * k / 24, float(np.mean([t[4] > 0 for t in tr])))
    return k, t0, z


if __name__ == "__main__":
    with cf.ProcessPoolExecutor(6) as ex:
        fb = [ex.submit(famB, k) for k in (4, 8, 12)]; fa = [ex.submit(famA, g) for g in (["r4", "r24", "r72"], ["r168", "rv", "tk"], ["hi", "fu", "vo"])]; A = {}
        for f in fa:
            t0, o = f.result(); A.update(o)
        Bf = [f.result() for f in fb]
    cell = lambda s, h, g, c, dl=0: (lambda x: g * x[0] - x[1] * c - g * x[2])(A[(s, h, dl)]); a, m, z = ((H(x) - t0) // 4 for x in ("2020-07-01", "2024-01-01", "2026-12-01")); rows = []
    print("가족 A · 고르는 구간 2020-07~2023-12 (비용 전 거래액 1회당 bp = 본전 비용)")
    for s in ("r4", "r24", "r72", "r168", "rv", "hi", "fu", "vo", "tk"):
        l = []
        for h in HOLD:
            x = A[(s, h, 0)]; gr = (x[0] - x[2])[a:m]; g = 1 if gr.sum() > 0 else -1; be = abs(gr.sum()) / x[1][a:m].sum() * 1e4; v = st(cell(s, h, g, 0.001)[a:m], t0 + a * 4); rows.append((v["샤프"], s, h, g)); l.append(f"{h*4:3d}h {'정' if g>0 else '역'} 본전{be:5.1f}bp 샤프{v['샤프']:5.2f}(지정가 {st(cell(s,h,g,0.0004)[a:m],0)['샤프']:5.2f})")
        print(f"  {s:4s}", " | ".join(l))
    B2 = {}
    for k, t, z0 in Bf:
        i, j, e = ((H(x) - t) // k for x in ("2020-07-01", "2024-01-01", "2026-12-01")); r = z0[(0.001, 0)]; v = st(r[0][i:j], t + i * k, 8760 // k); rows.append((v["샤프"], f"B{k}h", 0, 0)); B2[f"B{k}h"] = (k, t, i, j, e, z0); print(f"  스윙 돌파 {k}h봉: 거래 {r[1]} · 평균 보유 {r[2]:.1f}일 · 승률 {r[3]:.2f} · {v}")
    pick, seen = [], set()
    for sh, s, h, g in sorted(rows, reverse=True):
        if sh >= 1.0 and s not in seen and len(pick) < 3:
            pick.append((sh, s, h, g)); seen.add(s)
    print("고른 칸", pick or "없음"); print("확인 구간 2024-01~2026-11 (한 번)")
    for sh, s, h, g in pick:
        if s[0] == "B":
            k, t, i, j, e, z0 = B2[s]; per = 8760 // k; v, d, l = (st(z0[c][0][j:e], t + j * k, per) for c in ((0.001, 0), (0.001, 1), (0.0004, 0)))
        else:
            v, d, l = (st(cell(s, h, g, c, dl)[m:z], t0 + m * 4) for c, dl in ((0.001, 0), (0.001, 1), (0.0004, 0)))
        ok = [v["샤프"] >= 0.8, v["낙폭"] <= 25, sum(x > 0 for x in v["해"].values()) >= 2, d["연"] > 0]; print("  ", s, h * 4, "h", "정" if g >= 0 else "역", v, "| 늦게", d["연"], "| 지정가", l["연"], l["샤프"], "| 합격", ok)
    json.dump([list(map(str, x)) for x in rows], open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "swing_scan_study_2026_12_27.json"), "w"))
