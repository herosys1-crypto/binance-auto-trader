"""Fix 558 극단적 이탈 SHORT 그림자 — 갈래 정의 · 막 마감한 4시간봉 신호 · 1시간봉 청산 재생 (순수 함수, 주문 없음).

갈래(백테스트 Fix 557 에서 학습 기간으로 고른 설정 그대로 — xds_result_2026_12_15.md 2절):
  xdsA  후보  A 공격형 · 표본72 · 손익비 필터 끔 · 소진 항목 「볼밴 상단 재진입」 이 켜진 신호만 (5절에서 학습·검증 둘 다 개선한 조건)
  xdsA0 비교  A 공격형 · 표본72 · 손익비 필터 끔 (위 조건 없음)
  xdsB  비교  B 확인형 · 표본77 · 손익비 필터 끔 (시험 기간 마이너스 — 비교용)
  xdsC  후보  C 추세 확인형 · 표본44 · 손익비 필터 끔 · 꼬리(고가) 기준 과열
진입 = 신호 봉 다음 4시간봉 시가(슬리피지 반영) · 손절 = 이벤트 고가 + ATR14 × stop_atr · 청산 = risk.simulate (사다리 1R/2R/3R · 추적 · 시간 손절 · 펀딩).
운영 차이(백테스트 대비): 펀딩 기록을 받지 않아 「극단적 음수 펀딩」 필터는 쓰지 않고, 청산 재생 펀딩은 기본값(SHORT −0.03%/일) · 지표 창 300봉(이벤트 상태가 창 앞쪽에서 달라질 수 있음 → scripts/…/xds_live_parity 로 일치율 측정)."""
from __future__ import annotations

import copy

import numpy as np

from . import config as XC, engine as XE, indicators as XI, risk as XR

H1 = 3_600_000
H4 = 4 * H1
MIN_BARS = 120          # 백테스트와 같은 최소 4시간봉 수
BTC_LAG = 6             # BTC 24시간 수익률 = 4시간봉 6개 전 종가 대비 (백테스트 btc_ret24 와 같음)

_OV72 = {"strategies": {"A": {"peak_overheat": 60, "exhaustion": 75, "hist_decline": 30, "rsi_drop": 10, "wick": 0.6},
                        "B": {"peak_overheat": 60, "exhaustion": 75, "hist_decline": 30}, "C": {"peak_overheat": 60, "exhaustion": 75}},
         "gates": {"vr_peak_min": 10, "rsi6_peak_min": 85, "cci_peak_min": 200, "mid_gap_peak_min": 5},
         "exhaustion": {"rsi_drop": 10, "macd_decline_pct": 30, "macd_down_bars": 1, "cci_drop": 150, "obv_retr_pct": 40, "wick": 0.6},
         "risk": {"stop_atr": 0.5}, "filters": {"min_rr": 0}, "event_hours": 48, "state": {"overheated": 60}}
_OV77 = {"strategies": {"A": {"peak_overheat": 90, "exhaustion": 65, "hist_decline": 30, "rsi_drop": 20, "wick": 0.3},
                        "B": {"peak_overheat": 90, "exhaustion": 65, "hist_decline": 30}, "C": {"peak_overheat": 90, "exhaustion": 65}},
         "gates": {"vr_peak_min": 3, "rsi6_peak_min": 75, "cci_peak_min": 150, "mid_gap_peak_min": 5},
         "exhaustion": {"rsi_drop": 20, "macd_decline_pct": 30, "macd_down_bars": 1, "cci_drop": 150, "obv_retr_pct": 40, "wick": 0.3},
         "risk": {"stop_atr": 0.3}, "filters": {"min_rr": 0}, "event_hours": 72, "state": {"overheated": 60}}
_OV44 = {"strategies": {"A": {"peak_overheat": 60, "exhaustion": 50, "hist_decline": 30, "rsi_drop": 20, "wick": 0.4},
                        "B": {"peak_overheat": 60, "exhaustion": 50, "hist_decline": 30}, "C": {"peak_overheat": 60, "exhaustion": 50}},
         "gates": {"vr_peak_min": 2, "rsi6_peak_min": 80, "cci_peak_min": 150, "mid_gap_peak_min": 5},
         "exhaustion": {"rsi_drop": 20, "macd_decline_pct": 30, "macd_down_bars": 4, "cci_drop": 50, "obv_retr_pct": 30, "wick": 0.4},
         "risk": {"stop_atr": 1.0}, "filters": {"min_rr": 0}, "event_hours": 48, "state": {"overheated": 60}, "wick_based_extension": True}

# 갈래 → (전략, 설정 덮어쓰기, 필요한 소진 항목 또는 None)
ARMS: dict[str, tuple[str, dict, str | None]] = {
    "xdsA": ("A", _OV72, "bb_reentry"),
    "xdsA0": ("A", _OV72, None),
    "xdsB": ("B", _OV77, None),
    "xdsC": ("C", _OV44, None),
}
LOUD = ("xdsA", "xdsC")          # 텔레그램은 후보 갈래만
MODES = tuple(ARMS)


def arm_cfg(arm: str) -> dict:
    """갈래 설정 — 백테스트와 같은 config.load(덮어쓰기). 모드는 paper 로 고정(실주문 모드 없음)."""
    cfg = XC.load(copy.deepcopy(ARMS[arm][1]))
    cfg["mode"] = "paper"
    return cfg


def _arrays(bars: list[dict]):
    t = np.array([b["t"] for b in bars], dtype=np.int64)
    a = np.array([[b["o"], b["h"], b["l"], b["c"], b["v"]] for b in bars], dtype=float)
    return t, a


def btc_ret24(t4: np.ndarray, btc_close: dict[int, float]) -> np.ndarray:
    c = np.array([btc_close.get(int(x), np.nan) for x in t4]); p = np.array([btc_close.get(int(x) - BTC_LAG * H4, np.nan) for x in t4])
    with np.errstate(divide="ignore", invalid="ignore"):
        return c / p - 1


def last_bar_signals(bars4: list[dict], btc_close: dict[int, float]) -> dict[str, dict]:
    """마감된 4시간봉(오름차순·연속) → 맨 끝 봉에서 막 나온 갈래별 신호 {arm: {stop, atr, event_high, …}}. 막힌 신호·다른 봉 신호는 뺀다."""
    if len(bars4) < MIN_BARS:
        return {}
    t4, a = _arrays(bars4)
    ext = {"btc_ret24": btc_ret24(t4, btc_close)}                 # 펀딩 기록 없음 → 「극단적 음수 펀딩」 필터 생략(문서 참고)
    last = len(t4) - 1
    X: dict[bool, dict] = {}
    runs: dict[str, list] = {}
    out: dict[str, dict] = {}
    for arm, (st, ov, flag) in ARMS.items():
        cfg = arm_cfg(arm); wb = bool(cfg["wick_based_extension"])
        if wb not in X:
            X[wb] = XI.compute(*a.T, wick_based=wb)
        key = repr(sorted(ov.items(), key=lambda kv: kv[0]))
        if key not in runs:
            runs[key] = XE.run(X[wb], t4, cfg, ext)[0]
        for s in runs[key]:
            if s["i"] != last or s["strategy"] != st or s["blocked"]:
                continue
            if flag and not s["exh_flags"].get(flag):
                continue
            atr = float(s["atr"])
            if not atr > 0:
                continue
            out[arm] = {"signal_ts": int(t4[last]), "event_high": float(s["event_high"]), "atr": atr,
                        "stop": float(s["event_high"]) + atr * cfg["risk"]["stop_atr"],
                        "peak_overheat": float(s["peak_overheat"]), "exhaustion": float(s["exhaustion"])}
            break
    return out


def entry_check(arm: str, open_px: float, stop: float) -> dict:
    """진입 시가에서 수량·청산가 확인 (risk.size 와 같은 규칙) — ok 가 아니면 그림자 행도 열지 않는다(백테스트와 같음)."""
    cfg = arm_cfg(arm)
    return XR.size(open_px * (1 - cfg["risk"]["slippage"]), stop, cfg)


def replay(arm: str, entry_ts: int, stop: float, atr: float, hours: list[dict]) -> dict | None:
    """진입 봉부터의 1시간봉(오름차순·연속, 첫 봉 = entry_ts) → 결과 또는 None(아직 열림·자료 부족).
    roi = 손익 / 증거금 × 100 (레버리지·수수료·슬리피지·펀딩 반영) · R = 손익 / 위험 예산."""
    if not hours or hours[0]["t"] != entry_ts:
        return None
    cfg = arm_cfg(arm)
    t1, a1 = _arrays(hours)
    r = XR.simulate(t1, a1, 0, float(a1[0, 0]), stop, atr, cfg, None)
    if r is None or "skip" in r:
        return None
    margin = r["qty"] * r["entry"] / cfg["risk"]["leverage"]
    px = r["fills"][-1][1] if r["fills"] else float(a1[-1, 3])
    return {"why": r["why"], "px": float(px), "t": int(r["exit_t"]), "roi": r["pnl"] / margin * 100, "R": float(r["R_mult"]),
            "tp_hits": int(r["tp_hits"]), "liquidated": bool(r["liquidated"])}
