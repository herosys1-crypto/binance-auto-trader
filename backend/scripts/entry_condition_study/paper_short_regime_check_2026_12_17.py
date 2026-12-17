"""가상매매 상위 SHORT 규칙이 「시장이 내려서」인지 「규칙이 좋아서」인지 — 상승장·하락장 나눠 무작위 SHORT 와 비교 (2026-12-17 사장님
「지금까지 차트분석과 가상매매 또는 실매매를 모두 분석해서 성공하는 로직을 만들어줘 지금로직를 수정보완하면 더좋고」). 연구 전용 — 주문 없음.

자료: cache_15m_vision — 큰 종목 40개 · 15분봉 2024-11 ~ 2026-10 (상승장·하락장 모두 포함).
규칙: 운영 판정 함수 그대로 — bb_wave.evaluate(…, "SHORT") · triple_ma.evaluate(…, "SHORT") (가상매매 bbwave_short_15m · trima_short_15m).
청산(Claude가 정함 — 가상 엔진과 다름): 손절 = 규칙의 stop · 익절 = 손절폭 2배 · 최대 24시간 · 2배 · 비용 ROI −0.4 · 종목당 2시간 쿨다운.
비교: 신호마다 같은 종목·같은 달의 무작위 봉에서 같은 손절폭·익절로 SHORT → edge = 규칙 − 무작위.
장세: 그 달 40종목 평균 등락(월초→월말) 으로 하락(<−5%) · 보합 · 상승(>+5%).
"""
from __future__ import annotations

import csv
import glob
import json
import os
import random
import sys
from collections import defaultdict
from datetime import datetime, timezone

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.abspath(os.path.join(HERE, "..", "..")))
from app.services import bb_wave as BW, triple_ma as TM  # noqa: E402

RULES = {"bbwave_short_15m": BW, "trima_short_15m": TM}
FEE = 0.4


def load(sym):
    rows = []
    for f in sorted(glob.glob(os.path.join(HERE, "cache_15m_vision", f"{sym}-15m-*.csv"))):
        with open(f) as fh:
            r = csv.reader(fh); next(r, None)
            rows += [[int(x[0]), float(x[1]), float(x[2]), float(x[3]), float(x[4]), float(x[5])] for x in r if x and x[0].isdigit()]
    rows.sort(key=lambda x: x[0])
    return rows


def month(ms):
    return datetime.fromtimestamp(ms / 1000, timezone.utc).strftime("%Y-%m")


def sim(o, h, l, c, i, slp, tpp):
    e = c[i]; sl = e * (1 + slp); tp = e * (1 - tpp); n = len(c)
    for j in range(i + 1, min(n, i + 97)):
        if o[j] >= sl: return (e - o[j]) / e * 200 - FEE
        if h[j] >= sl: return (e - sl) / e * 200 - FEE
        if l[j] <= tp: return (e - tp) / e * 200 - FEE
    j = min(n - 1, i + 96)
    return (e - c[j]) / e * 200 - FEE


if __name__ == "__main__":
    syms = sorted({os.path.basename(f).split("-15m-")[0] for f in glob.glob(os.path.join(HERE, "cache_15m_vision", "*.csv"))})
    rnd = random.Random(11)
    mret = defaultdict(list); trades = []
    for s in syms:
        bars = load(s)
        if len(bars) < 2000:
            continue
        o, h, l, c = (np.array([b[k] for b in bars]) for k in (1, 2, 3, 4))
        ms = [month(b[0]) for b in bars]
        idx_by_m = defaultdict(list)
        for i, m in enumerate(ms):
            idx_by_m[m].append(i)
        for m, ix in idx_by_m.items():
            mret[m].append(c[ix[-1]] / o[ix[0]] - 1)
        for name, mod in RULES.items():
            cache = {}; p = mod.params_from(); last = -99
            for j in range(260, len(bars) - 2):
                if j - last < 8:
                    continue
                ok, d = mod.evaluate(bars, j, "SHORT", p, cache)
                if not ok:
                    continue
                slp = abs(float(d.get("stop") or 0) - c[j]) / c[j]
                if not (0.002 < slp < 0.08):
                    continue
                last = j
                r = sim(o, h, l, c, j, slp, 2 * slp)
                k = rnd.choice(idx_by_m[ms[j]]); k = min(max(k, 1), len(c) - 2)
                b = sim(o, h, l, c, k, slp, 2 * slp)
                trades.append((name, ms[j], r, b))
        print(s, len(trades), flush=True)
    reg = {m: (float(np.mean(v))) for m, v in mret.items()}
    lab = lambda m: "하락" if reg[m] < -0.05 else ("상승" if reg[m] > 0.05 else "보합")
    out = {}
    for name in RULES:
        out[name] = {}
        for g in ("하락", "보합", "상승", "전체"):
            sel = [t for t in trades if t[0] == name and (g == "전체" or lab(t[1]) == g)]
            if not sel:
                continue
            r = [t[2] for t in sel]; b = [t[3] for t in sel]; e = [x - y for x, y in zip(r, b)]
            bs = sorted(float(np.mean([rnd.choice(e) for _ in e])) for _ in range(1000))
            out[name][g] = {"n": len(sel), "달": len({t[1] for t in sel}), "규칙": round(float(np.mean(r)), 2), "무작위": round(float(np.mean(b)), 2),
                            "edge": round(float(np.mean(e)), 2), "edge90": [round(bs[50], 2), round(bs[949], 2)],
                            "승률": round(100 * sum(x > 0 for x in r) / len(r), 1)}
            print(name, g, out[name][g], flush=True)
        bym = defaultdict(list)
        for t in trades:
            if t[0] == name:
                bym[t[1]].append(t[2] - t[3])
        out[name]["edge플러스달"] = f"{sum(np.mean(v) > 0 for v in bym.values())}/{len(bym)}"
        print(name, "edge 플러스 달", out[name]["edge플러스달"])
    json.dump({"made": "2026-12-17", "regime": {m: round(v, 3) for m, v in sorted(reg.items())}, "res": out},
              open(os.path.join(HERE, "paper_short_regime_check_2026_12_17.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
