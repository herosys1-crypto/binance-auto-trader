"""상승 중 거래량이 줄면 조정 — 1시간봉 SHORT 검정 (2026-12-17 사장님 「상승중에 거래량이 적으면 조정으로 봐야 하는거 아닌가? …
성공하는 로직과 하루 몇번이상은 투자가되어야 하는데 검정해줘」). 연구 전용 — 주문 없음. 숫자는 모두 Claude가 정함.

자료: 1시간봉 3묶음(cache_1h_vision 2023-01~2024-11 상폐 포함 = 안 본 자료 · cache_1h_old · cache_1h_all ~2026-12), BTC·ETH 제외.
신호(봉 i 마감):
  상승 다리: c[i-1] / c[i-13] ≥ 1 + UP   (12시간 상승)
  거래량 비: 최근 6봉 평균 거래량 / 그 앞 18봉(i-24..i-7) 평균  → 낮음 <0.7 · 보통 0.7~1.3 · 높음 >1.3  (낮음 = 「거래량 없이 오름」)
  유동성: 최근 24봉 거래대금 ≥ 5,000,000 USDT
  방아쇠: 봉 i 음봉 & 종가 < 직전 종가 → 종가 SHORT
청산(2배): X1 손절 +4% · 익절 −4% · 24시간 / X2 손절 = 12봉 고점 +1% · 익절 −6% · 48시간
비용: 왕복 0.2%(명목) → ROI −0.4%p · 펀딩 미반영. 같은 종목 겹침 없음. 하루 거래 수 = 진입일(UTC) 기준 전 종목 합.
비교: 같은 상승·방아쇠에서 거래량 비 보통·높음 칸 = 「거래량 조건이 정말 차이를 만드나」.
"""
from __future__ import annotations

import glob
import json
import os
import random
from collections import Counter
from datetime import datetime, timezone

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
DIRS = ("cache_1h_vision", "cache_1h_old", "cache_1h_all")
H = 3600_000
FEE = 0.4
UPS = (0.08, 0.15)
EXITS = {"X1": (0.04, None, 0.04, 24), "X2": (None, 0.01, 0.06, 48)}


def load(sym):
    rows = {}
    for d in DIRS:
        f = os.path.join(HERE, d, sym + ".json")
        if os.path.exists(f):
            try:
                for r in json.load(open(f)):
                    if len(r) >= 6:
                        rows[int(r[0])] = [float(x) for x in r[1:6]]
            except (ValueError, TypeError):
                pass
    if len(rows) < 24 * 40:
        return None
    t = np.array(sorted(rows), dtype=np.int64)
    return t, np.array([rows[x] for x in t])


def roll_mean(a, n):
    c = np.cumsum(np.insert(a, 0, 0.0))
    out = np.full(len(a), np.nan)
    out[n - 1:] = (c[n:] - c[:-n]) / n
    return out


def run_sym(sym):
    z = load(sym)
    if z is None:
        return []
    t, v = z
    o, h, l, c, vol = v.T
    qv = vol * c
    m6 = roll_mean(vol, 6); m18 = roll_mean(vol, 18); q24 = roll_mean(qv, 24) * 24
    out = []
    n = len(c)
    for up in UPS:
        with np.errstate(invalid="ignore", divide="ignore"):
            r_up = np.r_[np.full(13, np.nan), c[12:-1] / c[:-13]]
            vr = np.r_[np.nan, m6[:-1]] / np.r_[np.full(7, np.nan), m18[:-7]]
            liq = np.r_[np.nan, q24[:-1]]
            cand = np.where((r_up >= 1 + up) & (liq >= 5e6) & (c < o) & (np.r_[np.nan, c[:-1]] > c))[0]
        for ex, (slp, slhi, tp, hrs) in EXITS.items():
            busy = -1
            for i in cand:
                i = int(i)
                if i < 30 or i <= busy or i >= n - 2 or not np.isfinite(vr[i]):
                    continue
                e = c[i]; P = h[i - 12:i + 1].max()
                sl = e * (1 + slp) if slp else P * (1 + slhi)
                if sl <= e:
                    continue
                tpx = e * (1 - tp); j = i + 1; x = None
                while j < n and j <= i + hrs:
                    if o[j] >= sl:
                        x = o[j]; break
                    if h[j] >= sl:
                        x = sl; break
                    if l[j] <= tpx:
                        x = tpx; break
                    j += 1
                j = min(j, n - 1)
                if x is None:
                    x = c[j]
                busy = j
                b = "낮음" if vr[i] < 0.7 else ("높음" if vr[i] > 1.3 else "보통")
                d = datetime.fromtimestamp(t[i] / 1000, timezone.utc)
                out.append((up, ex, b, d.year, d.strftime("%Y-%m-%d"), round((e - x) / e * 200 - FEE, 3)))
    return out


def stats(p, days):
    if not p:
        return {"n": 0}
    rnd = random.Random(7)
    bs = sorted(float(np.mean([rnd.choice(p) for _ in p])) for _ in range(1000))
    cnt = Counter(days)
    span = max(1, (datetime.fromisoformat(max(days)) - datetime.fromisoformat(min(days))).days + 1)
    return {"n": len(p), "win": round(100 * sum(x > 0 for x in p) / len(p), 1), "avg": round(float(np.mean(p)), 2),
            "ci90": [round(bs[50], 2), round(bs[949], 2)], "하루평균": round(len(p) / span, 1),
            "거래있는날%": round(100 * len(cnt) / span, 1)}


if __name__ == "__main__":
    syms = sorted({os.path.basename(f)[:-5] for d in DIRS for f in glob.glob(os.path.join(HERE, d, "*.json"))})
    syms = [s for s in syms if s.endswith("USDT") and not s.startswith(("BTC", "ETH"))]
    rows = []
    for k, s in enumerate(syms):
        rows += run_sym(s)
        if k % 100 == 0:
            print("진행", k, len(rows), flush=True)
    res = []
    for up in UPS:
        for ex in EXITS:
            for b in ("낮음", "보통", "높음"):
                sel = [r for r in rows if r[0] == up and r[1] == ex and r[2] == b]
                a = [r for r in sel if r[3] <= 2024]; n_ = [r for r in sel if r[3] >= 2025]
                row = {"up": up, "exit": ex, "vol": b, "안 본(2023~24)": stats([r[5] for r in a], [r[4] for r in a]),
                       "2025~26": stats([r[5] for r in n_], [r[4] for r in n_])}
                row["adopt"] = bool(all(row[g].get("n", 0) >= 100 and row[g]["ci90"][0] > 0 for g in ("안 본(2023~24)", "2025~26")))
                res.append(row)
                A, Bq = row["안 본(2023~24)"], row["2025~26"]
                print(f"12h +{up:.0%} {ex} 거래량 {b} | 안 본 {A.get('n',0)}건 승 {A.get('win','-')}% 건당 {A.get('avg','-')} {A.get('ci90','-')} 하루 {A.get('하루평균','-')}"
                      f" | 25~26 {Bq.get('n',0)}건 승 {Bq.get('win','-')}% 건당 {Bq.get('avg','-')} {Bq.get('ci90','-')} 하루 {Bq.get('하루평균','-')}", flush=True)
    json.dump({"made": "2026-12-17", "res": res}, open(os.path.join(HERE, "volume_fade_short_2026_12_17.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print("채택 후보(두 시기 n≥100 · 90% 구간 하단 > 0):", [(r["up"], r["exit"], r["vol"]) for r in res if r["adopt"]] or "없음")
