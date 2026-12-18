"""🧪 Fix 569 급등 꺾임 SHORT 그림자 4갈래 — 판정 순수 함수 · 주문 없음.

출처: 사장님 12/19 CLOUSDT 4시간봉 분석 「이 꺾임 조건으로 다른 급등 종목들도 시험해주고 우리로직을 수정한 자동매매 로직을 하나 만들어줘」
· 「최소한 7% 후 또는 먼저 진입하는 로직이 필요해」 · 두 상자 「최소한 선택한 부분에서 진입하는 로직을 만들어줘」.
연구 scripts/entry_condition_study/turn_peak_short · turn_entry7 · zone_ab_short_2026_12_19.py (684종목 4시간봉 · 수수료 반영 · 관리 STEP, 거래당 R):
  T + 7% 반등 지정가(tpk7)  2025~26 460건 +0.136R(90% 하한 +0.027) · 2023~24 65건 +0.356R(하한 +0.014) ← 두 기간 하한 > 0 은 이것 하나
  T 즉시(tpk0)              2025~26 540건 +0.048R · 2023~24 91건 +0.254R(하한 +0.073)
  A 정점 다이버전스(tpkA)    2025~26 69건 +0.176R · 2023~24 19건 −0.246R  (상자 ① · 표본 적고 들쭉날쭉)
  B 첫 급락 뒤 +10% 반등(tpkB) 2025~26 255건 +0.035R · 2023~24 22건 +0.031R (상자 ② · 승률 63% · 작지만 꾸준)
신호(4시간봉 · 숫자는 CLO 한 건과 사장님 7% 에서 읽음 = Claude가 정함, 사장님 7% 는 verbatim):
  공통 = 13봉 상승 ≥ 1.5배 · 창 안 가격 불연속 없음 · 4봉 고점 = 7일 고점 근처
  T = RSI6 직전 3봉 최고 ≥ 90 → 이번 < 90 · MACD 막대 (+) 첫 감소 · 음봉 & 직전 종가 아래 · CCI·OBV < 직전 6봉 최고 · 7봉 안 거래량 ≥ 평균 10배
  A = RSI6 이번·직전 ≥ 90 · 직전 3봉 안 거래량 ≥ 10배 · CCI·OBV < 직전 4봉 최고
손절 기준 = min(7일 고점 × 1.02, 신호 종가 × 1.25) (1번 그림자와 같음) · 손절폭 하한 1.5% · 40% 넘으면 기록 안 함.
관리 = 계단 잠금(진입 대비 손절폭의 m배 내려가면 손절을 (m−1)배 자리로) · 기한 10일. numpy 없음.
"""
from __future__ import annotations

import math

from app.services.pump_flip import gap_in, indicators

H1 = 3_600_000
H4 = 4 * H1
MODES = ("tpk0", "tpk7", "tpkA", "tpkB")          # 거래 행
WAIT = {"tpk7": "tpk7w", "tpkB": "tpkBw"}          # 지정가 대기 행(status WAIT → FILLED·EXPIRED·SKIP)
LIMIT_MODES = ("tpk7", "tpkB")
RISE, RSI_HI, VOL_X = 1.5, 90.0, 10.0
LB_T, LB_A = 6, 4
BUMP7, DROP_B, BUMP_B = 0.07, 0.20, 0.10
WIN4 = 60                                          # 지정가·급락 찾는 4시간봉 수(10일)
MIN_D, MAX_D = 0.015, 0.40
DAYS = 10
NEED = 60                                          # signals() 최소 봉 수


def roi(entry: float, px: float) -> float:
    return (entry - px) / entry * 200 - 0.4


def _fin(*xs) -> bool:
    return all(isinstance(x, (int, float)) and math.isfinite(x) for x in xs)


def extras(b: list[dict]) -> tuple[list, list, list]:
    """OBV · CCI(9) · 거래량 배수(직전 20봉 평균 대비). 값이 없으면 None."""
    n = len(b)
    obv, cci, vx = [0.0] * n, [None] * n, [None] * n
    for i in range(1, n):
        d = b[i]["c"] - b[i - 1]["c"]
        obv[i] = obv[i - 1] + (b[i]["v"] if d > 0 else -b[i]["v"] if d < 0 else 0.0)
    tp = [(x["h"] + x["l"] + x["c"]) / 3 for x in b]
    for i in range(8, n):
        w = tp[i - 8:i + 1]
        if not all(math.isfinite(y) for y in w):
            continue                                   # 넘침 = 값 없음(None) — 평평한 창 0 보다 먼저 (Gemini 3차)
        if max(w) == min(w):                       # 평평한 창 = 0 (평균 반올림 1ulp 로 ±66.67 이 나오지 않게 · 감사 지적)
            cci[i] = 0.0
            continue
        mu = sum(w) / 9
        den = 0.015 * sum(abs(y - mu) for y in w) / 9
        if not (math.isfinite(den) and math.isfinite(tp[i]) and math.isfinite(mu)):
            continue                                   # 넘침 = 값 없음(None) — 0 으로 바꿔 「내려감」으로 읽지 않게 (Gemini 심판)
        cci[i] = (tp[i] - mu) / den if den > 0 else 0.0   # 아주 작은 값 언더플로 = 0 (감사 지적)
    for i in range(20, n):
        mu = sum(x["v"] for x in b[i - 20:i]) / 20
        vx[i] = b[i]["v"] / mu if mu > 0 else None
    return obv, cci, vx


def _mx(xs) -> float | None:
    v = [x for x in xs if x is not None and math.isfinite(x)]
    return max(v) if v else None


def _common(b: list[dict], i: int) -> bool:
    if i < 42 or i >= len(b) or gap_in(b, i - 42, i, 0.5):
        return False
    if not b[i - 13]["c"] > 0 or b[i - 1]["c"] / b[i - 13]["c"] < RISE:
        return False
    return max(x["h"] for x in b[i - 3:i + 1]) >= max(x["h"] for x in b[i - 42:i - 3])


def _below(ser: list, i: int, lb: int) -> bool:
    m = _mx(ser[i - lb:i])
    return ser[i] is not None and m is not None and math.isfinite(ser[i]) and ser[i] < m


def is_turn(b: list[dict], i: int, ex) -> bool:
    obv, cci, vx = ex
    if not _common(b, i):
        return False
    x, pv = b[i], b[i - 1]
    if not (max((b[k]["rsi6"] or 0.0) for k in range(i - 3, i)) >= RSI_HI and (x["rsi6"] or 0.0) < RSI_HI):
        return False
    if not (pv["hist"] > 0 and x["hist"] < pv["hist"]):
        return False
    if not (x["c"] < x["o"] and x["c"] < pv["c"]):
        return False
    if not (_below(cci, i, LB_T) and _below(obv, i, LB_T)):
        return False
    m = _mx(vx[i - LB_T:i + 1])
    return m is not None and m >= VOL_X


def is_zone_a(b: list[dict], i: int, ex) -> bool:
    obv, cci, vx = ex
    if not _common(b, i):
        return False
    if not ((b[i]["rsi6"] or 0.0) >= RSI_HI and (b[i - 1]["rsi6"] or 0.0) >= RSI_HI):
        return False
    m = _mx(vx[i - 3:i])
    if m is None or m < VOL_X:
        return False
    return _below(cci, i, LB_A) and _below(obv, i, LB_A)


def stop_price(b: list[dict], i: int) -> float:
    return min(max(x["h"] for x in b[i - 42:i + 1]) * 1.02, b[i]["c"] * 1.25)


def signals(done: list[dict]) -> dict:
    """마감 4시간봉(오래된 것부터, 연속)의 마지막 봉 기준 {"T": …, "A": …} 중 성립한 것. 값 = signal_ts · close · stop."""
    if len(done) < NEED or not all(_fin(x["o"], x["h"], x["l"], x["c"], x["v"]) and x["o"] > 0 and x["h"] > 0 and x["l"] > 0
                                   and x["c"] > 0 and x["v"] >= 0 for x in done):
        return {}
    b = indicators(done)
    if any(x["hist"] is None or not math.isfinite(x["hist"]) for x in b[-8:]):
        return {}
    ex = extras(b)
    i = len(b) - 1
    out = {}
    for k, fn in (("T", is_turn), ("A", is_zone_a)):
        try:
            ok = fn(b, i, ex)
        except (TypeError, ZeroDivisionError):
            ok = False
        if ok:
            st = stop_price(b, i)
            if _fin(st) and st > b[i]["c"]:
                out[k] = {"signal_ts": int(b[i]["t"]), "close": float(b[i]["c"]), "stop": float(st)}
    return out


def levels(px: float, stop: float) -> tuple[float, float] | None:
    """진입가 px · 손절 기준 stop → (손절, 손절폭 d)."""
    if not (_fin(px, stop) and 0 < px < stop):
        return None
    d = max((stop - px) / px, MIN_D)
    if d > MAX_D:
        return None
    sl = px * (1 + d)
    return (sl, d) if math.isfinite(sl) and sl > px else None


def _fours(hours: list[dict]) -> tuple[list[dict], bool]:
    """연속 1시간봉 → 4개가 다 있는 4시간봉(시작이 H4 로 나누어떨어짐). 둘째 값 = 깨진 봉에서 멈췄나."""
    out, k = [], 0
    while k < len(hours):
        t = int(hours[k]["t"])
        if t % H4 or k + 3 >= len(hours) or int(hours[k + 3]["t"]) != t + 3 * H1:
            k += 1
            continue
        w = hours[k:k + 4]
        if not all(_ok(x) for x in w):
            return out, True                           # 깨진 봉에서 멈춘다 → 그 뒤는 아직 모름(wait · Gemini 3차)
        out.append({"t": t, "o": w[0]["o"], "h": max(x["h"] for x in w), "l": min(x["l"] for x in w), "c": w[3]["c"]})
        k += 4
    return out, False


def _ok(x: dict) -> bool:
    """쓰는 값(o·h·l·c)이 유한한 양수 — 아니면 그 봉부터는 판단하지 않는다(Gemini 심판)."""
    return all(_fin(x.get(k)) and x[k] > 0 for k in "ohlc")


def _fill(hours: list[dict], start: int, end: int, lim: float) -> dict | None | str:
    for x in hours:
        t = int(x["t"])
        if t < start:
            continue
        if t >= end:
            return None
        if not _ok(x):
            return "bad"                               # 창 안의 깨진 봉만 판단을 멈춘다 (창 밖은 상관없음 · Gemini 3차)
        if x["h"] >= lim:
            return {"state": "fill", "t": t, "px": max(float(x["o"]), lim)}
    return None


def _covered(hours: list[dict], end: int) -> bool:
    """기한 바로 앞 1시간봉까지 받았나 — 시세가 덜 왔는데 「만료」로 끝내 체결을 잃지 않게 (감사 지적)."""
    return bool(hours) and int(hours[-1]["t"]) + H1 >= end


def limit_fill(kind: str, sig: dict, hours: list[dict], now: int) -> dict:
    """지정가 갈래(tpk7·tpkB) 상태. hours = 신호 봉 끝부터의 마감 1시간봉(연속).
    만료는 기한 바로 앞 봉까지 시세를 받았을 때만 — 덜 왔으면 wait(워커가 대기 최대 길이 + 1일 뒤 강제 정리)."""
    try:
        close, stop, ts = float(sig["close"]), float(sig["stop"]), int(sig["signal_ts"])
    except (KeyError, TypeError, ValueError, OverflowError):
        return {"state": "none"}
    if not (_fin(close, stop) and 0 < close < stop):
        return {"state": "none"}
    t0 = ts + H4
    if kind == "tpk7":
        lim, start, end = close * (1 + BUMP7), t0, t0 + WIN4 * H4
    elif kind == "tpkB":
        fours, broke = _fours(hours)
        k = next((x for x in fours if t0 <= x["t"] < t0 + WIN4 * H4 and x["c"] <= close * (1 - DROP_B)), None)
        if k is None:
            done = now >= t0 + WIN4 * H4 and _covered(hours, t0 + WIN4 * H4) and not broke
            return {"state": "expired"} if done else {"state": "wait"}
        lim, start = k["c"] * (1 + BUMP_B), int(k["t"]) + H4
        end = start + WIN4 * H4
    else:
        return {"state": "none"}
    if not (math.isfinite(lim) and lim < stop):
        return {"state": "none"}
    f = _fill(hours, start, end, lim)
    if f == "bad":
        return {"state": "wait"}
    if f is not None:
        return f
    return {"state": "expired"} if now >= end and _covered(hours, end) else {"state": "wait"}


def replay(entry_ts: int, entry: float, sl: float, d: float, hours: list[dict], limit_entry: bool = False) -> dict | None:
    """계단 잠금 · 기한 10일. 봉마다 ① 기한 ② 손절 ③ 잠금 갱신(지정가 진입의 첫 봉은 잠금 없음 — 체결 전 저가일 수 있다)."""
    if not hours or int(hours[0]["t"]) != entry_ts or not (_fin(entry, sl, d) and 0 < entry < sl and d > 0):
        return None
    end = entry_ts + DAYS * 86_400_000
    cur = sl
    for n, x in enumerate(hours):
        if not _ok(x):
            return None                                # 깨진 봉 = 판단 불가 → 아직 안 끝남(Gemini 심판)
        t, o = int(x["t"]), float(x["o"])
        if t >= end:
            return {"why": "기한", "px": o, "t": t, "roi": roi(entry, o)}
        if x["h"] >= cur:
            px = max(o, cur)
            return {"why": "손절", "px": px, "t": t, "roi": roi(entry, px)}
        if limit_entry and n == 0:
            continue
        q = (1 - x["l"] / entry) / d
        if not math.isfinite(q):                  # 극단값 넘침 = 판단 불가 → 아직 안 끝남 (감사 지적 · floor OverflowError 막기)
            return None
        m = math.floor(q)
        if m >= 2:
            cur = min(cur, entry * (1 - (m - 1) * d))
    return None
