"""🧭 급등 정점 진입 뒤 관리 — 실시간 차트 판정 순수 함수 (Fix 516, 2026-12-07 사장님
「진입한 포지션에 대해서 실시간 차트분석으로 관리해야할 로직… 추가 포지션 진입가능 구간과 청산해야 할 구간… 사람이 관리하듯이 시스템적으로」
「수익이 확실하면 추가 포지션 진입도 고려한 관리로직이야」).

근거 (522종목 180일 재생 · scripts/entry_condition_study/pump_manage_*_2026_12_07.py):
  · 본전 이동·부분 익절·트레일링·시간 청산 = 모두 고정 손절·익절보다 못함 → 만들지 않음 (D-169).
  · 불리 추가: SHORT 1H 종가 +10% 불리 → 2배 1회 (Fix 514) 두 반기 + · LONG 은 손해 → SHORT 만.
  · 유리 추가(피라미딩): 1H 종가 유리 5% → 0.5배 1회, SHORT·LONG 모두 두 세트·두 반기 + (이익 작고 낙폭 +35%) → 그림자.
  · 반대 방향 심각도 점수 0~6: 점수 ≥2 면 손절 비율 2~3배, 하지만 ≥3 즉시 청산은 회복 거래도 자름(4hx 세트 −321) → 경고·가상 기록만.
판정은 연구 스크립트(pump_manage_score_study) 정의 그대로. 숫자는 설정 pumpflip_mgr_params 로 덮을 수 있다(값은 Claude가 정함).

심각도 점수 (SHORT 기준 · LONG 은 반대):
  s1 마지막 마감 4H 종가 > 정점(신호 4H 봉 ~ 진입 직전 4H 봉의 최고가)        [LONG: < 돌파선 hi7]
  s2 마지막 마감 4H 거래대금 ≥ 앞 20봉 평균 × 3 이고 반대 방향 봉(SHORT=양봉)   [LONG: 음봉]
  s3 1H MACD(12,26,9) 히스토 > 0 이고 3봉 연속 증가                          [LONG: < 0 · 3봉 연속 감소]
  s4 4H OBV 가 진입 뒤 최고(신고)                                            [LONG: 진입 뒤 최저]
  s5 마지막 마감 일봉 종가 > 그 전날 고가                                     [LONG: < 전날 저가]
  s6 1H 종가 > 1H 볼밴(20,2) 상단                                             [LONG: < 하단]
"""
from __future__ import annotations

import math
from dataclasses import dataclass, fields

H1 = 3_600_000
H4 = 4 * H1
D1 = 24 * H1


@dataclass(frozen=True)
class MgrParams:
    adverse_add: float = 0.10     # 불리 추가 방아쇠 (SHORT 만 · Fix 514 와 같은 값)
    adverse_mult: float = 2.0
    fav_add: float = 0.05         # 유리 추가 방아쇠
    fav_mult: float = 0.5
    warn_score: int = 2           # 경고 표시 (손절 비율 2~3배)
    cut_score: int = 3            # 청산 경고 + 가상 청산 기록

    BOUNDS = {"adverse_add": (0.02, 0.24), "adverse_mult": (0.5, 3.0), "fav_add": (0.01, 0.12), "fav_mult": (0.1, 2.0),
              "warn_score": (1, 6), "cut_score": (1, 6)}

    @classmethod
    def from_dict(cls, d) -> "MgrParams":
        kw = {}
        for f in fields(cls):
            if not isinstance(d, dict) or f.name not in d:
                continue
            try:
                v = float(d[f.name])
            except (TypeError, ValueError):
                continue
            lo, hi = cls.BOUNDS[f.name]
            if not math.isfinite(v) or not lo <= v <= hi:
                continue
            kw[f.name] = int(v) if f.type in ("int", int) else v
        return cls(**kw)


def _ema(xs: list[float], k: int) -> list[float]:
    a = 2 / (k + 1)
    e = None
    out = []
    for x in xs:
        e = x if e is None else e + a * (x - e)
        out.append(e)
    return out


def macd_hist(closes: list[float]) -> list[float]:
    m = [a - b for a, b in zip(_ema(closes, 12), _ema(closes, 26))]
    s = _ema(m, 9)
    return [a - b for a, b in zip(m, s)]


def agg(rows: list[dict], span_ms: int) -> list[dict]:
    """1시간봉 → span 봉(epoch 정렬). 시간이 다 찬 봉만 (연구 aggv 와 같음)."""
    out: list[dict] = []
    cur = None
    n_need = span_ms // H1
    for r in rows:
        k = r["t"] // span_ms * span_ms
        if cur is None or cur["t"] != k:
            if cur and cur["n"] == n_need:
                out.append(cur)
            cur = {"t": k, "o": r["o"], "h": r["h"], "l": r["l"], "c": r["c"], "qv": r["qv"], "n": 1}
        else:
            cur["h"] = max(cur["h"], r["h"]); cur["l"] = min(cur["l"], r["l"]); cur["c"] = r["c"]
            cur["qv"] += r["qv"]; cur["n"] += 1
    if cur and cur["n"] == n_need:
        out.append(cur)
    return out


def score_series(rows: list[dict], entry_ts: int, side: str, peak: float, brk: float) -> list[dict]:
    """진입 뒤 1시간봉 마감마다 {t(마감), c, adv(불리 %, +면 불리), s(점수), parts}. rows = 진입 전 여유 포함 1시간봉(시간순).
    연구 manage() 의 점수 부분과 같은 순서·같은 정의."""
    if not rows:
        return []
    cl = [r["c"] for r in rows]
    hs = macd_hist(cl)
    b4 = agg(rows, H4)
    obv = [0.0] * len(b4)
    for i in range(1, len(b4)):
        d = b4[i]["c"] - b4[i - 1]["c"]
        obv[i] = obv[i - 1] + (b4[i]["qv"] if d > 0 else (-b4[i]["qv"] if d < 0 else 0.0))
    v3 = [False] * len(b4)
    for i in range(20, len(b4)):
        avg = sum(x["qv"] for x in b4[i - 20:i]) / 20
        v3[i] = avg > 0 and b4[i]["qv"] >= 3 * avg
    dd = agg(rows, D1)
    e4 = {x["t"] + H4: i for i, x in enumerate(b4)}
    ed = {x["t"] + D1: i for i, x in enumerate(dd)}
    short = side == "SHORT"
    i4 = idd = None
    obv_ext = None
    s4 = False
    out: list[dict] = []
    for q, r in enumerate(rows):
        if r["t"] < entry_ts:
            continue
        T = r["t"] + H1
        if T in e4:
            i4 = e4[T]
            ob = obv[i4]
            if obv_ext is None:
                obv_ext, s4 = ob, False
            else:
                s4 = (ob > obv_ext) if short else (ob < obv_ext)
                obv_ext = max(obv_ext, ob) if short else min(obv_ext, ob)
        if T in ed:
            idd = ed[T]
        parts = [False] * 6
        if i4 is not None:
            b = b4[i4]
            parts[0] = (b["c"] > peak) if short else (b["c"] < brk)
            parts[1] = bool(v3[i4] and ((b["c"] > b["o"]) if short else (b["c"] < b["o"])))
            parts[3] = bool(s4)
        if q >= 3:
            if short:
                parts[2] = hs[q] > 0 and hs[q] > hs[q - 1] > hs[q - 2] > hs[q - 3]
            else:
                parts[2] = hs[q] < 0 and hs[q] < hs[q - 1] < hs[q - 2] < hs[q - 3]
        if idd is not None and idd >= 1:
            parts[4] = (dd[idd]["c"] > dd[idd - 1]["h"]) if short else (dd[idd]["c"] < dd[idd - 1]["l"])
        if q >= 19:
            w = cl[q - 19:q + 1]
            mu = sum(w) / 20
            sd = (sum((x - mu) ** 2 for x in w) / 20) ** 0.5
            parts[5] = (r["c"] > mu + 2 * sd) if short else (r["c"] < mu - 2 * sd)
        out.append({"t": T, "c": r["c"], "s": sum(bool(x) for x in parts), "parts": [bool(x) for x in parts]})
    return out


def adverse_pct(side: str, entry: float, price: float) -> float:
    """불리 % (+ = 불리)."""
    return ((price - entry) / entry if side == "SHORT" else (entry - price) / entry) * 100


def find_fav_add(side: str, entry: float, tp: float, closes: list[tuple[int, float]], entry_ts: int, until_ms: int,
                 fav: float) -> tuple[int, float] | None:
    """진입 뒤 처음으로 1시간봉 종가가 유리 fav 이상이고 아직 익절가를 넘지 않은 봉 (마감 시각, 종가)."""
    for t, c in closes:
        if t <= entry_ts or t > until_ms:
            continue
        if side == "SHORT":
            if c <= entry * (1 - fav) * (1 + 1e-12) and c > tp:
                return t, c
        else:
            if c >= entry * (1 + fav) * (1 - 1e-12) and c < tp:
                return t, c
    return None


def first_cut(series: list[dict], side: str, entry: float, until_ms: int, cut_score: int) -> dict | None:
    """처음으로 「불리 상태(≥0%) 에서 점수 ≥ cut_score」 가 된 1시간봉 (연구 규칙 B, u=0)."""
    for x in series:
        if x["t"] > until_ms:
            break
        if x["s"] >= cut_score and adverse_pct(side, entry, x["c"]) >= 0:
            return x
    return None


def zones(side: str, entry: float, sl: float, tp: float, peak: float, brk: float, p: MgrParams) -> dict:
    """사람이 보는 관리 구간 (가격)."""
    if side == "SHORT":
        return {"adverse_add": [entry * (1 + p.adverse_add), sl], "fav_add": entry * (1 - p.fav_add), "tp": tp, "sl": sl,
                "line": peak, "line_name": "정점"}
    return {"adverse_add": None, "fav_add": entry * (1 + p.fav_add), "tp": tp, "sl": sl, "line": brk, "line_name": "돌파선"}
