"""Fix 557 위험 관리·청산 (기획서 12장) — 수량·청산가·분할 익절·추적 손절·시간 손절 · 수수료·슬리피지·펀딩비·강제청산.

진입은 신호 확정봉 다음 봉 시가(+불리한 슬리피지). 청산 판정은 하위 시간봉(1시간)으로, 한 봉에서 손절·익절이 둘 다 닿으면 손절 먼저(보수).
손절가 = 이벤트 고가 + ATR14 × stop_atr · R = 손절가 − 진입가 · 수량 = 위험 예산 / (R + 단위 비용) 를 수량 단위로 내림."""
from __future__ import annotations

import math

DAY = 86_400_000


def size(entry: float, stop: float, cfg: dict) -> dict:
    R = cfg["risk"]; r = stop - entry
    if not (entry > 0 and r > 0):
        return {"ok": False, "why": "손절가가 진입가 위가 아님"}
    unit_cost = entry * (2 * R["taker_fee"] + 2 * R["slippage"])
    budget = R["equity"] * R["risk_pct"] / 100
    qty = budget / (r + unit_cost)
    if R["qty_step"] > 0:
        qty = math.floor(qty / R["qty_step"] + 1e-9) * R["qty_step"]
    notional = qty * entry
    if qty <= 0 or notional < R["min_notional"]:
        return {"ok": False, "why": "최소 주문 미달"}
    lev = R["leverage"]; margin = notional / lev
    liq = entry * (1 + 1 / lev - R["mmr"])                       # 격리 SHORT 근사
    if liq < stop * (1 + R["liq_buffer"]):
        return {"ok": False, "why": "청산가가 손절가에 너무 가까움", "liq": liq}
    if margin > R["equity"]:
        return {"ok": False, "why": "증거금 부족"}
    return {"ok": True, "qty": qty, "notional": notional, "margin": margin, "liq": liq, "R": r, "budget": budget}


def simulate(t1, a1, k0: int, entry_raw: float, stop: float, atr: float, cfg: dict, funding=None, bar4h_ms: int = 4 * 3_600_000) -> dict | None:
    """t1/a1 = 1시간봉 시각·[o,h,l,c,v]. k0 = 진입 봉(그 시가에 진입). funding = {UTC 날짜 ms: 하루 펀딩 비율}(SHORT 는 양수면 받음)."""
    R = cfg["risk"]
    if k0 >= len(t1):
        return None
    entry = entry_raw * (1 - R["slippage"])                     # SHORT 시장가 = 불리하게 낮게
    z = size(entry, stop, cfg)
    if not z["ok"]:
        return {"skip": z["why"]}
    qty0 = z["qty"]; rem = qty0; r = z["R"]; pnl = -qty0 * entry * R["taker_fee"]; fills = []
    tps = [entry - m * r for m in R["tp_r"]]; parts = list(R["tp_part"]); ti = 0
    low = entry; hi = entry; trail = None; end_t = t1[k0] + R["hold_bars"] * bar4h_ms
    day = t1[k0] // DAY; fund_paid = 0.0; liquidated = False; why = None
    for j in range(k0, len(t1)):
        o, h, l = float(a1[j][0]), float(a1[j][1]), float(a1[j][2])
        if t1[j] // DAY != day:                                   # 하루 펀딩(전날 값) — 남은 명목 기준
            day = t1[j] // DAY
            f = (funding or {}).get(int((day - 1) * DAY), R["funding_default_daily"])
            fp = rem * o * f; pnl += fp; fund_paid += fp
        if o >= z["liq"]:                                         # 시가가 청산가 위로 건너뜀 = 강제청산 (시간 손절보다 먼저)
            pnl += -(z["margin"] * rem / qty0); fills.append(("강제청산", o, rem)); liquidated = True; why = "강제청산"; rem = 0; break
        if t1[j] >= end_t:
            px = o * (1 + R["slippage"]); pnl += rem * (entry - px) - rem * px * R["taker_fee"]; fills.append(("시간", px, rem)); why = "시간 손절"; rem = 0; break
        cur_stop = min(stop, trail) if trail is not None else stop
        if h >= cur_stop:
            px = max(o, cur_stop) * (1 + R["slippage"]); pnl += rem * (entry - px) - rem * px * R["taker_fee"]
            fills.append(("추적" if trail is not None and cur_stop < stop else "손절", px, rem))
            why = why or ("손절" if ti == 0 else "추적 손절" if trail is not None else "손절(익절 뒤)"); rem = 0; hi = max(hi, h); break
        hi = max(hi, h)
        while ti < len(tps) and l <= tps[ti]:
            q = qty0 * parts[ti]
            if R["qty_step"] > 0:                                      # 익절 수량도 거래소 수량 단위로 내림
                q = math.floor(q / R["qty_step"] + 1e-9) * R["qty_step"]
            q = min(q, rem); px = min(o, tps[ti]) if o < tps[ti] else tps[ti]
            pnl += q * (entry - px) - q * px * R["maker_fee"]; rem -= q; fills.append((f"TP{ti + 1}", px, q)); ti += 1
        low = min(low, l)
        if ti >= len(tps) and rem > 1e-12:
            trail = min(stop, low + R["trail_atr"] * atr) if trail is None else min(trail, low + R["trail_atr"] * atr)
        if rem <= 1e-12:
            why = "전부 익절"; break
    else:
        return None                                               # 자료 끝 — 결과 미정(제외)
    return {"pnl": pnl, "R_mult": pnl / z["budget"], "entry": entry, "stop": stop, "R": r, "qty": qty0, "liq": z["liq"],
            "fills": fills, "why": why, "rem_left": rem, "tp_hits": ti, "liquidated": liquidated, "funding": fund_paid,
            "mae_pct": (hi / entry - 1) * 100, "mfe_pct": (1 - low / entry) * 100, "exit_t": int(t1[j]), "budget": z["budget"]}
