"""레버리지 1배 LONG — 짧은 손절 없이 버티기 (2027-01-02 사장님 「레버리지 1배속도 고려해서 롱으로 기획해줘」).

같은 급등 초입 신호로 세 번째 보는 시험이다(앞의 두 번은 통과 0). 사전등록(돌리기 전 고정 · Claude가 정함). 주문 없음. 비용 0.2%+펀딩.
 1배라 강제청산은 가격이 거의 0 이 될 때만 → 손절을 「없음」·「50%」로 넓히고 최대 30일 든다.
 나가기 6 = 손절(없음·50%) × (익절 50% · 익절 100% · 30일 뒤 그냥 팔기).
 A 급등 초입 24신호(surge_start_confirm 과 같은 신호) × 6 = 144칸. 고르기·확인 기준도 그 시험과 같다(무작위 LONG 도 같은 1배·30일로 다시 잰다).
 B 이미 가상매매 중이거나 준비한 LONG(607 첫 실패 뒤 · 610 셋째 · 넷째)에 같은 6가지. 같은 종목 겹침 없음. 두 기간 모두 평균>0·주 묶음 90% 하한>0 이고 지금 손절25 방식보다 평균이 높으면 「나아짐」.
 B 는 1배 계좌(10칸 × 자본의 10%, 빚 없음)의 한 해 수익·낙폭도 낸다. 낙폭은 거래가 닫힐 때가 아니라 날마다 평가한 값."""
import os, sys, pickle
import numpy as np
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import surge_start_confirm_study_2027_01_02 as C
C.HOLD = 720; C.EX = [(a, t) for a in (.99, .50) for t in (.5, 1., 0)]; OUT = os.environ["OUTDIR"]; _save = np.save; NM = [f"손절 {'없음' if a > .9 else '50%'} · {'익절%.0f%%' % (t * 100) if t else '30일 뒤 팔기'}" for a, t in C.EX]


def only_stop(o, h, l, c, a):
    H = l <= o[0] * (1 - a)
    if not H.any(): return c[-1], len(c) - 1
    i = int(np.argmax(H)); return (min(o[0] * (1 - a), o[i]) if i else o[0] * (1 - a)), i


C.trail = only_stop


def partB():
    P, J, T0 = C.P, C.J, C.T0; ix = {s: i for i, s in enumerate(J["syms"])}; pan = np.load(P, mmap_mode="r"); A, _ = pickle.load(open(OUT + "/win_trades.pkl", "rb")); T = pickle.load(open(OUT + "/team_trades.pkl", "rb")); rng = np.random.default_rng(4)
    G = {"607 첫 실패 뒤": [(s, b, e, r * 100) for s, sd, b, e, r, _ in T["중기"] if sd > 0], "610 셋째": [(s, b, e, r[0]) for m, s, b, e, r in A if m == "fc_l3"], "610 넷째": [(s, b, e, r[0]) for m, s, b, e, r in A if m == "fc_l4"]}; X = {}
    def col(s):
        if s not in X:
            x = np.asarray(pan[:, ix[s]], "f8"); ok = np.isfinite(x[:, 3]); f = np.where(ok)[0]; c = x[np.maximum.accumulate(np.where(ok, np.arange(len(x)), f[0])), 3]; o, h, l = (np.where(ok, x[:, k], c) for k in range(3)); X[s] = o, h, l, c, f[-1], C.fund(s)
        return X[s]
    def acct(tr, lo, hi):
        D = np.arange(lo // 86400, hi // 86400); eq, cash, op, q, curve = 1., 1., [], sorted(tr, key=lambda t: t[1]), []; i = 0
        for d in D:
            z = (d + 1) * 86400
            while i < len(q) and q[i][1] < z:
                s, b, e, r = q[i]; i += 1
                if b >= lo and len(op) < 10 and all(s != p[0] for p in op): w = min(cash, eq * .1); cash -= w; op.append((s, b, e, r, w))
            for p in [p for p in op if p[2] < z]: op.remove(p); cash += p[4] * (1 + p[3] / 100)
            v = sum(p[4] * col(p[0])[3][min(z // 3600 - T0 - 1, len(pan) - 1)] / col(p[0])[0][p[1] // 3600 - T0] for p in op); eq = cash + v; curve.append(eq)
        u = np.array(curve); m = u[29::30]; m = np.r_[1, m]; return u[-1] ** (365 / len(u)) - 1, 1 - (u / np.maximum.accumulate(np.r_[1, u])[1:]).min(), np.mean(np.diff(m) > 0)
    R = ((1625097600, C.SP), (C.SP, 1796083200))
    for g, tr in G.items():
        print(f"\n## B {g}"); base = None
        for k in range(-1, 6):
            if k < 0: Y = [(s, b, e, r, np.nan) for s, b, e, r in tr]
            else:
                Y, last = [], {}; a, t = C.EX[k]
                for s, b, _, _ in sorted(tr, key=lambda t: t[1]):
                    if b < last.get(s, 0): continue
                    o, h, l, c, end, (kf, rf) = col(s); i = b // 3600 - T0; z = min(i + C.HOLD, end + 1); px, m = C.leave(o[i:z], h[i:z], l[i:z], c[i:z], 1, a, t)[:2] if t else only_stop(o[i:z], h[i:z], l[i:z], c[i:z], a); y = px / o[i] - 1 - .002
                    if len(kf): u, w = np.searchsorted(kf, [T0 + i + 1, T0 + i + m + 1]); y -= rf[u:w].sum()
                    last[s] = b + (m + 1) * 3600; Y.append((s, b, last[s], y * 100, (l[i:i + m + 1].min() / o[i] - 1) * 100))
            q = []
            for lo, hi in R: H = [y for y in Y if lo <= y[1] < hi]; r = np.array([y[3] for y in H]); t0 = np.array([y[1] for y in H]); q.append((len(r), r.mean(), C.boot(r, t0, rng), np.mean(r > 0) * 100, r.min(), np.mean([y[4] <= -50 for y in H]) * 100, *acct([y[:4] for y in H], lo, hi)))
            base = base or q; good = k >= 0 and all(x[1] > max(0, b[1]) and x[2] > 0 for x, b in zip(q, base))
            print(f"  {'★나아짐' if good else '      '} {'지금 방식(손절25)' if k < 0 else NM[k]:20s} " + " | ".join(f"{x[0]}건 {x[1]:+.1f} 하한{x[2]:+.1f} 이김{x[3]:.0f}% 최악{x[4]:+.0f} 반토막{x[5]:.0f}% 계좌 연{x[6]*100:+.0f}% 낙폭{x[7]*100:.0f}% 이긴달{x[8]*100:.0f}%" for x in q))


if __name__ == "__main__":
    np.save = lambda f, R: _save(f.replace("start2", "start_1x"), R); C.main(); partB()
