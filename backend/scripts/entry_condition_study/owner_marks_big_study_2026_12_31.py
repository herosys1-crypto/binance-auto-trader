"""사장님 표시 자리 규칙 + 「큰 움직임만」 (2026-12-31).

사전등록(돌리기 전 고정 · Claude가 정함). 앞 시험(owner_marks_macd_turn)에서 규칙이 무작위보다는 나았지만 비용에 못 미쳤다. 네 자리의 MACD 막대 크기는 가격의 4.6·2.0·4.0·5.6% 였다.
 더한 조건: 꺾이기 직전 막대 크기 ≥ 가격의 1.5%(네 자리 모두 포함) — 주 판정. 참고로 1.0·2.0·3.0%. 갈아타는 반대 신호는 앞과 같음(A, 크기 안 봄). 나머지·판정 기준은 앞과 같음.
주문 없음 · 연구 전용. 실행: run | magma (BIG=0.015)"""
import os, sys
import numpy as np
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import owner_marks_macd_turn_study_2026_12_31 as O
BIG = float(os.environ.get("BIG", ".015")); base = O.signals


def signals(h, l, c):
    G = base(h, l, c); m = O.ema(c, 12) - O.ema(c, 26); x = np.abs(m - O.ema(m, 9)) / c; big = np.r_[False, False, x[:-2] >= BIG]; return {**{(k + "all", s): v for (k, s), v in G.items()}, **{(k, s): v & big for (k, s), v in G.items()}}


O.signals = signals; src = open(O.__file__, encoding="utf-8").read(); a = src[src.index("def job("):src.index("def run(")]; assert 'G["A", -sd]' in a
exec(compile(a.replace('G["A", -sd]', 'G["Aall", -sd]'), "big", "exec"), O.__dict__)
job = O.__dict__["job"]


def wrapped(x): return job(x)


O.job = wrapped
if __name__ == "__main__": print("크기 ≥", f"{BIG:.1%}"); {"run": O.run, "magma": O.magma}[sys.argv[1]]()
