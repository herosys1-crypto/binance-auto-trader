"""트레일링 넓히기 사전 연구 (2026-12-07 사장님 「그림자로 트레일링 넓히는 규칙 만들어줘」 — POWER #4527 이 트레일링으로 0.0946 청산 뒤 0.208).

질문: 실제 TRAILING_TP 청산 뒤에도 트레일링 폭을 넓혀 들고 있었다면(가격 고점 대비 W%) 남은 물량이 더 나았나?
      청산 직전 1H 거래대금이 평소(앞 20일 1H 평균)의 몇 배였는지(급증 배수)로 나눠 본다.
표본: 운영 알림 「TRAILING_TP 익절 체결」 전부(trailing_exits_2026_12_07.json — 운영 DB 읽기로 뽑음, 종목·시각·청산가·방향·레버리지).
방법: 청산 시각 다음 15분 봉부터 최대 7일. 시작 고점 = 청산가 × (1 ± 5/레버리지/100) (기본 되돌림 5 ROI%p 를 가격으로 되돌림).
      넓힌 트레일링: LONG 이면 고점 × (1 − W) 아래로 내려오면 그 값에 청산(같은 봉 고가·저가는 고가 먼저 갱신 — 보수적이지 않으니 15분 봉 오차 있음),
      7일 안에 안 나오면 마지막 종가. 결과 = (그림자 청산가 / 실제 청산가 − 1) × 방향 × 100 (가격 %, 레버리지 전).
출력: trailing_wide_study_2026_12_07_result.json + 표.
"""
from __future__ import annotations

import json
import os
import time
import urllib.request
from datetime import datetime

D = os.path.dirname(__file__)
M15, H1 = 900_000, 3_600_000
WS = (0.05, 0.10, 0.15, 0.20)
BANDS = ((20, 1e18, "≥20배"), (5, 20, "5~20배"), (0, 5, "<5배"))


def kl(sym, iv, start, lim):
    u = f"https://fapi.binance.com/fapi/v1/klines?symbol={sym}&interval={iv}&startTime={start}&limit={lim}"
    for _ in range(3):
        try:
            return json.load(urllib.request.urlopen(u, timeout=20))
        except Exception:  # noqa: BLE001
            time.sleep(2)
    return []


def main():
    ex = [x for x in json.load(open(os.path.join(D, "trailing_exits_2026_12_07.json"), encoding="utf-8"))
          if x.get("sym") and x.get("px") and x.get("side") in ("LONG", "SHORT")]
    rows = []
    for x in ex:
        t = int(datetime.fromisoformat(x["t"]).timestamp() * 1000)
        h = kl(x["sym"], "1h", t // H1 * H1 - 21 * 24 * H1, 505)
        b = kl(x["sym"], "15m", t // M15 * M15 + M15, 672)
        time.sleep(0.15)
        if len(h) < 200 or len(b) < 8:
            continue
        prev = [float(k[7]) for k in h if int(k[0]) + H1 <= t]
        if len(prev) < 100:
            continue
        surge = prev[-1] / max(1e-9, sum(prev[-481:-1]) / len(prev[-481:-1]))
        sg = 1 if x["side"] == "LONG" else -1
        lev = max(1, int(x.get("lev") or 1))
        res = {}
        for w in WS:
            pk = x["px"] * (1 + sg * 5 / lev / 100)
            out = None
            for k in b:
                hi, lo = float(k[2]), float(k[3])
                pk = max(pk, hi) if sg > 0 else min(pk, lo)
                stop = pk * (1 - sg * w)
                if (sg > 0 and lo <= stop) or (sg < 0 and hi >= stop):
                    out = stop
                    break
            out = out if out is not None else float(b[-1][4])
            res[str(w)] = round((out / x["px"] - 1) * sg * 100, 2)
        run = max(float(k[2]) for k in b) if sg > 0 else min(float(k[3]) for k in b)
        rows.append({"id": x["id"], "sym": x["sym"], "side": x["side"], "t": x["t"][:16], "px": x["px"], "surge": round(surge, 1),
                     "best_pct": round((run / x["px"] - 1) * sg * 100, 1), "w": res})
    summ = {}
    for lo, hi, name in BANDS:
        g = [r for r in rows if lo <= r["surge"] < hi]
        summ[name] = {"n": len(g), **{f"W{int(w * 100)}": {"avg": round(sum(r["w"][str(w)] for r in g) / max(1, len(g)), 2),
                                                          "win": round(sum(r["w"][str(w)] > 0 for r in g) / max(1, len(g)) * 100, 1),
                                                          "med": sorted(r["w"][str(w)] for r in g)[len(g) // 2] if g else None}
                                      for w in WS}}
    json.dump({"rows": rows, "summary": summ}, open(os.path.join(D, "trailing_wide_study_2026_12_07_result.json"), "w", encoding="utf-8"),
              ensure_ascii=False, indent=1)
    print("표본", len(rows))
    for k, v in summ.items():
        print(k, json.dumps(v, ensure_ascii=False))
    for r in sorted(rows, key=lambda r: -r["surge"])[:12]:
        print(r["t"], r["sym"], r["side"], "급증", r["surge"], "이후 최대", r["best_pct"], r["w"])


if __name__ == "__main__":
    main()
