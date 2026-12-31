"""사장님 표시 자리 규칙 3차 (2026-12-31). 2차 규칙은 LONG 두 자리를 여전히 놓쳤다(막대가 직전 5봉 최대여야 한다는 조건 때문으로 추정 — diag 로 확인).
사전등록(돌리기 전 고정 · Claude가 정함): 막대가 바로 앞 봉보다 길어졌다가(작은 봉우리) 2봉 연속 줄어듦. 나머지(볼린저 20% · RSI A 80/35 · B 85/31.5 · 크기 0 과 1.5% · 나가기 · 판정)는 2차와 같음.
네 자리 모두 A 신호가 나야만 run 으로 간다. 같은 자료를 세 번째 보는 것이라 통과해도 새 자료 확인 전에는 채택하지 않는다. 주문 없음. 실행: marks | magma | run (BIG)"""
import os, sys
import numpy as np
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import owner_marks_fixed_study_2026_12_31 as F
O = F.O; PPE = O.cf.ProcessPoolExecutor


def signals(h, l, c, diag=False):
    d = np.diff(c, prepend=c[0]); r = 100 - 100 / (1 + O.ema(np.maximum(d, 0), 11) / np.maximum(O.ema(np.maximum(-d, 0), 11), 1e-15)); m = O.ema(c, 12) - O.ema(c, 26); hs = m - O.ema(m, 9); b = O.roll(c, 20, np.mean, np.nan); sd = O.roll(c, 20, np.std, np.nan); pb = np.nan_to_num((c - b + 2 * sd) / np.maximum(4 * sd, 1e-15), nan=.5); G = {}
    if diag: return hs
    for s, x, z, y in ((-1, hs, {"A": r >= 80, "B": r >= 85}, pb >= .8), (1, -hs, {"A": r <= 35, "B": r <= 31.5}, pb <= .2)):
        t = np.zeros(len(c), bool); t[3:] = (x[1:-2] > x[:-3]) & (x[1:-2] > 0) & (x[2:-1] < x[1:-2]) & (x[3:] < x[2:-1]); big = np.r_[False, False, x[:-2] / c[:-2] >= F.BIG]; bb = O.roll(y * 1., 8, np.max, 0) > 0
        for k, w in z.items(): v = t & bb & (O.roll(w * 1., 8, np.max, 0) > 0); G[k + "all", s] = v; G[k, s] = v & big
    return G


O.signals = F.signals = signals


def diag():
    import json, time, urllib.request
    z = np.array([[float(x) for x in b[:6]] for b in json.load(urllib.request.urlopen("https://fapi.binance.com/fapi/v1/klines?symbol=MAGMAUSDT&interval=15m&limit=1500", timeout=20))]); hs = signals(z[:, 2], z[:, 3], z[:, 4], True)
    for a, b in ((1798629300, 1798636500), (1798664400, 1798675200)): print("막대", [(time.strftime("%H:%M", time.localtime(t / 1000)), round(v, 3)) for t, v in zip(z[:, 0], hs) if a <= t / 1000 <= b])


if __name__ == "__main__":
    O.cf.ProcessPoolExecutor = lambda n: PPE(4)
    print("크기 ≥", f"{F.BIG:.1%}"); {"marks": lambda: (diag(), F.marks()), "run": O.run, "magma": O.magma}[sys.argv[1]]()
