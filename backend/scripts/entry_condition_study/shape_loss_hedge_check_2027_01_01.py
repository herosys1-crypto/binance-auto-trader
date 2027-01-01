"""Fix 609 가 지는 주된 이유(보유 중 BTC 하락)를 BTC 같은 금액 SHORT 으로 줄일 수 있나 — shape_loss_reason 결과를 본 뒤 정한 추가 확인 1가지(×1 고정, Claude가 정함).
 비용 0.1% 더함, BTC 펀딩비는 넣지 않음. 잣대: 두 기간 평균이 기준 이상이고 24~26 짝 차이 90% 하한>0 이면 「도움」. 주문 없음."""
import os, sys
import numpy as np
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import chart_shapes_attack_2027_01_01 as V
R = np.load(os.environ["OUTDIR"] + "/shape_loss.npy"); R = R[(R[:, 1] == 0) & (R[:, 3] >= 1609459200) & (R[:, 3] < 1796083200) & np.isfinite(R[:, 7])]; rng = np.random.default_rng(3)
for pid, nm in ((1, "4시간 지지선"), (2, "1시간 삼각형")):
    for lb, k in (("21~23", R[:, 3] < 1704067200), ("24~26", R[:, 3] >= 1704067200)):
        X = R[(R[:, 0] == pid) & k]; r = X[:, 4]; g = r - X[:, 7] - .1; w = X[:, 3] // 604800; z = np.unique(w, return_inverse=True)[1]
        for n, v in (("기준", r), ("BTC SHORT 같이", g)): print(nm, lb, n, f"평균 {v.mean():+.2f} 가운데 {np.median(v):+.2f} 이김 {np.mean(v>0)*100:.0f}% 최악5% {np.quantile(v,.05):+.1f} 이익 난 주 {np.mean(np.bincount(z,v)>0)*100:.0f}%")
        print("   짝 차이", round((g - r).mean(), 2), "하한", round(V.boot(g - r, X[:, 3], rng), 2))
