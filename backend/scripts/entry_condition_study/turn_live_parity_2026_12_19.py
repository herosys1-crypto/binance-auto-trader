"""Fix 569 운영 판정(app/services/turn_peak.signals · 마감 4시간봉 300개 창) ↔ 연구 판정(turn_peak_short.turn · zone_ab_short.zone_a · 전체 기록) 신호 일치. 주문 없음."""
from __future__ import annotations
import os, sys
from multiprocessing import Pool
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..")))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import rebuild_harness_2026_12_17 as RH  # noqa: E402
from rebuild_vsx_2026_12_17 import bars4  # noqa: E402
import turn_peak_short_2026_12_19 as TP  # noqa: E402
import zone_ab_short_2026_12_19 as ZA  # noqa: E402
from app.services import pump_flip as PF, turn_peak as T  # noqa: E402


def one(sym):
    z = RH.load(sym)
    if z is None:
        return (0, 0, 0, 0)
    t4, v4 = bars4(*z)
    if len(t4) < 400:
        return (0, 0, 0, 0)
    b4 = PF.indicators([{"t": int(tt), "o": r[0], "h": r[1], "l": r[2], "c": r[3]} for tt, r in zip(t4, v4)])
    ex = TP.extras(v4)
    raw = [{"t": int(tt), "o": r[0], "h": r[1], "l": r[2], "c": r[3], "v": r[4]} for tt, r in zip(t4, v4)]
    agree = dis = n_r = n_l = 0
    for i in range(300, len(b4)):
        r = {"T": TP.turn(b4, i, ex, 1.5, True), "A": ZA.zone_a(b4, i, ex)}
        if not (r["T"] or r["A"]):
            # 운영 판정은 비싸서 연구 신호 근처만 + 무작위 1/50
            if i % 50:
                continue
        l = T.signals(raw[i - 299:i + 1])
        for k in "TA":
            n_r += r[k]; n_l += k in l
            if r[k] == (k in l):
                agree += r[k]
            else:
                dis += 1
    return (agree, dis, n_r, n_l)


if __name__ == "__main__":
    with Pool(max(2, os.cpu_count() - 1)) as pl:
        res = pl.map(one, RH.symbols()[::3], chunksize=4)
    a, d, nr, nl = (sum(x[k] for x in res) for k in range(4))
    print(f"연구 신호 {nr} · 운영 신호 {nl} · 둘 다 {a} · 불일치 {d} · 일치율 {a / max(1, nr):.3f}")
