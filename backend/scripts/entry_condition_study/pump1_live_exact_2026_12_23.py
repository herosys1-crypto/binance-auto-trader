"""1번(급등 정점 4H SHORT) — 실주문 방식 「그대로」 재현 + 개선안 비교 (2026-12-23 사장님 「분석하고 개선해서 실 자동매매를 할수 있는 개선해줘」).
왜: 12/22 연구(pump1_entry_exit_size)는 손절 30%·갈래 하나였는데 실주문은 ① 바로 신호 +7% = 손절 25%·확장 없음 ② 지표 확인 +7% = 손절 30%·확장(−58% 500) 중 먼저 닿은 쪽이다.
신호·진입·청산 = 운영 그림자 함수(12/22 스크립트의 정의 부분을 그대로 불러온다). 2배 · 체결당 0.1% · 동시 3 · 7일 실현 −1,500 이면 새 진입 멈춤(실주문 차단기).
인자 seen(24개월) | unseen(2023~24 + 상장폐지) | fwd(12/01 뒤 화면 13건 중 SHORT 12건 · 바이낸스 공개 1시간봉).

사전등록(돌리기 전 고정 · Claude가 정함): 통과 = seen·unseen 둘 다 ① 합계 > L0 ② 합계 > 0 ③ 낙폭이 L0 보다 나쁘지 않음. fwd 는 참고(12건뿐). 비교 칸은 아래 6개로 끝.
주의: K2·K4·K6 은 12/22 표에서 비슷한 칸을 이미 봤다 → 완전히 새로운 증거가 아니다.
연구 전용 — 주문 없음 · 키 없음."""
import os, sys, json, time, urllib.request
_d = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, _d)
MODE = sys.argv[1] if len(sys.argv) > 1 else "seen"
_src = open(os.path.join(_d, "pump1_entry_exit_size_2026_12_22.py"), encoding="utf-8").read().split("\nALL = []")[0]
if MODE == "fwd":
    sys.argv[1] = "seen"
exec(compile(_src, "base", "exec"))

T35 = dict(TP_LADDER=tuple(35.0 + 5.0 * k for k in range(20)), TRAIL=15.0)
EXT = (58.0, 0.5, 60.0)
FWD = [("FIGHTUSDT", 1796097600000, 0.016695), ("RIVERUSDT", 1796140800000, 0.8226), ("MEMEUSDT", 1796299200000, 0.0004584),
       ("STRKUSDT", 1796587200000, 0.06511), ("AVAAIUSDT", 1796616000000, 0.008402), ("POWERUSDT", 1796644800000, 0.17275),
       ("ZETAUSDT", 1796745600000, 0.07063), ("EDENUSDT", 1796846400000, 0.10974), ("IOTXUSDT", 1796889600000, 0.003844),
       ("ATUSDT", 1797048000000, 0.15191), ("CLOUSDT", 1797494400000, 0.05931), ("HOMEUSDT", 1797912000000, 0.006924)]


def fwd_iter():
    now = int(time.time() * 1000)
    for s, t, e in FWD:
        u = f"https://fapi.binance.com/fapi/v1/klines?symbol={s}&interval=1h&startTime={t - 430 * H}&limit=1400"
        rows = [[int(r[0]), *map(float, r[1:6])] for r in json.load(urllib.request.urlopen(u, timeout=20)) if int(r[6]) < now]
        ix = {r[0]: k for k, r in enumerate(rows)}
        yield s, rows, [(ix[t], e)] if t in ix else []


def two_arm(E, D, sl1, ext1):
    """실주문 두 갈래 중 먼저 닿은 쪽 (같은 봉이면 바로 신호 갈래)."""
    a, b = E["A1 +7% 대기(지금)"], E["A6 지표 뒤 +7%"]
    if a and (not b or a[0] <= b[0]):
        return a, dict(sl=sl1, ext=ext1, cfg=T35), M0
    return (b, dict(sl=0.30, ext=EXT, cfg=T35), M0) if b else None


CELLS = {
    "L0 지금 실주문(+7%·손절25)": lambda E, D: two_arm(E, D, 0.25, None),
    "K1 손절 30": lambda E, D: two_arm(E, D, 0.30, None),
    "K2 손절 30+확장 500": lambda E, D: two_arm(E, D, 0.30, EXT),
    "K3 바로 500 + 7%에 500": lambda E, D: (E["A0 바로"], dict(sl=0.25, ext=(14.0, 1.0, 50.0), cfg=T35), M0 / 2),
    "K4 바로 1000(TP35·15)": lambda E, D: (E["A0 바로"], dict(sl=0.25, cfg=T35), M0),
    "K5 화면 가상(전량 25)": lambda E, D: (E["A0 바로"], dict(sl=0.25, tp=0.125), M0),
    "K6 바로 1000(TP25·5)": lambda E, D: (E["A0 바로"], dict(sl=0.25), M0),
}


def live_cap(v, n=3, brk=1500.0):
    act, out, stop = [], [], 0
    for x in sorted(v, key=lambda z: z["T"]):
        act = [a for a in act if a["out"] > x["T"]]
        if sum(a["p"] for a in out if x["T"] - 7 * DAY < a["out"] <= x["T"]) <= -brk:
            stop += 1; continue
        if len(act) < n and all(a["sym"] != x["sym"] for a in act):
            act.append(x); out.append(x)
    return out, stop


sigs, tmin, tmax = [], 1 << 62, 0
for s, rows, sig in (fwd_iter() if MODE == "fwd" else seen_iter() if MODE == "seen" else unseen_iter()):
    for j, e in sig:
        T = int(rows[j][0])
        if MODE == "unseen" and grp(s, T) == "만들 때 쓴 시기·종목":
            continue
        E, ctx = entries_of(rows, j, e)
        if E is None:
            continue
        tmin, tmax = min(tmin, T), max(tmax, T)
        rec = {}
        for nm, f in CELLS.items():
            c = f(E, ctx[0])
            if c:
                x, kw, m = c
                r = run(ctx[0], *x, **kw)
                rec[nm] = {"p": r["roi"] * m / 100, "T": x[0], "out": r["closed_ts"] or r["last_ts"], "sym": s, "why": r["why"] or "보유"}
        sigs.append((s, T, rec))
day = lambda t: time.strftime("%Y-%m-%d", time.gmtime(t / 1000))   # noqa: E731
print(f"#### {MODE} · 신호 {len(sigs)} · {day(tmin)}~{day(tmax)}")
for nm in CELLS:
    v, stop = live_cap([r[nm] for _, _, r in sigs if nm in r])
    p = [x["p"] for x in v]
    c = pk = dd = 0
    for x in sorted(v, key=lambda y: y["out"]):
        c += x["p"]; pk = max(pk, c); dd = min(dd, c - pk)
    b = boot(p)
    yr = {}
    for x in v:
        yr[day(x["T"])[:4]] = yr.get(day(x["T"])[:4], 0) + x["p"]
    print(f"{nm:24s} {len(p):4d}건 승{100*sum(q > 0 for q in p)/len(p):5.1f}% 합{sum(p):+8,.0f} 건당{np.mean(p):+7.1f} 최악{min(p):+6.0f} 낙폭{dd:+8,.0f} "
          f"차단{stop:3d} 다시뽑기90%[{b[0]:+,.0f},{b[1]:+,.0f}] 해별 " + " ".join(f"{k}:{q:+,.0f}" for k, q in sorted(yr.items())), flush=True)
hit = [bool(r.get("L0 지금 실주문(+7%·손절25)")) for _, _, r in sigs]
imm = [r["K4 바로 1000(TP35·15)"]["p"] for _, _, r in sigs]
for lab, want in (("+7% 에 닿은 신호", True), ("안 닿아 놓친 신호", False)):
    q = [p for h, p in zip(hit, imm) if h == want]
    if q:
        print(f"  {lab}: {len(q)}건 · 바로 샀다면 승 {100*sum(x > 0 for x in q)/len(q):.0f}% 건당 {np.mean(q):+.0f}")
if MODE == "fwd":
    for s, T, r in sigs:
        print(f"  {s:10s} {day(T)} " + " | ".join(f"{nm[:2]} {r[nm]['p']:+.0f} {r[nm]['why']}" if nm in r else f"{nm[:2]} 진입없음" for nm in CELLS))
