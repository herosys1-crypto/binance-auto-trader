"""사장님 표시 자리 규칙 고침 (2026-12-31). 첫 규칙(owner_marks_macd_turn)은 「네 자리 모두 맞음」이라 적었지만 LONG 두 곳을 놓쳤다 — 8시간 최대 막대·볼린저 5% 조건이 너무 좁음.
사전등록(돌리기 전 고정 · Claude가 정함): 막대가 앞뒤 5봉에서 가장 길었다가 2봉 연속 줄어듦 · 볼린저 위(아래) 20% 안 · RSI(6) A 80/35 · B 85/31. 크기 조건 0(없음) 과 1.5%(네 자리 모두 포함) 두 가지. 판정·나머지는 앞과 같음.
marks: 네 자리에서 실제로 신호가 나는지 먼저 확인(안 나면 멈춤). 주문 없음 · 연구 전용. 실행: marks | magma | run (BIG)"""
import calendar, os, sys, time
import numpy as np
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import owner_marks_macd_turn_study_2026_12_31 as O
BIG = float(os.environ.get("BIG", "0"))


def signals(h, l, c):
    d = np.diff(c, prepend=c[0]); r = 100 - 100 / (1 + O.ema(np.maximum(d, 0), 11) / np.maximum(O.ema(np.maximum(-d, 0), 11), 1e-15)); m = O.ema(c, 12) - O.ema(c, 26); hs = m - O.ema(m, 9); b = O.roll(c, 20, np.mean, np.nan); sd = O.roll(c, 20, np.std, np.nan); pb = np.nan_to_num((c - b + 2 * sd) / np.maximum(4 * sd, 1e-15), nan=.5); G = {}
    for s, x, z, y in ((-1, hs, {"A": r >= 80, "B": r >= 85}, pb >= .8), (1, -hs, {"A": r <= 35, "B": r <= 31.5}, pb <= .2)):
        top = O.roll(x, 5, np.max, np.inf); t = np.r_[False, False, (x[:-2] >= top[:-2]) & (x[:-2] > 0) & (x[1:-1] < x[:-2]) & (x[2:] < x[1:-1])]; big = np.r_[False, False, x[:-2] / c[:-2] >= BIG]; bb = O.roll(y * 1., 8, np.max, 0) > 0
        for k, w in z.items(): v = t & bb & (O.roll(w * 1., 8, np.max, 0) > 0); G[k + "all", s] = v; G[k, s] = v & big
    return G


O.signals = signals; src = open(O.__file__, encoding="utf-8").read(); a = src[src.index("def job("):src.index("def run(")]; exec(compile(a.replace('G["A", -sd]', 'G["Aall", -sd]'), "fixed", "exec"), O.__dict__); _job = O.__dict__["job"]


def wrapped(*x): return _job(*x)


O.job = wrapped


def marks():
    import json, urllib.request
    z = np.array([[float(x) for x in b[:6]] for b in json.load(urllib.request.urlopen("https://fapi.binance.com/fapi/v1/klines?symbol=MAGMAUSDT&interval=15m&limit=1500", timeout=20))]); G = signals(z[:, 2], z[:, 3], z[:, 4]); t = z[:, 0] / 1000; K = lambda s: calendar.timegm(time.strptime("2026-12-" + s, "%Y-%m-%d %H:%M")) - 32400
    for n, sd, a, b in (("파랑 SHORT", -1, "30 00:30", "30 02:00"), ("노랑1 LONG", 1, "30 21:45", "30 23:15"), ("보라 SHORT", -1, "31 02:00", "31 03:00"), ("노랑2 LONG", 1, "31 07:30", "31 09:15")):
        w = (t >= K(a)) & (t <= K(b)); print(n, {g: [(time.strftime("%d일 %H:%M", time.localtime(t[i])), z[i, 4]) for i in np.where(w & G[g, sd])[0]] for g in "AB"})


if __name__ == "__main__": print("크기 ≥", f"{BIG:.1%}"); {"marks": marks, "run": O.run, "magma": O.magma}[sys.argv[1]]()
