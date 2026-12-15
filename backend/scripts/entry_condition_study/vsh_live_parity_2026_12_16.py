"""Fix 561 대조: 운영 판정(app/services/vsh.py, 마감 1시간봉 300개 창·순수 파이썬) vs 연구(vol_spike_wick_1h_study_2026_12_16.py, 전체 이력·numpy).
신호(맨 끝 마감 봉)와 청산 재생(갈래별 익절, roi·시각)을 같은 캐시 자료로 비교. 이 폴더에서 실행: python vsh_live_parity_2026_12_16.py [종목 수]"""
import glob, os, sys
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..")))
import numpy as np
import vol_spike_wick_1h_study_2026_12_16 as S
from app.services import vsh as V
N = int(sys.argv[1]) if len(sys.argv) > 1 else 60
syms = sorted(os.path.basename(p)[:-5] for p in glob.glob("cache_1h_all/*.json"))[:N]
ns = mis = nr = rmis = 0
for s in syms:
    t1, a1 = S.load(s)
    if len(t1) < 500: continue
    F = S.feats(a1)
    sig = set(np.where((F[:, 0] >= 30) & (F[:, 1] >= 1.04) & (F[:, 2] >= .04) & (F[:, 3] >= 70))[0].tolist())
    bars = [{"t": int(t1[k]), "o": a1[k, 0], "h": a1[k, 1], "l": a1[k, 2], "c": a1[k, 3], "v": a1[k, 4]} for k in range(len(t1))]
    for i in range(300, len(t1) - 2):
        if t1[i] - t1[i - 299] != 299 * S.H: continue           # 운영은 이어진 창만 본다
        got = V.last_bar_signals(bars[i - 299:i + 1])
        want = i in sig
        ns += want or bool(got)
        if want != bool(got):
            mis += 1; print("신호 불일치", s, i, F[i])
        if want and got:
            k = i + 1; ep = a1[k, 0]; sl = a1[i, 1] * 1.05
            if ep >= sl or t1[k] - t1[i] != S.H: continue
            for mode in V.MODES:
                x = S.sim(t1, a1, k, ep, sl, ep * (1 - V.ARMS[mode]["tp"]), 10)
                z = V.replay(mode, int(t1[k]), ep, got[mode]["stop"], bars[k:k + 300])
                if x is None:                                   # 연구 sim 은 10일 창이 자료 끝을 넘으면(최근 거래) 버린다 — 비교 밖
                    continue
                nr += 1
                if z is None or abs(x[0] - z["roi"] * 10) > 1e-6 or x[1] != z["t"]:
                    rmis += 1; print("재생 불일치", s, mode, i, x, z)
print(f"종목 {len(syms)} · 신호 {ns} · 신호 불일치 {mis} · 재생 비교 {nr} · 재생 불일치 {rmis}")
