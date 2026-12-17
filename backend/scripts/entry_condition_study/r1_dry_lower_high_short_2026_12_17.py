"""차트 분석 에이전트 R1 「거래량이 마른 낮은 고점 SHORT」 검정 (2026-12-17 CLOUSDT 분석에서 나온 후보). 연구 전용 — 주문 없음. 숫자 = 에이전트 제안 그대로 + 단순화(Claude가 정함).
1시간봉 · 봉 i 마감: P = 최근 25봉 최고 · 바닥 = P 이전 24봉 최저 · P/바닥 ≥ RISE · P 는 6봉 이상 전(최근 6봉 최고 < P×0.98) ·
직전 3봉 평균 거래대금 < P 까지 4봉 평균 × VR · 종가 < 직전 3봉 최저 → SHORT. 손절 = 직전 6봉 최고 ×1.015 · 익절 = 상승폭 50% 되돌림 · 72시간 · 2배 · 비용 ROI −0.4.
"""
import glob, os, random, json
import numpy as np
from datetime import datetime, timezone
from volume_fade_short_2026_12_17 import load, DIRS, HERE
GRID = [(r, v) for r in (1.25, 1.4) for v in (0.4, 0.7, 9.9)]   # 9.9 = 거래량 조건 없음(비교)

def run(sym):
    z = load(sym)
    if z is None: return []
    t, a = z; o, h, l, c, vol = a.T; qv = vol * c; n = len(c); out = []
    for rise, vr in GRID:
        busy = -1
        for i in range(60, n - 2):
            if i <= busy or not (c[i] < o[i] and c[i] < l[i-3:i].min()): continue
            w = h[i-24:i+1]; pa = i - 24 + int(np.argmax(w)); P = h[pa]
            if pa > i - 6 or h[i-5:i+1].max() >= P * 0.98: continue
            base = l[pa-24:pa].min()
            if P / base < rise or qv[i-24:i].sum() < 5e6: continue
            if qv[i-3:i].mean() >= qv[pa-3:pa+1].mean() * vr: continue
            e = c[i]; sl = h[i-6:i].max() * 1.015; tp = P - 0.5 * (P - base)
            if tp >= e * 0.99 or sl <= e: continue
            j = i + 1; x = None
            while j < n and j <= i + 72:
                if o[j] >= sl: x = o[j]; break
                if h[j] >= sl: x = sl; break
                if l[j] <= tp: x = tp; break
                j += 1
            j = min(j, n - 1); x = c[j] if x is None else x; busy = j
            d = datetime.fromtimestamp(t[i] / 1000, timezone.utc)
            out.append((rise, vr, d.year, d.strftime("%Y-%m-%d"), (e - x) / e * 200 - 0.4))
    return out

def st(p, days):
    if not p: return {"n": 0}
    r = random.Random(7); bs = sorted(float(np.mean([r.choice(p) for _ in p])) for _ in range(1000))
    span = max(1, (datetime.fromisoformat(max(days)) - datetime.fromisoformat(min(days))).days + 1)
    return {"n": len(p), "win": round(100 * sum(x > 0 for x in p) / len(p), 1), "avg": round(float(np.mean(p)), 2), "ci90": [round(bs[50], 2), round(bs[949], 2)], "하루": round(len(p) / span, 2), "worst": round(min(p), 1)}

if __name__ == "__main__":
    syms = sorted({os.path.basename(f)[:-5] for d in DIRS for f in glob.glob(os.path.join(HERE, d, "*.json"))})
    rows = [x for s in syms if s.endswith("USDT") and not s.startswith(("BTC", "ETH")) for x in run(s)]
    res = []
    for rise, vr in GRID:
        sel = [x for x in rows if x[0] == rise and x[1] == vr]
        A = st([x[4] for x in sel if x[2] <= 2024], [x[3] for x in sel if x[2] <= 2024]); B = st([x[4] for x in sel if x[2] >= 2025], [x[3] for x in sel if x[2] >= 2025])
        res.append({"rise": rise, "vr": vr, "안 본": A, "25~26": B})
        print(f"상승 ×{rise} 거래량비 <{vr} | 안 본 {A}  | 25~26 {B}", flush=True)
    json.dump(res, open(os.path.join(HERE, "r1_dry_lower_high_short_2026_12_17.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
