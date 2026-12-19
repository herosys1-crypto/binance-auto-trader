"""⏳ Fix 573 — 급등 정점 실주문: 신호가 난 뒤 **실제 가격이 7% 더 간 다음** 진입 (판정·숫자 — 주문은 workers/pump_flip_wait_worker.py).

사장님 2026-12-20 「fix 498.548 자동매매는 숏신호가 나오고 +7%가 더 상승하면 포지션에 진입 롱신호가 나오고 -7%가 더 하락하면 포지션에 진입으로 수정해줘」
  · 「2배속 레버리지여도 실가격이 +7% -7%야」 → 7% 는 코인 가격 그대로다. 레버리지로 나누거나 곱하지 않는다.
기준가 = 그 갈래 신호 행의 진입가(entry_price). SHORT 진입가 = 기준 × 1.07 · LONG 진입가 = 기준 × 0.93.
갈래마다 자기 기준가로 기다리고, 같은 신호는 먼저 닿은 쪽만 산다(지금까지와 같은 「산 표식」).
손절은 실제 진입가에서 다시 잡는다 — 원래 손절가(정점 × 1.02)는 +7% 진입가보다 아래일 수 있다. 폭 = 원래 규칙의 최대폭(바로 SHORT 25% · LONG 15% · 지표 확인 SHORT 30%).
재생(동시 3 · 증거금 1,000 · 2배): 바로 진입 +1,198 | +2,673 → 7% 대기 −2,137 | +1,139, LONG −770 | −1,159 (앞 = 24개월 · 뒤 = 안 본 자료)
  = 대기가 더 나았던 것이 아니다. 사장님 지시로 바꾼다. 되돌리기 = pumpflip_wait_pct 0.
"""
from __future__ import annotations

import math
from dataclasses import dataclass

from app.services import pump_flip_live as PL

H1_MS = 3_600_000
SIDES = ("SHORT", "LONG")
OVER_PCT = PL.MAX_DRIFT_PCT      # 진입가를 이만큼 넘게 지나쳤으면 사지 않고 기다린다 (지금까지의 「쫓지 않음」 3% 그대로)


@dataclass(frozen=True)
class Arm:
    name: str             # 시도 표식·알림용 갈래 이름 (앞 셋은 즉시 진입 워커와 같은 이름)
    fam: PL.LiveFam
    row_mode: str         # 신호로 쓰는 그림자 행 종류
    side: str
    title: str
    s_sl: str | None      # 손절 폭(가격 %) 칸 · None = 그 행의 손절 비율 그대로


ARMS = (
    Arm("pumpflipnow", PL.FAM_4HN, "shadow", "SHORT", "1번 바로 신호 SHORT", PL.S_WAIT_SL_SHORT),
    Arm("pumpflip", PL.FAM_4H, "cfm4hg2", "SHORT", "1번 지표 확인 SHORT", None),
    Arm("pumpfliplong", PL.FAM_4HL, "shadow", "LONG", "1번 돌파 LONG", PL.S_WAIT_SL_LONG),
    Arm("pumpflipi4", PL.FAM_I4, "cfm4hh2", "SHORT", "3번 SHORT", None),
)


def _pos(*xs) -> bool:
    try:
        return all(not isinstance(x, bool) and math.isfinite(float(x)) and float(x) > 0 for x in xs)
    except (TypeError, ValueError, OverflowError):
        return False


def trigger_price(side: str, base: float, pct: float) -> float:
    """진입가 — 실제 가격 기준."""
    if side not in SIDES or not _pos(base, pct) or pct >= 100:
        raise ValueError("기준가·대기 폭·방향 오류")
    return base * (1 + pct / 100) if side == "SHORT" else base * (1 - pct / 100)


def reached(side: str, px, trigger: float, over: float = OVER_PCT) -> bool:
    """지금 사도 되나 = 진입가에 닿았거나 지났고, 지나친 폭이 over% 안."""
    if side not in SIDES or not _pos(px, trigger):
        return False
    gone = (float(px) / trigger - 1) * 100 * (1 if side == "SHORT" else -1)
    return -1e-9 <= gone <= over


def in_time(entry_ts: int, now: int, since: int, hours: float) -> bool:
    """기능을 켠 뒤에 난 신호이고 대기 시간이 남았나."""
    return entry_ts >= since and 0 <= now - entry_ts <= hours * H1_MS


def event(side: str, px: float, *, now: int, sig_t: int, base: float, pct: float, row_sl: float, sl_pct: float | None) -> dict:
    """open_live 에 줄 사건 — 손절·익절 기준가는 실제 진입가에서 다시 잡는다(익절은 인스턴스 사다리라 tp 는 기록용 12.5% · LONG 25%)."""
    if side not in SIDES or not _pos(px, base, row_sl) or isinstance(sl_pct, bool):
        raise ValueError("가격·방향 오류")
    g = 1 if side == "SHORT" else -1
    width = float(sl_pct) / 100 if sl_pct is not None else g * (row_sl / base - 1)
    if not 0 < width < 1:
        raise ValueError("손절 폭 오류")
    return {"type": "open", "side": side, "price": px, "sl": px * (1 + g * width), "tp": px * (0.875 if side == "SHORT" else 1.25),
            "t": now, "sig_t": sig_t, "wait": {"pct": pct, "base": base}}
