"""Fix 544 — 강제청산 앞 멈춤(청산가 3% 앞)이 손절 40% 를 앞당길 때 성적이 어떻게 변하나. 연구 전용.
종목별 유지증거금률을 모르므로 전 종목에 같은 청산 거리를 준 최악 가정. 42.8% = 운영 실측 중 가장 가까운 정상값 · 35.6% = 펀딩비로 줄어든 실측값."""
import pump_confirm_indicator_study_2026_12_14 as I
from pump_confirm_indicator_study_2026_12_14 import C, P0, trades, cond, prep, show
if __name__ == "__main__":
    b, c0 = prep(C.sigs(P0)), cond(.03, "둘다", 4)
    for liq in (None, .48, .428, .39, .356):
        sl = .40 if liq is None else min(.40, (1 + liq) * .97 - 1)
        show(f"청산거리 {liq or '-'} → 손절 {sl*100:.1f}%", trades(b, c0, ("tp", .08, sl)))
