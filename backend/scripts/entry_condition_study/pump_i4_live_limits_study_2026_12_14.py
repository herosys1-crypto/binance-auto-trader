"""Fix 544 — 지표 합의 실주문의 동시 보유 수·누적 손실 멈춤을 24개월 재생으로 고른다. 연구 전용(주문 없음). 증거금 1,000 · 2배."""
import pump_confirm_indicator_study_2026_12_14 as I
from pump_confirm_indicator_study_2026_12_14 import C, P0, trades, cond, prep, cap
t = trades(prep(C.sigs(P0)), cond(.03, "둘다", 4), ("tp", .08, .40))
M = 1000.0


def held_loss(v):
    """동시에 들고 있던 최대 수 · 멈춤 발동 전까지의 합."""
    ev = sorted([(z["T"], 1) for z in v] + [(z["out"], -1) for z in v], key=lambda e: (e[0], e[1])); n = m = 0
    for _, d in ev: n += d; m = max(m, n)
    return m


def with_stop(v, limit, peak=False):
    """닫힌 손익 누적이 −limit 밑이면 그 뒤 새 진입을 막는다(peak=True 면 고점 대비). 사람이 풀지 않는다고 본다."""
    done = []; kept = []; hit = None
    for z in sorted(v, key=lambda z: z["T"]):
        c = [p for o, p in sorted(done) if o <= z["T"]]; s = hi = 0.0; trip = False
        for p in c:
            s += p; hi = max(hi, s); trip = trip or (s - (hi if peak else 0)) < -limit
        if trip: hit = hit or z["T"]; break
        kept.append(z); done.append((z["out"], z["p2"]))
    return kept, hit


if __name__ == "__main__":
    for n in (1, 2, 3, 5):
        v = cap(t, n); print(f"동시 {n}: {len(v)}번 승 {sum(z['p2']>0 for z in v)/len(v)*100:.1f}% 합 {sum(z['p2'] for z in v):+.0f} 실제 최대 동시 {held_loss(v)}")
    for pk in (False, True):
        for k in (1, 1.5, 2, 2.5, 3):
            for nm, u in (("전체", cap(t, 3)), ("앞", cap([z for z in t if z["per"] == "old"], 3)), ("뒤", cap([z for z in t if z["per"] == "new"], 3))):
                q, hit = with_stop(u, k * .8 * M, pk); print("고점 대비" if pk else "누적", f"진 거래 {k}번치 {nm}: {len(q)}/{len(u)}번 합 {sum(z['p2'] for z in q):+.0f} {'멈춤' if hit else '안 멈춤'}", end=" | ")
            print()
