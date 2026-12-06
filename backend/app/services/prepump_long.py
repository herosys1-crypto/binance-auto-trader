"""🧪 장기 하락 뒤 급등 초입 LONG — 일봉 판정 순수 함수 (Fix 515, 2026-12-07 사장님 「그림자 가족으로 개발 진행해줘」).

근거: scripts/entry_condition_study/pump_prepump_long_study_2026_12_07.py (코인 679종목 2020~2026 일봉 재생)
  바닥(전날 마감: 120일 고점 대비 −80%, 또는 −70% + 거래대금 마름) + 방아쇠(오늘 마감: 양봉 · 거래대금 20일 평균 5배)
  = 278건 +2,165 · 6개 연도·두 반기 모두 + · 승률 32% (큰 상승 몇 건에 기대는 구조).
  주봉 조건 단독·4H 방아쇠는 손실 → 판정에 쓰지 않는다(주봉 RSI ≤ 40 은 A등급 표시만).
  사례: STRK 12/03 일봉 0.03412 · POWER 12/05 일봉 0.06469 (사장님 차트).

연구 스크립트와 정의를 똑같이 맞춘다 (hi120 = i 포함 120봉 고가 최대 · 바닥은 i−1 · 방아쇠는 i).
숫자는 모두 설정 prepump_params 로 덮을 수 있다 — 값은 Claude가 정함(연구 그대로).

불변식 (tests/properties/test_pbt_prepump_long.py):
  · 봉 i 의 신호는 i 뒤 봉과 무관(미래 참조 없음)
  · 손절가 < 진입가 < 익절가
  · 청산 사유 손절 ⇒ 가격 ≤ 손절가 · 익절 ⇒ 가격 = 익절가 · 같은 봉 손절·익절 동시 = 손절
"""
from __future__ import annotations

import math
from dataclasses import dataclass, fields

D1 = 86_400_000
W1 = 7 * D1
WEEK_OFFSET = 4 * D1        # 1970-01-01 = 목요일 → 월요일 00:00 UTC 기준 주


@dataclass(frozen=True)
class Params:
    dd_main: float = 0.80       # 120일 고점 대비 낙폭 (이것만으로 바닥)
    dd_dry: float = 0.70        # 거래대금 마름과 함께면 이 낙폭으로도 바닥
    dry_ratio: float = 0.70     # 20일 평균 거래대금 ≤ 90일 평균 × 이 값
    vol_mult: float = 5.0       # 방아쇠: 거래대금 ≥ 20일 평균 × 이 값
    sl: float = 0.15            # 손절 −15%
    tp: float = 0.50            # 익절 +50%
    hold_days: int = 30         # 최대 보유 (일봉 수)
    cooldown_days: int = 30     # 같은 종목 재진입 대기

    BOUNDS = {
        "dd_main": (0.5, 0.98), "dd_dry": (0.4, 0.98), "dry_ratio": (0.2, 1.0), "vol_mult": (2.0, 30.0),
        "sl": (0.03, 0.5), "tp": (0.05, 3.0), "hold_days": (3, 120), "cooldown_days": (0, 365),
    }

    @classmethod
    def from_dict(cls, d: dict | None) -> "Params":
        """범위 밖·숫자 아님·NaN 은 무시(기본값)."""
        kw = {}
        for f in fields(cls):
            if not isinstance(d, dict) or f.name not in d or f.name not in cls.BOUNDS:
                continue
            try:
                v = float(d[f.name])
            except (TypeError, ValueError):
                continue
            lo, hi = cls.BOUNDS[f.name]
            if not math.isfinite(v) or not (lo <= v <= hi):
                continue
            kw[f.name] = int(v) if f.type in ("int", int) else v
        return cls(**kw)


def bars_from_klines(rows: list, now_ms: int) -> list[dict]:
    """공개 klines 행 → 마감된 일봉 dict (시간순 · 깨진 행 건너뜀)."""
    out: list[dict] = []
    for x in rows or []:
        try:
            t = int(x[0])
            b = {"t": t, "o": float(x[1]), "h": float(x[2]), "l": float(x[3]), "c": float(x[4]), "qv": float(x[7])}
        except (TypeError, ValueError, IndexError):
            continue
        if t + D1 > now_ms or not all(math.isfinite(v) for v in b.values()) or b["c"] <= 0:
            continue
        out.append(b)
    out.sort(key=lambda b: b["t"])
    dedup: list[dict] = []
    for b in out:
        if dedup and dedup[-1]["t"] == b["t"]:
            dedup[-1] = b
        else:
            dedup.append(b)
    return dedup


def _mean(xs: list[float]) -> float:
    return sum(xs) / len(xs) if xs else 0.0


def base_at(bars: list[dict], i: int, p: Params) -> tuple[str, float] | None:
    """봉 i 마감 기준 바닥 상태 → (이름, 낙폭) 또는 None. i < 120 이면 None (연구와 같음)."""
    if i < 120 or i >= len(bars):
        return None
    hi120 = max(b["h"] for b in bars[i - 119:i + 1])
    if hi120 <= 0:
        return None
    dd = 1 - bars[i]["c"] / hi120
    if dd >= p.dd_main:
        return "dd80", dd
    if dd >= p.dd_dry:
        v20 = _mean([b["qv"] for b in bars[i - 19:i + 1]])
        v90 = _mean([b["qv"] for b in bars[i - 89:i + 1]])
        if v90 > 0 and v20 <= p.dry_ratio * v90:
            return "dd70dry", dd
    return None


def trigger_at(bars: list[dict], i: int, p: Params) -> float | None:
    """봉 i 가 양봉이고 거래대금 ≥ 직전 20봉 평균 × vol_mult → 배수, 아니면 None."""
    if i < 40 or i >= len(bars):
        return None
    b = bars[i]
    if not b["c"] > b["o"]:
        return None
    avg = _mean([x["qv"] for x in bars[i - 20:i]])
    if avg <= 0 or b["qv"] < p.vol_mult * avg:
        return None
    return b["qv"] / avg


def signal_at(bars: list[dict], i: int, p: Params) -> dict | None:
    """봉 i 마감 신호 (바닥은 i−1, 방아쇠는 i). bars[:i+1] 만 읽는다."""
    if i < 1:
        return None
    base = base_at(bars, i - 1, p)
    if base is None:
        return None
    mult = trigger_at(bars, i, p)
    if mult is None:
        return None
    e = bars[i]["c"]
    return {"t": bars[i]["t"], "entry_t": bars[i]["t"] + D1, "price": e, "sl": e * (1 - p.sl), "tp": e * (1 + p.tp),
            "base": base[0], "dd": base[1], "mult": mult,
            "hi120": max(b["h"] for b in bars[i - 120:i])}     # 전날 기준 120일 고점(표시용)


def exit_on_bar(entry: float, sl: float, tp: float, bar: dict) -> tuple[float, str] | None:
    """진입 뒤 마감 일봉 하나 — 손절 먼저(같은 봉 동시면 손절), 갭 하락은 시가."""
    if bar["l"] <= sl:
        return min(bar["o"], sl), "손절"
    if bar["h"] >= tp:
        return tp, "익절"
    return None


def walk_exit(entry: float, sl: float, tp: float, bars_after: list[dict], hold_days: int,
              entry_t: int | None = None) -> tuple[float, str, int] | None:
    """진입 뒤 마감 일봉들을 차례로 → (가격, 사유, 청산 봉 open) 또는 아직 열림(None).
    기한은 **날짜** 기준(진입 뒤 hold_days 번째 날 봉 마감) — 중간에 일봉이 빠져도 늦어지지 않는다(/duel 감사).
    연속 일봉이면 연구(i+30 봉 종가)와 같다."""
    if not bars_after:
        return None
    t0 = bars_after[0]["t"] if entry_t is None else entry_t
    last_day = t0 + (hold_days - 1) * D1
    for b in bars_after:
        if b["t"] < t0:
            continue
        r = exit_on_bar(entry, sl, tp, b)
        if r:
            return r[0], r[1], b["t"]
        if b["t"] >= last_day:
            return b["c"], "기한", b["t"]
    return None


def weekly_rsi(bars: list[dict], period: int = 14) -> float | None:
    """일봉을 월요일 00:00 UTC 주로 묶은 주봉 종가 RSI(Wilder). 진행 중인 주는 뺀다. 부족하면 None."""
    if not bars:
        return None
    weeks: dict[int, float] = {}
    for b in bars:
        weeks[(b["t"] - WEEK_OFFSET) // W1] = b["c"]
    last_day = bars[-1]["t"]
    cur = (last_day - WEEK_OFFSET) // W1
    if (last_day + D1 - WEEK_OFFSET) % W1 != 0:     # 마지막 일봉이 일요일이 아니면 이번 주는 진행 중
        weeks.pop(cur, None)
    closes = [weeks[k] for k in sorted(weeks)]
    if len(closes) < period + 1:
        return None
    gains = [max(0.0, b - a) for a, b in zip(closes, closes[1:])]
    losses = [max(0.0, a - b) for a, b in zip(closes, closes[1:])]
    ag, al = _mean(gains[:period]), _mean(losses[:period])
    for g, l in zip(gains[period:], losses[period:]):
        ag = (ag * (period - 1) + g) / period
        al = (al * (period - 1) + l) / period
    if al == 0:
        return 100.0
    return 100 - 100 / (1 + ag / al)


def is_coin(sym_info: dict) -> bool:
    """거래소 정보 underlyingType == COIN 이고 underlyingSubType 에 TRADFI 없음 (주식·ETF 토큰 제외)."""
    if str(sym_info.get("underlyingType") or "").upper() != "COIN":
        return False
    return not any("TRADFI" in str(x).upper() or "TRADIFI" in str(x).upper() for x in (sym_info.get("underlyingSubType") or []))
