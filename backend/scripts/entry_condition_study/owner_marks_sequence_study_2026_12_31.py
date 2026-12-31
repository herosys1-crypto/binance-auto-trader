"""지표가 끝을 찍는 순서로 진입 (2026-12-31 사장님 「이 순서대로 진입하는 로직 만들어서 시험해줘」).
사전등록(돌리기 전 고정 · Claude가 정함). SHORT(LONG 은 정반대):
 ① RSI(6)·볼린저 위치가 끝 — 강(LV=1) 90·120% / 25·2% · 약(LV=0) 85·100% / 30·5%
 ② 그 뒤 3~14봉(45분~3시간 30분) 안에 가격이 새 고점, RSI·볼린저 위치는 ①보다 낮음, 사이에 RSI 가 ①을 다시 넘지 않음
 ③ ② 뒤 8봉 안에 처음 꺾임: A = MACD 막대가 앞 봉보다 줄어듦 · B = MACD 빠른 선(DIF)이 앞 봉보다 내려감. 다음 15분봉 시가 진입.
 손절 = 최근 2시간 고점 0.5% 밖(최대 35%) · 나가기 E1 = 반대쪽 ① 이 나올 때 · E2 = 손절폭 2배. 최장 5일. 대상(폭등 구간)·비용 0.2%·펀딩·무작위 비교·판정 기준은 owner_marks_macd_turn 과 같음. 8칸.
 고침(전체 시험을 돌리기 전 · 성적 안 봄): 새 끝을 만들 때마다 ③을 다시 기다린다 — 첫 새 끝만 보면 노랑2를 놓친다.
 네 표시 자리를 B(강)가 모두 잡아야 run. 규칙은 MAGMA 2026-12 에서만 뽑음. 같은 자료를 여러 번 본 뒤라 통과해도 새 자료 확인 전에는 채택하지 않는다.
주문 없음 · 연구 전용. 실행: marks | magma | run (LV)"""
import os, sys
import numpy as np
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import owner_marks_fixed_study_2026_12_31 as F
O = F.O; PPE = O.cf.ProcessPoolExecutor; LV = int(os.environ.get("LV", "1"))


def signals(h, l, c):
    n = len(c); d = np.diff(c, prepend=c[0]); r = 100 - 100 / (1 + O.ema(np.maximum(d, 0), 11) / np.maximum(O.ema(np.maximum(-d, 0), 11), 1e-15)); m = O.ema(c, 12) - O.ema(c, 26); hs = m - O.ema(m, 9)
    b = O.roll(c, 20, np.mean, np.nan); sd = O.roll(c, 20, np.std, np.nan); pb = np.nan_to_num((c - b + 2 * sd) / np.maximum(4 * sd, 1e-15), nan=.5); G = {}
    for s in (-1, 1):
        if s < 0: P, R, B, H, D = h, r, pb, hs, m; one = (r >= (85, 90)[LV]) & (pb >= (1., 1.2)[LV])
        else: P, R, B, H, D = -l, -r, -pb, -hs, -m; one = (r <= (30, 25)[LV]) & (pb <= (.05, .02)[LV])
        A_, B_ = np.zeros(n, bool), np.zeros(n, bool)
        for e in np.where(one)[0]:
            if e < 60 or e + 24 >= n: continue
            top = P[e - 4:e + 3].max()
            for k in range(e + 1, e + 15):
                if R[k] >= R[e]: break
                if k >= e + 3 and P[k] > top and B[k] < B[e]:
                    for x, out in ((H, A_), (D, B_)):
                        for j in range(k, k + 9):
                            if R[j] >= R[e]: break
                            if x[j] < x[j - 1]: out[j] = True; break
                if k >= e + 3: top = max(top, P[k])
        G["A", s], G["B", s], G["Aall", s], G["Ball", s] = A_, B_, one, one
    return G


O.signals = F.signals = signals
if __name__ == "__main__":
    O.cf.ProcessPoolExecutor = lambda n: PPE(4)
    print("①", ("약", "강")[LV], "· A=막대 꺾임 B=빠른 선 꺾임 · E1=반대쪽 ①에서 나감"); {"marks": F.marks, "run": O.run, "magma": O.magma}[sys.argv[1]]()
