"""🔻 Fix 587 4시간봉 약세 다이버전스 2단계 SHORT — 그림자(가상 기록) 판정. 주문·인스턴스·계정 코드를 import 하지 않는다.

사장님 지시(2026-12-21, verbatim): 「15분차트의 볼랜드밴드 상단에서 15% 이상 올라가면 숏포지션을 1000을 진입하고
진입후 +30%에 2단계 포지션 2000을 진입」 · 「레버리지 2배속으로 해줘」 · 「증거금 기준이고 익절·손절은 추천값으로 해줘」
→ 증거금 1000(포지션 2000) · +30% 에 증거금 2000 추가 · 레버리지 2.
추천값(Claude가 정함 — 2026-12-21 측정, 515종목·28건): 익절 = 평단 −25% · 손절 = 1차 진입가 +45% · 보유 7일 · 신호 유효 24시간.

규칙은 측정(sim2)과 같다 — 15분봉 한 개씩, 봉 안 순서는 불리하게(고가 먼저):
  진입: 신호 4시간봉 마감 뒤 유효 시간 안에 시작한 15분봉의 고가 ≥ (직전 마감 20봉 볼린저 상단 × 1.15) → 진입가 = max(그 값, 시가)
  그 봉부터(진입 봉 포함, k=0):
    ① 2단계: 아직 1단계뿐이고 고가 ≥ 1차 진입가 × 1.30 → 그 가격에 증거금 2000 추가
    ② 손절: 고가 ≥ 1차 진입가 × 1.45 → 그 가격에 전량
    ③ 청산(가정): 고가 ≥ 평단 × (1 + 1/레버 × 0.97) → 그 가격에 전량
    ④ 익절: 진입 봉이 아니고(k>0) 저가 ≤ 평단 × 0.75 → 그 가격에 전량 (진입 봉 저가는 진입 전일 수 있어 쓰지 않음)
    ⑤ 기한: k ≥ 보유 봉 수(7일 = 672봉) → 그 봉 종가에 전량
  손익(USDT) = Σ 포지션 × (진입가 − 청산가)/진입가 − 총 포지션 × 비용률(수수료 왕복 0.08% + 미끄러짐 0.10% 가정)
열린 포지션은 진입 당시 설정(pos["sp"])으로 끝까지 판정한다 — 보유 중 설정을 바꿔도 그 포지션 규칙은 그대로.
"""
from __future__ import annotations

import math
from dataclasses import asdict, dataclass, fields

from app.services import bdiv as D

FIX = "Fix587"
M15 = D.M15
# Redis 키 — 워커·화면 API 가 같이 쓴다
POS_KEY, DONE_KEY, CLOSED_KEY, EXIT_KEY, SUM_KEY, LOCK_KEY = (
    "bdiv:sh:pos:", "bdiv:sh:done:", "bdiv:sh:closed", "bdiv:sh:exit:", "bdiv:sh:sum", "bdiv:sh:lock")


@dataclass(frozen=True)
class SP:
    m1: float = 1000.0          # 1단계 증거금 USDT — 사장님
    m2: float = 2000.0          # 2단계 증거금 USDT — 사장님
    lev: int = 2                # 사장님
    add_pct: float = 30.0       # 1차 진입가 대비 +% 에 2단계 — 사장님
    tp_pct: float = 25.0        # 평단 대비 −% 익절 — Claude가 정함(측정 추천)
    sl_pct: float = 45.0        # 1차 진입가 대비 +% 손절 — Claude가 정함(측정 추천) · 0 = 손절 없음(측정 비교용, 설정으로는 못 넣음)
    hold_bars: int = 672        # 7일 × 96 — Claude가 정함(측정 추천)
    cost: float = 0.0018        # 왕복 수수료 + 미끄러짐 가정 — Claude가 정함(측정과 같음)


def _ok(x) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x) and x > 0


def _bar_ok(b) -> bool:
    """시각이 정수(bool 아님)이고 값이 유한 양수이며 저가 ≤ 시가·종가 ≤ 고가인 봉만."""
    if not (isinstance(b, dict) and all(_ok(b.get(k)) for k in ("o", "h", "l", "c"))
            and isinstance(b.get("t"), int) and not isinstance(b.get("t"), bool)):
        return False
    return b["l"] <= min(b["o"], b["c"]) and max(b["o"], b["c"]) <= b["h"]


def valid(sp: SP) -> bool:
    """설정이 판정 순서(2단계 → 손절 → 청산)와 맞는가 — 아니면 있을 수 없는 체결(청산 뒤 2단계·증거금보다 큰 손실)이 된다.
    ① 2단계 자리가 1단계 혼자의 청산 자리보다 아래 ② 손절 자리가 2단계 뒤 청산 자리보다 아래 ③ 손절 > 2단계 자리."""
    try:
        nums = (sp.m1, sp.m2, sp.add_pct, sp.tp_pct, sp.sl_pct, sp.cost)
        if not all(isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x) for x in nums):
            return False
        if not (isinstance(sp.lev, int) and not isinstance(sp.lev, bool) and 1 <= sp.lev <= 5
                and isinstance(sp.hold_bars, int) and not isinstance(sp.hold_bars, bool) and sp.hold_bars >= 1):
            return False
        if not (0 < sp.m1 <= 1e6 and 0 < sp.m2 <= 1e6 and 0 < sp.add_pct < sp.sl_pct <= 1000 and 0 <= sp.cost < 0.05
                and sp.cost < sp.tp_pct / 100 < 1 and sp.hold_bars <= 100_000):
            return False                                              # 익절이 비용보다 커야
        room = 0.97 / sp.lev
        e2 = 1 + sp.add_pct / 100
        avg2 = (sp.m1 + sp.m2) / (sp.m1 + sp.m2 / e2)                  # 1차 진입가 1 기준 2단계 뒤 평단
        if not (sp.add_pct / 100 < room and 1 + sp.sl_pct / 100 < avg2 * (1 + room)):
            return False
        legs = [(sp.m1 * sp.lev, 1.0), (sp.m2 * sp.lev, e2)]              # ④ 손절 손실(비용 포함) ≤ 총 증거금
        # ⑤ 1단계만 있을 때 2단계 자리 바로 아래에서 기한 정리돼도 손실 ≤ 1단계 증거금
        return pnl(legs, 1 + sp.sl_pct / 100, sp.cost) >= -(sp.m1 + sp.m2) and pnl(legs[:1], e2, sp.cost) >= -sp.m1
    except (TypeError, ValueError, ZeroDivisionError, OverflowError):
        return False


def sp_of(pos: dict, default: SP) -> SP:
    """포지션에 저장된 진입 당시 설정 — 칸이 없으면 default · 있는데 깨졌거나 valid() 가 아니면 기본값 SP()."""
    if not isinstance(pos, dict) or "sp" not in pos:
        return default
    d = pos["sp"]
    if not isinstance(d, dict):
        return SP()
    try:
        v = {}
        for f in fields(SP):
            x = d[f.name]
            if isinstance(x, bool) or not isinstance(x, (int, float)):
                return SP()
            v[f.name] = int(x) if f.name in ("lev", "hold_bars") and float(x) == int(x) else x
        sp = SP(**v)
    except (KeyError, TypeError, ValueError, OverflowError):
        return SP()
    return sp if valid(sp) else SP()


def avg_price(legs) -> float:
    return sum(n for n, _ in legs) / sum(n / px for n, px in legs)


def pnl(legs, x: float, cost: float) -> float:
    notional = sum(n for n, _ in legs)
    return sum(n * (px - x) / px for n, px in legs) - notional * cost


def find_entry(bars: list[dict], t_from: int, t_until: int, p: D.Params):
    """bars = 마감 15분봉(오래된 → 최근). t_from ≤ 봉 시작 < t_until 인 첫 닿은 봉의 (번호, 진입가) · 없으면 None.
    앞에서부터 처음 깨지거나 끊긴 봉에서 멈춘다 — 판정 봉과 그 앞 20봉(볼린저 창)은 모두 성한 이어진 봉이어야 한다
    (멈추면 None — 다음 회차에 다시. 뒤 봉으로 늦게 진입하지 않게)."""
    for i, b in enumerate(bars):
        if not _bar_ok(b) or (i and b["t"] != bars[i - 1]["t"] + M15):
            return None
        if i < D.BB_N or b["t"] < t_from:
            continue
        if b["t"] >= t_until:
            return None
        g = D.trigger15(bars[i - D.BB_N:i], p)
        if g is None:
            return None
        if b["h"] >= g["trigger"]:
            return i, max(g["trigger"], b["o"])
    return None


def open_pos(sym: str, sig_t: int, bar: dict, e: float, sp: SP) -> dict:
    return {"symbol": sym, "sig_t": int(sig_t), "t": int(bar["t"]), "e": e, "legs": [[sp.m1 * sp.lev, e]],
            "k": 0, "last_t": int(bar["t"]) - M15, "mark": e, "sp": asdict(sp)}


def _result(pos: dict, legs, x: float, why: str, exit_t: int, k: int, sp: SP) -> dict:
    return {**{k_: pos[k_] for k_ in ("symbol", "sig_t", "t", "e")}, "legs": legs, "stage2": len(legs) == 2,
            "avg": avg_price(legs), "exit": x, "why": why, "exit_t": exit_t, "bars": k,
            "margin": sum(n for n, _ in legs) / sp.lev, "pnl": round(pnl(legs, x, sp.cost), 2)}


def advance(pos: dict, bars: list[dict], sp: SP | None = None):
    """pos 를 last_t 뒤의 마감 15분봉으로 한 봉씩 진행. (pos, closed) — 닫히면 pos=None, closed=결과 dict.
    bars 는 last_t + 15분부터 이어져야 한다(빈 봉·깨진 봉이면 거기서 멈추고 그대로 돌려준다 — 다음 회차에 다시).
    규칙 숫자는 포지션에 저장된 진입 당시 설정(없으면 sp, 그것도 없으면 기본값)."""
    sp = sp_of(pos, sp or SP())
    pos = {**pos, "legs": [list(x) for x in pos["legs"]]}
    for b in bars:
        if not _bar_ok(b):
            return pos, None                                          # 깨진 봉 = 멈추고 다음 회차에
        if b["t"] <= pos["last_t"]:
            continue                                                  # 이미 본 봉
        if b["t"] != pos["last_t"] + M15:
            return pos, None
        k = (b["t"] - pos["t"]) // M15
        e, legs = pos["e"], pos["legs"]
        if len(legs) == 1 and sp.m2 > 0 and b["h"] >= e * (1 + sp.add_pct / 100):
            legs.append([sp.m2 * sp.lev, e * (1 + sp.add_pct / 100)])
            pos["t2"] = b["t"]
        avg = avg_price(legs)
        liq = avg * (1 + 1 / sp.lev * 0.97)
        x = why = None
        if sp.sl_pct and b["h"] >= e * (1 + sp.sl_pct / 100):
            x, why = e * (1 + sp.sl_pct / 100), "손절"
        elif b["h"] >= liq:
            x, why = liq, "청산"
        elif k > 0 and b["l"] <= avg * (1 - sp.tp_pct / 100):
            x, why = avg * (1 - sp.tp_pct / 100), "익절"
        elif k >= sp.hold_bars:
            x, why = b["c"], "기한"
        pos["last_t"], pos["k"], pos["mark"] = b["t"], k, b["c"]
        if x is not None:
            return None, _result(pos, legs, x, why, b["t"], k, sp)
    return pos, None


def close_now(pos: dict, why: str, sp: SP | None = None) -> dict:
    """자료가 계속 빠져 진행할 수 없는 포지션을 마지막으로 본 종가(mark)에 정리."""
    sp = sp_of(pos, sp or SP())
    return _result(pos, pos["legs"], pos["mark"], why, max(pos["last_t"], pos["t"]), pos.get("k", 0), sp)


def unrealized(pos: dict, sp: SP | None = None) -> float | None:
    """지금 닫으면의 손익 — 마감 손익과 같은 기준(비용 포함)."""
    m = pos.get("mark")
    return round(pnl(pos["legs"], m, sp_of(pos, sp or SP()).cost), 2) if _ok(m) else None


def margin_of(pos: dict, sp: SP | None = None) -> float:
    return sum(n for n, _ in pos["legs"]) / sp_of(pos, sp or SP()).lev
