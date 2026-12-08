"""👥 다계정 2단계 (2026-12-09 사장님 「2단계 시작해줘」 · D-180 A안) — 복제 대상 계정·복제 자본 판정.

순수 함수다(주문·거래소 호출·DB 쓰기 없음). 3단계(복제 주문)가 이 결과만 보고 서브계정에 주문한다.

규칙 (이 모듈이 유일한 진실):
  · 주 계정(primary_account)이 없으면 복제도 없다. 테스트넷 주 계정이면 복제 없음(실계정끼리만).
  · 대상 = 주 계정이 아닌 실계정(binance) 중 켜짐(is_active) · 양방향 · copy_enabled · 0 < 비율 ≤ 상한 · 계정 kill-switch 꺼짐.
  · kill-switch 확인이 예외를 던지면 그 계정은 뺀다(fail-closed). 어떤 입력에도 예외를 던지지 않는다.
  · 비율 상한 = system_settings `copy_ratio_max` (기본 1.0 · Claude가 정함 — 서브가 주 계정보다 크게 들어가지 않게).
    읽기·파싱 실패·0 이하 = 0 → 모든 계정 제외. 10 으로 클램프.
"""
from __future__ import annotations

from dataclasses import dataclass
from decimal import ROUND_DOWN, Decimal, InvalidOperation, localcontext
from typing import Any, Callable, Iterable

ZERO = Decimal("0")
RATIO_CAP = Decimal("10")
DEFAULT_RATIO_MAX = Decimal("1.0")   # Claude가 정함 (2026-12-09)
SETTING_KEY = "copy_ratio_max"


@dataclass(frozen=True)
class CopyTarget:
    account_id: int
    ratio: Decimal


def _dec(v: Any) -> Decimal | None:
    if v is None or isinstance(v, bool):
        return None
    try:
        d = v if isinstance(v, Decimal) else Decimal(str(v).strip())
    except (InvalidOperation, ValueError, TypeError):
        return None
    return d if d.is_finite() else None


def _is_real_binance(a: Any) -> bool:
    return getattr(a, "is_testnet", True) is False and getattr(a, "exchange_name", None) == "binance"


def copy_targets(primary: Any, accounts: Iterable[Any], *, max_ratio: Any,
                 kill_switch_on: Callable[[int], bool]) -> list[CopyTarget]:
    """복제 대상 (id 오름차순 · 중복 없음)."""
    try:
        if primary is None or not _is_real_binance(primary):
            return []
        pid = getattr(primary, "id", None)
        mx = _dec(max_ratio)
        if pid is None or mx is None or mx <= ZERO:
            return []
        out: dict[int, CopyTarget] = {}
        for a in accounts or ():
            try:
                aid = getattr(a, "id", None)
                if not isinstance(aid, int) or isinstance(aid, bool) or aid == pid or aid in out:
                    continue
                if not _is_real_binance(a):
                    continue
                if getattr(a, "is_active", False) is not True or getattr(a, "hedge_mode_enabled", False) is not True:
                    continue
                if getattr(a, "copy_enabled", False) is not True:
                    continue
                r = _dec(getattr(a, "copy_capital_ratio", None))
                if r is None or r <= ZERO or r > mx:
                    continue
                try:
                    if kill_switch_on(aid) is not False:
                        continue
                except Exception:   # noqa: BLE001 — 확인 실패 = 제외
                    continue
                out[aid] = CopyTarget(aid, r)
            except Exception:   # noqa: BLE001 — 이상한 계정 한 줄은 제외
                continue
        return [out[k] for k in sorted(out)]
    except Exception:   # noqa: BLE001
        return []


def copy_capital(primary_capital: Any, ratio: Any) -> Decimal | None:
    """주 계정 자본 × 비율, 소수 2자리 내림. 이상하면 None."""
    c, r = _dec(primary_capital), _dec(ratio)
    if c is None or r is None or c <= ZERO or r <= ZERO:
        return None
    # 자본 1e15·비율 1e3 을 넘는 값은 현실에 없다 → 거대 지수로 느려지지 않게 바로 None
    if c.adjusted() > 15 or r.adjusted() > 3:
        return None
    try:
        with localcontext() as ctx:
            # 두 수 자릿수 합 이상 = 곱셈이 반올림 없이 정확 → 그다음 내림 (내림이 올림으로 바뀌는 일 없음)
            ctx.prec = max(28, len(c.as_tuple().digits) + len(r.as_tuple().digits) + 2)
            v = (c * r).quantize(Decimal("0.01"), rounding=ROUND_DOWN)
    except (InvalidOperation, ArithmeticError):
        return None
    return v if v > ZERO else None


def ratio_max(db: Any) -> Decimal:
    """설정 `copy_ratio_max` (없으면 1.0). 실패·0 이하 = 0(모두 제외) · 상한 10."""
    try:
        from app.models.system_setting import SystemSetting
        row = db.get(SystemSetting, SETTING_KEY)
        v = DEFAULT_RATIO_MAX if row is None else _dec(row.value)
    except Exception:   # noqa: BLE001
        return ZERO
    if v is None or v <= ZERO:
        return ZERO
    return min(v, RATIO_CAP)
