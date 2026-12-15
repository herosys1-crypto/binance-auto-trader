"""Fix 558 그림자 워커 ↔ Fix 557 백테스트 일치 측정 — 운영처럼 「마감 4시간봉 300개 창 + 맨 끝 봉만」 판정한 신호가
전 기간 한 번에 돌린 백테스트 신호와 같은지 (갈래별 일치·놓침·추가), 청산 재생 결과가 같은지. 주문 없음.
실행: py -3.14 -X utf8 xds_live_parity_2026_12_15.py [종목 수 기본 60]"""
from __future__ import annotations

import os, sys
from collections import Counter

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, os.path.join(HERE, "..", ".."))
import xds_backtest_2026_12_15 as B  # noqa: E402
from app.services.xds import engine as XE, indicators as XI, risk as XR, shadow as XS  # noqa: E402


def main(n_sym: int) -> None:
    syms = sorted(f[:-5] for f in os.listdir(os.path.join(HERE, "cache_1h_all")) if f.endswith("USDT.json"))
    syms = [s for s in syms if s != "BTCUSDT"][::max(1, len(syms) // n_sym)][:n_sym]
    bt, ba = B.load("BTCUSDT"); b4t, b4, _ = B.to4h(bt, ba); btc_close = dict(zip(b4t.tolist(), b4[:, 3].tolist()))
    C = Counter(); bad = []
    for sym in syms:
        t1, a1 = B.load(sym)
        t4, a4, first = B.to4h(t1, a1)
        if len(t4) < 400:
            continue
        ext = {"btc_ret24": XS.btc_ret24(t4, btc_close)}
        full: dict[str, set] = {}
        for arm, (st, ov, flag) in XS.ARMS.items():
            cfg = XS.arm_cfg(arm)
            sig = XE.run(XI.compute(*a4.T, wick_based=bool(cfg["wick_based_extension"])), t4, cfg, ext)[0]
            full[arm] = {s["i"] for s in sig if s["strategy"] == st and not s["blocked"] and (not flag or s["exh_flags"].get(flag))}
        live: dict[str, set] = {a: set() for a in XS.ARMS}
        bars = [{"t": int(t4[k]), "o": a4[k, 0], "h": a4[k, 1], "l": a4[k, 2], "c": a4[k, 3], "v": a4[k, 4]} for k in range(len(t4))]
        for i in range(XS.MIN_BARS + 60, len(t4)):
            w = bars[max(0, i - 299):i + 1]
            if not all(w[k]["t"] - w[k - 1]["t"] == XS.H4 for k in range(1, len(w))):
                continue
            for arm, s in XS.last_bar_signals(w, btc_close).items():
                live[arm].add(i)
                if i in full[arm] and i + 1 < len(t4) and int(t4[i + 1]) == int(t4[i]) + XS.H4:          # 청산 재생 비교
                    k0 = int(first[i + 1]); hrs = [{"t": int(t1[k]), "o": a1[k, 0], "h": a1[k, 1], "l": a1[k, 2], "c": a1[k, 3], "v": a1[k, 4]}
                                                   for k in range(k0, min(len(t1), k0 + 11 * 24))]
                    z = XS.replay(arm, int(t1[k0]), s["stop"], s["atr"], hrs)
                    cfg = XS.arm_cfg(arm)
                    ref = XR.simulate(t1, a1, k0, float(a1[k0, 0]), s["stop"], s["atr"], cfg, None)     # 백테스트와 같은 호출(펀딩 기본값)
                    if z is not None and ref is not None and "skip" not in ref:
                        C["replay"] += 1
                        if (z["why"], z["t"]) != (ref["why"], ref["exit_t"]) or abs(z["R"] - ref["R_mult"]) > 1e-9:
                            C["replay_diff"] += 1; bad.append((sym, arm, "재생", z["why"], ref["why"]))
        for arm in XS.ARMS:
            rng = {i for i in full[arm] if i >= XS.MIN_BARS + 60}
            C[(arm, "both")] += len(rng & live[arm]); C[(arm, "bt_only")] += len(rng - live[arm]); C[(arm, "live_only")] += len(live[arm] - rng)
            if rng ^ live[arm]:
                bad.append((sym, arm, sorted(rng - live[arm])[:3], sorted(live[arm] - rng)[:3]))
    print("종목", len(syms))
    for arm in XS.ARMS:
        b, x, y = C[(arm, "both")], C[(arm, "bt_only")], C[(arm, "live_only")]
        print(f"{arm}: 일치 {b} · 백테스트만 {x} · 운영만 {y} · 일치율 {b / max(1, b + x + y) * 100:.1f}%")
    print("청산 재생 비교", C["replay"], "· 불일치", C["replay_diff"])
    for z in bad[:10]:
        print("불일치", z)


if __name__ == "__main__":
    main(int(sys.argv[1]) if len(sys.argv) > 1 else 60)
