"""사장님 12/15 「다른 llm 모두에게도 같이 분석을 요청하고 일정한 패턴이 있는 부분을 찾아서 로직으로 만들어줘 power차트도 같이」 — 연구 전용(주문 없음).
GPT·Gemini·Claude 가 BTW·POWER 표만 보고 따로 낸 규칙 + 공통점으로 리드가 **결과를 보기 전에** 정한 합의 규칙(K). 2023-01~2026-12 · 상장폐지 코인 포함.
진입 = 4시간봉 마감 뒤 다음 1시간봉 시가 · 손절 먼저 · 왕복 0.2%(+밀림 별도) · 1배 · 펀딩비 뺌. 손절 폭은 2~50% 로 자름."""
import sys, pickle
from numpy.lib.stride_tricks import sliding_window_view as W
from flow_swing_study_2026_12_15 import *
R_ = lambda n, s, when, sl, tp, trail, days: dict(name=n, side=s, when=when, sl=sl, tp=tp, trail=trail, days=days)
SURGE = ["hi(h,120)/lo(l,180) >= 2", "lo(l,60) < hi(h,120)*0.7", "lo(l,12) > lo(l,60)"]
RULES = [
 R_("K1 합의: 급등·조정·저점↑·밴드수축·돌파", "L", SURGE + ["prev(bw,1) < hi(bw,120)*0.5", "c > prev(hi(h,18),1)", "vr >= 1.5"], ".15", ".30", None, 30),
 R_("K2 = K1 + 일봉 20선 위·상승", "L", SURGE + ["prev(bw,1) < hi(bw,120)*0.5", "c > prev(hi(h,18),1)", "vr >= 1.5", "D_c > D_mb", "D_mb > prev(D_mb,18)"], ".15", ".30", None, 30),
 R_("K3 = K1 을 길게(추적 25%)", "L", SURGE + ["prev(bw,1) < hi(bw,120)*0.5", "c > prev(hi(h,18),1)", "vr >= 1.5"], ".15", None, .25, 60),
 R_("K4 합의 숏: 급등 뒤 첫 붕괴", "S", ["hi(h,36)/lo(l,180) >= 2", "c < hi(h,36)*0.75", "c < mb", "c < prev(lo(l,6),1)", "hist < 0"], ".15", ".20", None, 5),
 R_("GPT1 압축 뒤 상승 시작", "L", ["prev(bw,1) < prev(bw,24)*0.8", "c > prev(hi(h,18),1)", "vr > 1.5", "bw > prev(bw,1)", "c > mb"], ".15", ".4", None, 10),
 R_("GPT2 급등 뒤 조정 숏", "S", ["hi(h,36)/lo(l,72) > 1.5", "since_hi(36) >= 2", "since_hi(36) <= 18", "c < prev(lo(l,6),1)", "c < ma7", "hist < prev(hist,1)"], ".15", ".25", None, 5),
 R_("GPT3 급등 조정 반등", "L", ["hi(h,72)/lo(l,120) > 1.5", "lo(l,24) < hi(h,72)*0.75", "since_hi(72) > since_lo(24)", "avg(v,6) < prev(avg(v,12),24)", "c > prev(hi(h,6),1)", "hist > prev(hist,1)"], ".2", ".4", None, 10),
 R_("GPT4 높아진 저점 재가속", "L", ["hi(h,120)/lo(l,180) > 1.5", "lo(l,12) > prev(lo(l,12),12)", "prev(lo(l,12),12) < hi(h,120)*0.8", "bw < prev(bw,18)", "c > prev(hi(h,6),1)", "c > mb"], ".2", None, .25, 30),
 R_("GPT5 장기 추세 재돌파", "L", ["D_mb > prev(D_mb,18)", "D_c > D_mb", "hi(h,120)/lo(l,180) > 1.5", "prev(bw,1) < prev(hi(bw,72),1)*0.7", "c > prev(hi(h,24),1)", "vr > 1.2"], ".2", None, .3, 60),
 # Gemini 는 mb·ma7·v 를 표의 % 열로 읽었다 → 뜻대로 옮김
 R_("GEM1 바닥 탈출 랠리", "L", ["vr > 3", "c > prev(hi(h,48),1)", "obvup == 1", "tpup == 1", "c > mb*1.05"], "(c-lo(l,18))/c", ".3", None, 10),
 R_("GEM2 깊은 조정 뒤 재가속", "L", ["hi(h,30) > lo(l,30)*1.5", "lo(rsi6,12) < 30", "c > ma7", "hist > prev(hist,1)"], ".1", ".25", None, 5),
 R_("GEM3 과열 고점 꺾임 숏", "S", ["hi(h,18) > lo(l,18)*1.4", "since_hi(18) > 1", "since_hi(18) < 6", "c < ma7*0.98", "rsi6 < 55"], "(hi(h,12)-c)/c", ".15", None, 3),
 R_("GEM4 일봉 폭발 스윙", "L", ["D_vr > 4", "D_c > D_mb*1.2", "D_rsi14 > 65", "vr > 2", "c > ma7"], ".15", None, .1, 20),
 R_("GEM5 반등 실패 숏", "S", ["hi(h,30) > c*1.3", "c < mb", "prev(c,1) > prev(ma7,1)", "c < ma7", "hist < 0"], ".1", ".2", None, 4),
 R_("CLA1 마른 조정 재가속", "L", ["hi(h,120)/lo(l,180) >= 2.5", "lo(l,60) < hi(h,120)*0.7", "lo(l,60) > lo(l,180)*1.3", "lo(vr,18) < 0.4", "lo(l,12) > lo(l,60)", "c >= hi(c,30)", "vr >= 2"], ".15", None, .2, 10),
 R_("CLA2 수렴 돌파 추세", "L", ["hi(h,180)/lo(l,180) >= 2", "D_c > D_mb", "D_mb > prev(D_mb,18)", "bw < hi(bw,90)*0.35", "c >= hi(c,18)", "obvup == 1"], "1.02-lo(l,18)/c", None, .3, 45),
 R_("CLA3 재가속 뒤 2차 눌림", "L", ["hi(vr,48) >= 2", "lo(vr,6) < 0.5", "c < hi(h,36)*0.9", "lo(l,12) > lo(l,60)", "c > ma7"], "1.01-lo(l,12)/c", None, .15, 10),
 R_("CLA4 신고가 윗꼬리 숏", "S", ["hi(h,18)/lo(l,90) >= 1.5", "h >= hi(h,18)", "(h-c)/(h-l+1e-12) >= 0.6", "vr >= 2"], ".15", ".2", None, 3),
 R_("CLA5 급등 뒤 첫 붕괴 숏", "S", ["hi(h,24)/lo(l,180) >= 2.5", "c < hi(h,24)*0.75", "c < mb", "hist < 0", "D_c > D_mb"], ".12", ".18", None, 4)]
def load_all():
    S = {}
    for d in ("cache_1h_vision", "cache_1h_old", "cache_1h_all"):
        for f in os.listdir(d):
            for x in json.load(open(f"{d}/{f}")): S.setdefault(f[:-5], {})[int(x[0])] = x[1:6]
    out = {}
    for s, r in S.items():
        if len(r) < 24 * 45 or not s.endswith("USDT"): continue
        t = np.array(sorted(r)); v = np.array([r[x] for x in t], float); ok = (v[:, :4] > 0).all(1); t, v = t[ok], v[ok]
        cut = [0] + [int(i) + 1 for i in np.where((np.diff(t) != H) | (np.abs(v[1:, 0] / v[:-1, 3] - 1) > .5))[0]] + [len(t)]
        for a, b in zip(cut, cut[1:]):
            if b - a >= 24 * 45: out[f"{s}#{a}" if a else s] = (t[a:b], v[a:b])
    return out
def env(t, v):
    T, Q = agg(t, v, 4); F = feats(T, Q); TD, QD = agg(t, v, 24); G = feats(TD, QD); n = len(T)
    def rl(x, k, f):
        x = np.asarray(x, float); o = np.full(len(x), np.nan)
        if len(x) >= k: o[k - 1:] = f(W(x, k), -1)
        return o
    def vr(Q):
        w = Q[:, 4] * Q[:, 3]; o = np.full(len(w), np.nan); m = sma(w, 20); o[1:] = w[1:] / np.maximum(m[:-1], 1e-12); return w, o
    w, r = vr(Q); _, dr = vr(QD); i = ((T + 4 * H - TD[0]) // DAY - 1).astype(int); g = lambda x: np.where(i >= 0, np.asarray(x, float)[np.clip(i, 0, len(TD) - 1)], np.nan)
    sh = lambda f: lambda k: (k - 1) - rl(F["h"] if f is np.argmax else F["l"], k, f)
    e = dict(c=F["c"], o=F["o"], h=F["h"], l=F["l"], v=w, vr=r, rsi6=F["r6"], rsi14=F["r14"], hist=100 * F["hist"] / F["c"], mb=F["mb"], ma7=F["ma7"], up=F["up"], bw=200 * (F["up"] - F["mb"]) / F["mb"], obvup=F["obv"].astype(int), tpup=F["cci"].astype(int),
             hi=lambda x, k: rl(x, k, np.max), lo=lambda x, k: rl(x, k, np.min), avg=lambda x, k: rl(x, k, np.mean), prev=lambda x, k: np.concatenate([np.full(min(k, n), np.nan), np.asarray(x, float)[:max(0, n - k)]]), since_hi=sh(np.argmax), since_lo=sh(np.argmin),
             D_c=g(G["c"]), D_mb=g(G["mb"]), D_rsi14=g(G["r14"]), D_vr=g(dr))
    return T, e
def run(t, v, q, side, sl, tp, trail, days):
    if q >= len(t): return None
    e = v[q, 0]; end = min(len(t), q + days * 24); h, l, c, o = v[q:end, 1], v[q:end, 2], v[q:end, 3], v[q:end, 0]; big = 10 ** 9
    S = e * (1 - side * sl); z = (l <= S) if side > 0 else (h >= S); a = int(np.argmax(z)) if z.any() else big; b, px = big, None
    if tp: TP = e * (1 + side * tp); z = (h >= TP) if side > 0 else (l <= TP); b, px = (int(np.argmax(z)), TP) if z.any() else (big, None)
    if trail:
        pk = np.maximum.accumulate(np.concatenate([[e], h[:-1]])) if side > 0 else np.minimum.accumulate(np.concatenate([[e], l[:-1]])); L = pk * (1 - side * trail); z = ((l <= L) & (L > S)) if side > 0 else ((h >= L) & (L < S))
        if z.any() and int(np.argmax(z)) < b: b = int(np.argmax(z)); px = min(L[b], o[b]) if side > 0 else max(L[b], o[b])
    if a <= b and a < big: k, p = a, (min(o[a], S) if side > 0 else max(o[a], S))
    elif b < big: k, p = b, px
    else: k, p = len(c) - 1, c[-1]
    return 100 * (side * (p / e - 1) - COST), q + k
def signals(E, r):
    T, e = E; ok = np.ones(len(T), bool); ns = {"__builtins__": {}}
    for x in r["when"]: ok &= np.nan_to_num(eval(x, ns, e), nan=0).astype(bool)
    return np.where(ok & ~np.concatenate([[True], ok[:-1]]))[0], np.broadcast_to(eval(r["sl"], ns, e), len(T))
def trades(U, r, sl=None, tp=0, trail=0, days=None):
    side = 1 if r["side"] == "L" else -1; out = []
    for s, (t, v, E) in U.items():
        J, SL = signals(E, r); free = -1
        for j in J:
            q = int((E[0][j] + 4 * H - t[0]) // H)
            if q <= free: continue
            z = run(t, v, q, side, sl or float(np.clip(SL[j], .02, .5)), float(r["tp"]) if tp == 0 and r["tp"] else (tp or None), r["trail"] if trail == 0 else trail, days or r["days"])
            if z: out.append((int(t[q]), int(t[z[1]]), s.split("#")[0], z[0], "", q)); free = z[1]
    return sorted(out)
def control(U, v, r, m=2, seed=9):
    """같은 시각 · 최근 30일 고저 2배↑ 무작위 종목 · 같은 청산(손절은 15% 고정)"""
    R = random.Random(seed); ks = list(U); out = []; side = 1 if r["side"] == "L" else -1
    for T, *_ in (v if len(v) <= 1500 else R.sample(v, 1500)):
        g = 0
        for _ in range(80):
            t, w, _e = U[R.choice(ks)]; q = int((T - t[0]) // H)
            if q < 720 or q >= len(t) or w[q - 720:q, 1].max() / w[q - 720:q, 2].min() < 2: continue
            out.append((T, T, "", run(t, w, q, side, .15, float(r["tp"]) if r["tp"] else None, r["trail"], r["days"])[0], "", q)); g += 1
            if g == m: break
    return out
Y = lambda v: {y: [x[3] for x in v if D.fromtimestamp(x[0] / 1000, Z.utc).year == y] for y in (2023, 2024, 2025, 2026)}
def boot(v):
    m = {}
    for x in v: m.setdefault(D.fromtimestamp(x[0] / 1000, Z.utc).strftime("%y%m"), []).append(x[3])
    ks = list(m); R = random.Random(5); b = sorted(np.mean(sum((m[R.choice(ks)] for _ in ks), [])) for _ in range(1000)) if ks else [0] * 1000
    return b[50], b[949], 100 * np.mean(np.array(b) <= 0), sum(np.mean(q) > 0 for q in m.values()), len(m)
def show(U, r, v=None, ctl=True):
    v = trades(U, r) if v is None else v; p = np.array([x[3] for x in v])
    if len(p) < 20: print(f"  {r['name']} 표본 {len(p)}"); return v
    b = boot(v); k = max(1, len(p) // 50); c = np.mean([x[3] for x in control(U, v, r)]) if ctl else 0; y = Y(v); mn = min(np.mean(q) for q in y.values() if len(q) >= 10)
    print(f"{'★' if b[0] > 0 and mn > 0 else '○' if p.mean() > max(0, c) else ' '} {r['side']} {r['name']}: {len(p)}건 승{100*(p>0).mean():.0f}% 건당{p.mean():+.2f} 상위2%뺌{np.sort(p)[:-k].mean():+.2f} 밀림0.5%{p.mean()-1:+.2f} 무작위{c:+.2f} | " + " ".join(f"{a}:{np.mean(q):+.1f}({len(q)})" for a, q in y.items() if q) + f" | 90%[{b[0]:+.1f},{b[1]:+.1f}] +달{b[3]}/{b[4]}", flush=True); return v
def universe():
    p = os.environ["TEMP"] + "/surgeU.pkl"
    if os.path.exists(p): return pickle.load(open(p, "rb"))
    U = {s: (t, v) for s, (t, v) in load_all().items()}; pickle.dump(U, open(p, "wb")); return U
def ready():
    U = {}
    for s, (t, v) in universe().items():
        E = env(t, v)
        if len(E[0]) >= 200: U[s] = (t, v, E)
    return U
if __name__ == "__main__":
    U = ready(); now = {f[:-5] for f in os.listdir("cache_1h_all")}; names = {s.split("#")[0] for s in U}; print("종목", len(names), "지금 없는 코인", len(names - now), "구간", len(U))
    for r in RULES: show(U, r)
