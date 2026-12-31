"""극단적인 경우와 느슨한 경우로 나누기 (2026-12-31 사장님 「분류를 해줘 극단적인 경우와 널 한것을」). pump_crash_extremes 의 자료를 나눠 보는 서술용.
나누기(돌리기 전 고정 · Claude가 정함): 지표 = RSI(6) 끝 쪽 거리(SHORT 은 RSI, LONG 은 100−RSI) 느슨 <70 · 보통 70~80 · 강함 80~88 · 극단 88 이상이고 밴드 100% 밖(밖이 아니면 강함).
 움직임 = SHORT 7일 저가 대비 상승, LONG 7일 고점 대비 하락. 작음 <50/<30 · 중간 50~100/30~50 · 큼 100~200/50~70 · 극단 200↑/70↑.
 진입 = 8시간 새 끝 뒤 4봉 안 MACD 막대 첫 꺾임(앞과 같음). 후보 기준: 2021~23 과 2024~26 둘 다 건당 > 0 이고 24~26 날짜 묶음 90% 하한 > 0 · 상위 5일 빼도 > 0. 32칸(지표·움직임 4+4 × 방향 2 × 나가기 2)이라 우연 통과 1~2칸은 예상된다."""
import os, sys
import numpy as np
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import pump_crash_extremes_study_2026_12_31 as E
L = lambda k: np.load(os.path.join(E.Q.OUT, f"pcx_{k}.npy")); me, bx, gr = L("me"), L("bx"), L("gr"); Y3 = E.Y[3]; key = lambda j, sg, t: j * 1e11 + (sg > 0) * 4e10 + t
gk = key(gr[:, 0], gr[:, 1], gr[:, 2]); o = np.argsort(gk); gk = gk[o]; mv = np.where(gr[:, 1] < 0, gr[:, 26], -gr[:, 25])[o]


def move(j, sg, t): k = key(j, sg, t); i = np.clip(np.searchsorted(gk, k, "right") - 1, 0, None); return np.where(k - gk[i] <= 7200, mv[i], np.nan)


def tiers(sg, pb, r6, m):
    x = np.where(sg < 0, r6, 100 - r6); p = np.where(sg < 0, pb, 100 - pb); a = np.digitize(x, [70, 80, 88]); a = np.where((a == 3) & (p < 100), 2, a); b = np.full(len(m), -1); ok = np.isfinite(m); b[ok] = np.where(sg[ok] < 0, np.digitize(m[ok], [.5, 1, 2]), np.digitize(m[ok], [.3, .5, .7])); return a, b


ma = tiers(me[:, 1], me[:, 5], me[:, 6], move(me[:, 0], me[:, 1], me[:, 2] + 900)); ba = tiers(bx[:, 1], bx[:, 8], bx[:, 9], move(bx[:, 0], bx[:, 1], bx[:, 2])); rng = np.random.default_rng(1)
for ax, nm, N in ((0, "지표", ("느슨", "보통", "강함", "극단")), (1, "움직임", ("작음", "중간", "큼", "극단"))):
    for sg, sn in ((-1, "SHORT"), (1, "LONG")):
        print(f"## {nm} · {sn}")
        for q in range(4):
            z = (me[:, 1] == sg) & (ma[ax] == q); s = f"{N[q]}: 새 끝 봉 {z.sum()} 진짜 끝 {me[z, 3].mean()*100:.1f}%"
            for ex in (0, 1):
                T = E.tr(bx, ex)[(bx[:, 1] == sg) & (ba[ax] == q)]; T = T[np.argsort(T[:, 2], kind="stable")]; fr = {}; k = []
                for i, x in enumerate(T):
                    if x[2] >= fr.get(x[0], 0): k.append(i); fr[x[0]] = x[3]
                T = T[k]; a, b = T[T[:, 2] < Y3], T[T[:, 2] >= Y3]; u, iv = np.unique(b[:, 2] // 86400, return_inverse=True); n = np.bincount(iv); t = np.bincount(iv, b[:, 4]); lo = np.quantile([(lambda i: t[i].sum() / n[i].sum())(rng.integers(0, len(u), len(u))) for _ in range(500)], .05) * 100; top = np.argsort(-t)[:5]; r5 = b[~np.isin(iv, top), 4].mean() * 100; A, B = a[:, 4].mean() * 100, b[:, 4].mean() * 100
                s += f" | {('2배', '24h')[ex]} 21~23 {A:+.2f}({len(a)}) 24~26 {B:+.2f}({len(b)}) 승률 {(b[:, 4] > 0).mean()*100:.0f}% 하한 {lo:+.2f} 5일빼면 {r5:+.2f}{' ★' if A > 0 and B > 0 and lo > 0 and r5 > 0 else ''}"
            print(s)
