"""1배·손절 없음 — 여러 해 일봉(상장폐지 포함)으로 강세장 확인. 펀딩비 제외(사장님). 일봉 대용 신호: 정밀 4H 신호와 같지 않다."""
import collections, datetime as D, glob, json, os, random
DAY = 86400000; HERE = os.path.dirname(os.path.abspath(__file__)); yr = lambda t: D.datetime.fromtimestamp(t / 1000, D.UTC).year
R = {}; bad = 0
for p in glob.glob(os.path.join(HERE, "cache_daily_vision/*.json")):
    o = []
    for r in json.load(open(p)):
        try:
            t = int(r[0]); t = t // 1000 if t > 10**14 else t; v = [t] + [float(x) for x in r[1:5]]
            if min(v[1:]) > 0: o.append(v)
        except (ValueError, TypeError): bad += 1
    o = sorted({x[0]: x for x in o}.values())
    if len(o) >= 60: R[os.path.basename(p).replace("_1d.json", "")] = o
last = max(v[-1][0] for v in R.values()); print("종목", len(R), "버린 행", bad, "기간", yr(min(v[0][0] for v in R.values())), D.datetime.fromtimestamp(last/1000, D.UTC).date(), "중간에 끝난 종목", sum(v[-1][0] < last - 10 * DAY for v in R.values()))
def sig(v, side):
    out = []; q = -99
    for i in range(15, len(v) - 1):
        if any(v[k][0] - v[k-1][0] != DAY or not .34 < v[k][1] / v[k-1][4] < 2 for k in range(i - 8, i + 1)) or i - q < 7: continue
        c = [x[4] for x in v]
        if side == "SHORT": ok = max(c[i-1] / c[i-3], c[i-2] / c[i-4]) >= 1.5 and v[i][4] < v[i][1] and c[i] < c[i-1] and max(x[2] for x in v[i-2:i+1]) >= max(x[2] for x in v[i-14:i-2])
        else: ok = min(c[i-1] / c[i-3], c[i-2] / c[i-4]) <= .70 and v[i][4] > v[i][1] and c[i] > c[i-1]
        if ok: out.append(i + 1); q = i
    return out
def sim(v, q, side, tp, liq, tmax):
    e = v[q][1]; sg = -1 if side == "SHORT" else 1; mae = 0
    for n, (t, o, h, l, c) in enumerate(v[q:]):
        b = h / e - 1 if sg < 0 else 1 - l / e; mae = max(mae, b)
        if sg < 0 and b >= liq: return -1000 * max(1, liq + .05), "청산", n + 1, mae
        if (l <= e * (1 - tp) if sg < 0 else h >= e * (1 + tp)): return 1000 * tp - 2, "익절", n + 1, mae
        if tmax and n + 1 >= tmax: return 1000 * sg * (c / e - 1) - 2, "기간", n + 1, mae
    return 1000 * sg * (c / e - 1) - 2, "OPEN", n + 1, mae
def show(nm, E, side, tp=.2, liq=.95, tmax=None):
    z = [(yr(R[s][q][0]), *sim(R[s], q, side, tp, liq, tmax)) for s, q in E]; n = len(z); hd = sorted(x[3] for x in z); Y = collections.defaultdict(list)
    for x in z: Y[x[0]].append(x[1])
    print(f"{nm:30s} n{n:5d} 이익 {100*sum(x[1]>0 for x in z)/n:5.1f}% 건당{sum(x[1] for x in z)/n:+7.1f} 청산 {100*sum(x[2]=='청산' for x in z)/n:4.1f}% 열림 {100*sum(x[2]=='OPEN' for x in z)/n:4.1f}% 보유 중앙{hd[n//2]} 90%{hd[int(n*.9)]} 최장{hd[-1]}일 | " + " ".join(f"{y}:{len(p)}/{sum(p)/len(p):+.0f}" for y, p in sorted(Y.items())))
if __name__ == "__main__":
    for side in ("SHORT", "LONG"):
        E = [(s, q) for s, v in R.items() for q in sig(v, side)]; r = random.Random(4); X = [(s, r.randrange(15, len(R[s]) - 30)) for s, _ in E for _ in range(3)]
        print("\n##", side, "급등 뒤 첫 음봉" if side == "SHORT" else "급락 뒤 첫 양봉", len(E))
        for tp in (.08, .125, .20, .30, .50): show(f"익절 {tp*100:.1f}%", E, side, tp)
        for tm in (14, 30, 60, 90): show(f"익절 20% · {tm}일", E, side, .2, tmax=tm)
        if side == "SHORT":
            for k in (2, 3): show(f"익절 20% · 증거금 {k}배", E, side, .2, k - .05)
        show("대조 무작위 시각 20%", X, side)
