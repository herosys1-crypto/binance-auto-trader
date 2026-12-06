"""포지션 위험 막대 — 「유리 가격 vs 불리 가격 중 먼저 닿을 확률」 거리 공식 검증 (2026-12-07).
공식(로그 가격 무작위 걸음): P(위 a 먼저) = ln(1+…)… = d_down / (d_up + d_down)  (d = 로그 거리)
522종목 1H · 하루 1번 표본 · 위/아래 거리 3·5·10·20·40% 조합 · 데이터 끝까지 둘 다 안 닿으면 제외 · 같은 봉 둘 다 = 아래(보수적)."""
import json, math, os
import numpy as np
D = os.path.join(os.path.dirname(__file__), "cache_1h_all")
DIST = [0.03, 0.05, 0.10, 0.20, 0.40]
acc = {}
for f in sorted(os.listdir(D)):
    a = np.array(json.load(open(os.path.join(D, f))), dtype=float)
    if len(a) < 500: continue
    h, l, c = a[:, 2], a[:, 3], a[:, 4]
    t = a[:, 0]; mid = np.median(t)
    for i in range(0, len(c) - 24, 24):
        hh = h[i + 1:]; ll = l[i + 1:]
        for up in DIST:
            iu = np.argmax(hh >= c[i] * (1 + up)) if (hh >= c[i] * (1 + up)).any() else None
            for dn in DIST:
                idn = np.argmax(ll <= c[i] * (1 - dn)) if (ll <= c[i] * (1 - dn)).any() else None
                if iu is None and idn is None: continue
                r = 1 if (idn is None or (iu is not None and iu < idn)) else 0
                k = (up, dn, "a" if t[i] <= mid else "b")
                s = acc.setdefault(k, [0, 0]); s[0] += r; s[1] += 1
out = []
print(" 위   아래   공식   실제(앞)  실제(뒤)   n")
for up in DIST:
    for dn in DIST:
        f_ = math.log(1 / (1 - dn)) / (math.log(1 + up) + math.log(1 / (1 - dn)))
        A = acc.get((up, dn, "a"), [0, 1]); B = acc.get((up, dn, "b"), [0, 1])
        out.append({"up": up, "dn": dn, "formula": round(f_ * 100, 1), "first": round(A[0] / A[1] * 100, 1), "second": round(B[0] / B[1] * 100, 1), "n": A[1] + B[1]})
        print(f"{up:4.0%} {dn:5.0%}  {f_*100:5.1f}   {A[0]/A[1]*100:5.1f}    {B[0]/B[1]*100:5.1f}   {A[1]+B[1]:,}")
json.dump(out, open(os.path.join(os.path.dirname(__file__), "pos_risk_distance_check_2026_12_07.json"), "w"), indent=1)
