"""새 최고점 사다리 SHORT 100→300→1200→2400 (2026-12-27 사장님 「당일 급등과 4시간 최고점을 찾아 첫 진입 100usdt로 시작해서 다시 상승해서 최고점이 나오면
300 추가 진입하고 다시 상승해서 최고점이 나오면 1200usdt로 진입 … 첫번째와 두번째가 모두 청산이 되어도 최고점이 아니면 다음단계는 진입하지 않아 … 다음은 최고점에 2400 이 마지막」).

사전등록(결과 보기 전 커밋). 사장님 숫자 = 100/300/1200/2400 · 새 최고점에서만 다음 단계 · 2400 이 마지막. 나머지는 Claude가 정함:
 최고점 확인 = 4시간봉 마감이 음봉이고 직전 종가보다 낮으며, 최근 3봉 고가가 7일 최고(1단계) / 앞 진입 때까지의 최고가보다 높은 새 최고(다음 단계). 다음 1시간봉 시가에 SHORT.
 당일 급등 = 그 고가가 직전 24시간 저가보다 g 이상. 24h 거래대금 1천만 달러↑. 1배(금액 = 명목). 비용 한쪽 0.10% · 실제 펀딩 · 상장폐지 포함 · 한 시간 안에선 손절 먼저.
 포지션이 살아 있으면 평단에 합쳐지고(추가), 손절됐으면 다음 단계가 새 포지션. 손절·익절은 평단 기준 전량. 보유 30일 상한, 빈 채로 10일 새 최고점 없으면 끝. 동시 3종목.
칸 = 급등 g 20·30·50% × 익절 10·20·30% × 손절 10·15·25·50% × 익절 뒤 (끝=1단계부터 다시 / 계속=말 그대로 다음 단계) = 72칸.
고르기 2020-07~2023: 순환 60번 이상, 합 ÷ 최대낙폭이 가장 큰 1칸. 확인 2024~2026-11 한 번: ①합>0 ②낙폭 ≤ 4,000(사다리 전체 금액) ③세 해 중 2해 이상 이익 ④가장 좋은 3번을 빼도 이익 ⑤같은 신호에 매번 1,000 똑같이 넣은 것보다 합÷낙폭이 나음. 모두면 그림자 후보.
72칸 전체의 이익 비율도 같이 적는다(하나만 운 좋게 고른 것인지 보기). 주문·키 없음."""
import concurrent.futures as cf, itertools, json, os, sys
import numpy as np
D = os.path.dirname(os.path.abspath(__file__)); LAD, FLAT = (100, 300, 1200, 2400), (1000,) * 4; FEE = 0.001; NON = {"USDCUSDT", "BUSDUSDT", "TUSDUSDT", "FDUSDUSDT", "USDPUSDT", "DAIUSDT", "EURUSDT"}
GRID = list(itertools.product((.2, .3, .5), (.1, .2, .3), (.1, .15, .25, .5), ("끝", "계속"))); H = lambda s: int(np.datetime64(s, "h").astype(int))


def cycle(o, h, l, c, f, B, i4, tp, sl, win, N):
    """i4 = 신호 4시간봉 번호. 돌려줌 (시작h, 끝h, 손익, 가장 나빴던 평가손익, 간 단계, 손절 수, 마지막 4시간봉)."""
    n = len(c); st = 0; q = av = real = 0.0; worst = 0.0; stops = 0; t = i4 * 4 + 4; t0 = t; last = t; ref = B["h"][i4 - 42:i4 + 1].max(); nw = -1.0; nwi = 0; px = c[t - 1]; go = True; nan = 0
    while t < n:
        if go and np.isfinite(o[t]):
            a = N[st]; av = (q * av + a) / (q + a / o[t]) if q else o[t]; q += a / o[t]; real -= a * FEE; st += 1; last = t; go = False; ref = max(ref, nw); nw = -1.0
        if np.isfinite(c[t]):
            nan = 0; px = c[t]
            if q:
                out = None; S, T = av * (1 + sl), av * (1 - tp)
                if h[t] >= S:
                    out = max(S, o[t]); stops += 1; w = False
                elif l[t] <= T:
                    out = min(T, o[t]); w = True
                elif t - last >= 720:
                    out = c[t]; w = out < av
                real += q * c[t] * f[t]; worst = min(worst, real + q * (av - (out if out else h[t])))
                if out:
                    real += q * (av - out) - q * out * FEE; q = 0.0
                    if st == 4 or (w and win == "끝"):
                        break
        else:
            nan += 1
            if nan >= 72:
                real += q * (av - px) - q * px * FEE; q = 0.0; break
        if t % 4 == 3 and st < 4:
            k = t // 4
            if B["ok"][k]:
                if B["h"][k] > max(ref, nw):
                    nw = B["h"][k]; nwi = k
                if nw > 0 and k - nwi <= 2 and B["rev"][k]:
                    go = True
            if not q and not go and t - max(last, nwi * 4 if nw > 0 else 0) >= 240:
                break
        t += 1
    if q:
        real += q * (av - px) - q * px * FEE
    return t0, min(t, n - 1), real, min(worst, real), st, stops, min(t, n - 1) // 4


def one(a):
    j, s, t0 = a; A = np.load(os.environ["PANEL"], mmap_mode="r"); n = len(A) // 4 * 4; x = np.array(A[:n, j], "f8"); o, h, l, c, v = x.T; fin = np.isfinite(c)
    if s in NON or fin.sum() < 200:
        return []
    f = np.zeros(n); p = os.path.join(D, "cache_funding_full", s + ".json")
    for ms, r in (json.load(open(p)) if os.path.exists(p) else []):
        k = round(ms / 3_600_000) - t0 - 1
        if 0 <= k < n:
            f[k] += r
    g4 = lambda z: z.reshape(-1, 4); ok = fin.reshape(-1, 4).all(1); m = n // 4; B = {"ok": ok, "h": np.where(ok, g4(h).max(1), -1), "l": np.where(ok, g4(l).min(1), 1e18), "c": g4(c)[:, 3], "o": g4(o)[:, 0], "q": np.nan_to_num(g4(v)).sum(1)}
    rev = np.zeros(m, bool); rev[1:] = ok[1:] & ok[:-1] & (B["c"][1:] < B["o"][1:]) & (B["c"][1:] < B["c"][:-1]); B["rev"] = rev; sig = []
    for k in np.where(rev)[0]:
        if k < 42 or not ok[k - 42:k + 1].all():
            continue
        top = B["h"][k - 2:k + 1].max(); pk = k - 2 + int(B["h"][k - 2:k + 1].argmax())
        if top >= B["h"][k - 42:k + 1].max() and B["q"][k - 5:k + 1].sum() >= 1e7:
            sig.append((k, top / B["l"][max(0, pk - 6):pk + 1].min() - 1))
    R = []
    for gi, (g, tp, sl, w) in enumerate(GRID):
        for nm, N in (("L", LAD), ("F", FLAT)):
            free = -1
            for k, sz in sig:
                if sz >= g and k > free:
                    z = cycle(o, h, l, c, f, B, k, tp, sl, w, N); free = z[6]; R.append((gi, nm, j, *z[:6]))
    return R


def book(rows, a, b):
    """동시 3종목 · 시작이 [a,b). 합, 끝난 손익 기준 낙폭(순환 중 최악 평가손실을 그 순간 더해 봄), 순환 목록."""
    act, out = [], []
    for r in sorted((r for r in rows if a <= r[3] < b), key=lambda r: (r[3], r[2])):
        act = [e for e in act if e > r[3]]
        if len(act) < 3:
            act.append(r[4]); out.append(r)
    e = pk = dd = 0.0
    for r in sorted(out, key=lambda r: r[4]):
        dd = max(dd, pk - (e + r[6])); e += r[5]; pk = max(pk, e); dd = max(dd, pk - e)
    return e, dd, out


if __name__ == "__main__":
    J = json.load(open(os.environ["PANEL"] + ".json")); t0 = J["t0"]; by = {}
    with cf.ProcessPoolExecutor(7) as ex:
        for R in ex.map(one, [(j, s, t0) for j, s in enumerate(J["syms"])], chunksize=6):
            for r in R:
                by.setdefault((r[0], r[1]), []).append(r)
    a, m, z = (H(x) - t0 for x in ("2020-07-01", "2024-01-01", "2026-12-01")); T = []
    for gi, G in enumerate(GRID):
        e, d, o = book(by.get((gi, "L"), []), a, m); e2, d2, o2 = book(by.get((gi, "L"), []), m, z); T.append((e / max(d, 1) if len(o) >= 60 else -9, gi, len(o), e, d, len(o2), e2, d2))
    print("72칸 중 이익: 고르는 구간", sum(x[3] > 0 for x in T), "· 확인 구간", sum(x[6] > 0 for x in T))
    print("고르는 구간 상위 6 (확인 구간은 1등만 판정)")
    for x in sorted(T, reverse=True)[:6]:
        print("  급등%.0f%% 익절%.0f%% 손절%.0f%% 익절뒤 %s" % (*(100 * v for v in GRID[x[1]][:3]), GRID[x[1]][3]), "| 고름", x[2], "번 합", round(x[3]), "낙폭", round(x[4]), "| 확인", x[5], "번 합", round(x[6]), "낙폭", round(x[7]))
    for lab, i in (("손절", 2), ("익절", 1), ("급등", 0), ("익절뒤", 3)):
        print(lab, {str(v): (round(np.mean([x[3] for x in T if GRID[x[1]][i] == v])), round(np.mean([x[6] for x in T if GRID[x[1]][i] == v]))) for v in dict.fromkeys(G[i] for G in GRID)}, "(평균 합: 고름, 확인)")
    b = max(T)[1]; yr = lambda h: str(np.datetime64(int(h + t0), "h"))[:4]
    for nm, tag in (("L", "사다리 100/300/1200/2400"), ("F", "똑같이 1000씩")):
        for lab, u, w in (("고름", a, m), ("확인", m, z)):
            e, d, o = book(by[(b, nm)], u, w); p = np.array([r[5] for r in o]); Y = {}; C = {}
            for r in o:
                Y[yr(r[4])] = round(Y.get(yr(r[4]), 0) + r[5]); C.setdefault(r[7], []).append(r[5])
            print(tag, lab, len(o), "번 합", round(e), "낙폭", round(d), "합/낙폭", round(e / d, 2), "이긴 비율", round(float((p > 0).mean()), 2), "최악", round(p.min()), "상위3 빼면", round(e - np.sort(p)[-3:].sum()), Y, "| 간 단계별 (번, 합)", {k: (len(v), round(sum(v))) for k, v in sorted(C.items())})
            if nm == "L" and lab == "확인":
                rng = np.random.default_rng(1); q = [rng.choice(p, len(p)).sum() for _ in range(4000)]; print("   다시뽑기 90%", np.round(np.percentile(q, [5, 95])).tolist()); keep = (e, d, Y, e - np.sort(p)[-3:].sum())
            if nm == "F" and lab == "확인":
                print("합격", [keep[0] > 0, keep[1] <= 4000, sum(v > 0 for k, v in keep[2].items() if k in ("2024", "2025", "2026")) >= 2, keep[3] > 0, keep[0] / keep[1] > e / d])
