"""Fix 557 모의 주문 관리 — 거래소 호출 없음. 실주문 모드는 만들지 않았다(config.MODES = backtest|paper).

규칙(기획서 11·12장): 같은 종목 열린 포지션·미체결 진입이 있으면 새 진입 거절 · 손절 보호 주문이 실패하면 그 포지션을 닫고 신규 진입 중지(halt)."""
from __future__ import annotations


class PaperOrders:
    def __init__(self, mode: str = "paper"):
        if mode not in ("backtest", "paper"):
            raise ValueError("실거래 모드는 지원하지 않는다 — 검증 전 실주문 금지")
        self.mode = mode; self.pos: dict[str, dict] = {}; self.pending: set[str] = set(); self.halted = False; self.log: list[tuple] = []

    def can_enter(self, sym: str) -> tuple[bool, str]:
        if self.halted:
            return False, "신규 진입 중지(손절 주문 실패 이력)"
        if sym in self.pos or sym in self.pending:
            return False, "중복 포지션·미체결 주문"
        return True, ""

    def enter(self, sym: str, qty: float, entry: float, stop: float, stop_ok: bool = True, **info) -> bool:
        ok, why = self.can_enter(sym)
        if not ok:
            self.log.append(("거절", sym, why)); return False
        self.pending.add(sym)
        try:
            if not stop_ok:                                       # 손절(reduce-only) 주문 실패 → 즉시 정리·신규 중지
                self.halted = True; self.log.append(("손절주문실패", sym, "포지션 정리·신규 진입 중지")); return False
            self.pos[sym] = {"qty": qty, "entry": entry, "stop": stop, **info}; self.log.append(("진입", sym, qty)); return True
        finally:
            self.pending.discard(sym)

    def close(self, sym: str, px: float, why: str) -> float | None:
        p = self.pos.pop(sym, None)
        if p is None:
            return None
        pnl = p["qty"] * (p["entry"] - px); self.log.append(("청산", sym, why, pnl)); return pnl
