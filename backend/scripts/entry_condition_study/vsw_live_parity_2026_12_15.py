"""Fix 560 대조: 운영 판정(app/services/vsw.py, 300봉 창·순수 파이썬) vs 연구(vol_spike_wick_short_study_2026_12_15.py, 전체 이력·numpy).
신호(vsw = 맨 끝 마감 봉 · vswc = 끝에서 둘째 + 확인)와 청산 재생(손절·익절·기한, roi)을 같은 캐시 자료로 비교. 사용: python vsw_live_parity_2026_12_15.py [종목 수]"""
import glob, os, sys
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..")))
import vol_spike_wick_short_study_2026_12_15 as S
from app.services import vsw as V
N = int(sys.argv[1]) if len(sys.argv) > 1 else 60
syms = sorted(os.path.basename(p)[:-5] for p in glob.glob("cache_1h_all/*.json"))[:N]
ns = mis = nr = rmis = 0
for s in syms:
    t1, a1 = S.load(s)
    if len(t1) < 500: continue
    t4, b = S.to4h(t1, a1)
    sig = set(S.signals(t4, b, 15, .04, .04, 70))
    bars = [{"t": int(t4[k]), "o": b[k, 0], "h": b[k, 1], "l": b[k, 2], "c": b[k, 3], "v": b[k, 4]} for k in range(len(b))]
    hrs = [{"t": int(t1[k]), "o": a1[k, 0], "h": a1[k, 1], "l": a1[k, 2], "c": a1[k, 3]} for k in range(len(t1))]
    for i in range(300, len(b) - 2):
        w = bars[i - 299:i + 1]
        got = V.last_bar_signals(w)
        want_v = i in sig
        want_c = (i - 1) in sig and b[i, 3] < b[i - 1, 3]
        for mode, want in (("vsw", want_v), ("vswc", want_c)):
            ns += want or (mode in got)
            if want != (mode in got):
                mis += 1; print("신호 불일치", s, mode, i)
            if want and mode in got:
                k = i + 1; et = int(t4[k]); ep = b[k, 0]; si = i if mode == "vsw" else i - 1; sl = b[si, 1] * 1.05
                if ep >= sl: continue
                x = S.sim(t1, a1, et, ep, sl, ep * 0.85)
                j = next((q for q, h in enumerate(hrs) if h["t"] == et), None)
                z = V.replay(mode, et, ep, got[mode]["stop"], hrs[j:]) if j is not None else None
                nr += 1
                if (x is None) != (z is None) or (x and (abs(x[0] - z["roi"] * 10) > 1e-6 or x[1] != z["t"])):
                    rmis += 1; print("재생 불일치", s, mode, i, x, z)
print(f"종목 {len(syms)} · 신호 {ns} · 신호 불일치 {mis} · 재생 비교 {nr} · 재생 불일치 {rmis}")
