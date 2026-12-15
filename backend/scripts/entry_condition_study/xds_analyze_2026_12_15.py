"""Fix 557 결과 분석 — xds_trades_2026_12_15.json → 설정별 성적 · 학습에서 고른 설정의 검증·시험 · 워크포워드 · 대조 · 오진입 분석.
실행: py -3.14 -X utf8 xds_analyze_2026_12_15.py → xds_result_2026_12_15.md"""
from __future__ import annotations

import json, os, random, sys
from collections import defaultdict

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, HERE)
import xds_backtest_2026_12_15 as B  # noqa: E402
from app.services.xds import config as XC  # noqa: E402

MIN_N = 30
CAND = {  # 오진입 개선 후보 조건 (거래를 남기는 조건)
    "최고 과열 ≥85": lambda z: (z["f"]["peak_overheat"] or 0) >= 85,
    "소진 ≥85": lambda z: (z["f"]["exhaustion"] or 0) >= 85,
    "RSI6 최고 ≥85": lambda z: (z["f"]["rsi6_peak"] or 0) >= 85,
    "MACD 감소 ≥50%": lambda z: (z["f"]["hist_decline"] or 0) >= 50,
    "이벤트 거래량 ≥10배": lambda z: (z["f"]["vr_peak"] or 0) >= 10,
    "중심선 이격 최고 ≥20%": lambda z: (z["f"]["mid_gap_peak"] or 0) >= 20,
    "24봉 급등 ≤100%": lambda z: (z["f"]["pump_24"] if z["f"]["pump_24"] is not None else 0) <= 100,
    "상단 재진입 포함": lambda z: "bb_reentry" in z["f"]["flags"],
    "이전 봉 저점 이탈 포함": lambda z: "prev_low_break" in z["f"]["flags"],
    "OBV 되돌림 포함": lambda z: "obv_retr" in z["f"]["flags"],
    "고점 뒤 2봉 이상": lambda z: z["delay"] >= 2,
    "손절 거리 ≤15%": lambda z: z["stop_pct"] <= 15,
}


def fmt(m):
    if not m or not m.get("n"):
        return "0건"
    return (f"{m['n']}건 승 {m['win']}% PF {m['pf']} 건당 {m['exp']:+.1f}({m['expR']:+.3f}R) 합 {m['net']:+,.0f} MDD {m['mdd']:,.0f}"
            f" · 오탐 {m['false']}% · 청산 {m['liq']} · 펀딩 {m['fund']:+,.0f}")


def best(tr_by, keys, cut):
    """학습(청산 시각 < cut)에서 n≥MIN_N · 건당 R 최대인 설정."""
    sc = []
    for k in keys:
        m = B.metrics([z for z in tr_by[k] if z["x"] < cut])
        if m["n"] >= MIN_N:
            sc.append((m["expR"], k))
    return max(sc)[1] if sc else None


if __name__ == "__main__":
    J = json.load(open(os.path.join(HERE, "xds_trades_2026_12_15.json"))); V = J["variants"]; T = J["trades"]
    by = defaultdict(list)
    for z in T:
        by[(z["v"], z["st"])].append(z)
    L = ["# Fix 557 극단적 이탈 SHORT 백테스트 2026-12-15", "",
         f"거래 {len(T):,}건 · 설정 {len(V)}가지 × 전략 A/B/C · 위험 예산 1건 50 USDT(자본 10,000 × 0.5%) · 학습 ~2025-08 / 검증 2025-09~2026-02 / 시험 2026-03~", ""]
    L += ["## 1. 기본·비교 설정 (전 기간 · 학습 · 검증 · 시험)", ""]
    for vi in range(7):
        for st in "ABC":
            tr = by[(vi, st)]
            L.append(f"- **{V[vi]} · {st}** 전체 {fmt(B.metrics(tr))}")
            L.append(f"  - 학습 {fmt(B.metrics(B.seg(tr, None, B.TRAIN_END)))} | 검증 {fmt(B.metrics(B.seg(tr, B.TRAIN_END, B.VALID_END)))} | 시험 {fmt(B.metrics(B.seg(tr, B.VALID_END)))}")
    L += ["", "## 2. 학습에서 고른 설정 → 검증 → 시험 (한 번)", ""]
    chosen = {}
    for st in "ABC":
        keys = [(vi, st) for vi in range(len(V))]
        k = best(by, keys, B.TRAIN_END)
        if k is None:
            L.append(f"- {st}: 학습에서 {MIN_N}건 넘는 설정 없음"); continue
        chosen[st] = k; tr = by[k]
        L.append(f"- **{st}** 고른 설정 = {V[k[0]]}")
        L.append(f"  - 학습 {fmt(B.metrics(B.seg(tr, None, B.TRAIN_END)))}")
        L.append(f"  - 검증 {fmt(B.metrics(B.seg(tr, B.TRAIN_END, B.VALID_END)))}")
        L.append(f"  - 시험 {fmt(B.metrics(B.seg(tr, B.VALID_END)))}")
        top = sorted(((B.metrics([z for z in by[q] if z['x'] < B.TRAIN_END]), q) for q in keys), key=lambda x: -(x[0].get("expR") or -9) if x[0].get("n", 0) >= MIN_N else 9)[:5]
        L.append("  - 학습 상위 5개의 검증 건당 R: " + " · ".join(f"{V[q[0]][:6]} {B.metrics(B.seg(by[q], B.TRAIN_END, B.VALID_END)).get('expR')}" for _, q in top))
    L += ["", "## 3. 워크포워드 (앞 구간에서 고르고 다음 4개월에 적용, 고정 시작)", ""]
    for st in "ABC":
        keys = [(vi, st) for vi in range(len(V))]; got = []; line = []
        for a, b in B.FOLDS:
            k = best(by, keys, a)
            if k is None:
                line.append("표본 부족"); continue
            seg = B.seg(by[k], a, b); got += seg; m = B.metrics(seg)
            line.append(f"{V[k[0]][:6]}→{m.get('n', 0)}건 {m.get('net', 0):+,.0f}")
        L.append(f"- **{st}** " + " | ".join(line) + f" ⇒ 합계 {fmt(B.metrics(got))}")
    L += ["", "## 4. 대조 — 같은 시각 아무 코인 SHORT(같은 손절 거리·같은 사다리)", ""]
    D = {}
    need = {z["sym"] for k in chosen.values() for z in by[k]}
    import glob
    allsym = sorted({os.path.basename(p)[:-5] for d in ("cache_1h_old", "cache_1h_all") for p in glob.glob(os.path.join(HERE, d, "*.json"))} - {"BTCUSDT"})
    rng = random.Random(7)
    for s in allsym:
        D[s] = B.load(s)
    for st, k in chosen.items():
        cfg = XC.load(B.variants(len(V) - 7)[k[0]][1])
        bl = B.baseline(by[k], D, cfg, rng)
        L.append(f"- **{st}** 신호 {fmt(B.metrics(by[k]))}")
        L.append(f"  - 대조 {fmt(B.metrics(bl))}")
        L.append(f"  - 시험 기간만: 신호 {fmt(B.metrics(B.seg(by[k], B.VALID_END)))} / 대조 {fmt(B.metrics(B.seg(bl, B.VALID_END)))}")
    L += ["", "## 5. 오진입(첫 익절 전 손절) 분석과 조건별 개선 — 고르기는 학습·검증만, 시험은 고른 조건에 한 번 대 본 결과", ""]
    for st, k in chosen.items():
        tr = by[k]; lose = [z for z in tr if z["tp"] == 0]; win = [z for z in tr if z["tp"] > 0]
        L.append(f"### {st} ({V[k[0]][:30]}) 오진입 {len(lose)} / {len(tr)}")
        for f in ("peak_overheat", "exhaustion", "rsi6_peak", "hist_decline", "vr_peak", "mid_gap_peak", "pump_24", "upper_wick"):
            a = [z["f"][f] for z in lose if z["f"][f] is not None]; b = [z["f"][f] for z in win if z["f"][f] is not None]
            if a and b:
                L.append(f"- {f}: 오진입 중앙 {np.median(a):.2f} · 익절 중앙 {np.median(b):.2f}")
        cont = np.mean([z["mae"] > z["stop_pct"] for z in lose]) * 100 if lose else 0
        L.append(f"- 오진입 중 진입 뒤 손절선 넘어 더 오른 비율 {cont:.0f}% (= 급등 지속형)")
        L.append("")
        L.append("| 조건 | 학습 전→후 (건·R) | 검증 전→후 | 선택(학습·검증 둘 다 개선·각 10건↑) | 시험 전→후 (선택된 것만 의미) |")
        L.append("|---|---|---|---|---|")
        P = [B.seg(tr, None, B.TRAIN_END), B.seg(tr, B.TRAIN_END, B.VALID_END), B.seg(tr, B.VALID_END)]
        M0 = [B.metrics(p) for p in P]
        for nm, fn in CAND.items():
            M1 = [B.metrics([z for z in p if fn(z)]) for p in P]
            ok = all((M1[q].get("expR") if M1[q].get("expR") is not None else -9) > (M0[q].get("expR") if M0[q].get("expR") is not None else -9)
                     and M1[q].get("n", 0) >= 10 for q in (0, 1))
            cell = lambda q: f"{M0[q].get('n', 0)}·{M0[q].get('expR')} → {M1[q].get('n', 0)}·{M1[q].get('expR')}"   # noqa: E731
            L.append(f"| {nm} | {cell(0)} | {cell(1)} | {'선택' if ok else '-'} | {cell(2) if ok else '(안 봄)'} |")
        L.append("")
    open(os.path.join(HERE, "xds_result_2026_12_15.md"), "w", encoding="utf-8").write("\n".join(L) + "\n")
    print("\n".join(L))
