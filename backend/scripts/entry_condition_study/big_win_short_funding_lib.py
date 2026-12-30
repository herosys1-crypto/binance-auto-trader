"""펀딩 자료 읽기 — big_win_short_funding_2026_12_30 과 같은 함수(시간 단위 키, 비율)."""
import glob, json, os
import numpy as np
HERE = os.path.dirname(os.path.abspath(__file__)); FC = {}


def fund(sym):
    if sym not in FC:
        z = {}
        for d in ("cache_funding_vision", "cache_funding_full"):
            for p in glob.glob(os.path.join(HERE, d, sym + "*")):
                try: a = json.load(open(p))
                except Exception: continue
                for x in (a.items() if isinstance(a, dict) else a):
                    if isinstance(x, dict): x = (x.get("fundingTime"), x.get("fundingRate"))
                    z[int(x[0]) // 3600000 if int(x[0]) > 1e11 else int(x[0]) // 3600 if int(x[0]) > 1e8 else int(x[0])] = float(x[1])
        k = np.array(sorted(z)); FC[sym] = (k, np.array([z[i] for i in k]) if len(k) else k)
    return FC[sym]
