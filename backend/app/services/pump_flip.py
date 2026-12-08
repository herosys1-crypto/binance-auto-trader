"""급등 정점 SHORT · 돌파 LONG (D-148 · 2026-12-01 사장님 「좋은 제안으로 검증을 통해서 자동매매가능한 로직을 만들어서 가상매매를 진행후 완벽하게 만들어줘」).

순수 함수만 — 주문·DB·네트워크 없음. 워커(workers/pump_flip_worker.py)가 봉을 넣고 상태(dict, JSON 직렬화 가능)를 Redis 에 둔다.

규칙 (근거: docs/spec/SHORT_CHART_CASEBOOK.md 「4H 정점 / 이어가기 갈림 규칙」 · 160일 급등 77건):
  정점 신호(4H 마감 봉 i):
    · 직전 봉까지 48시간 상승 close[i-1]/close[i-13] ≥ rise48 (기본 2.0)
    · 직전 봉 볼밴(20,2) 폭 (상−하)/중 ≥ width (기본 1.0)
    · 직전 3봉 RSI6 최고 ≥ rsi (기본 80)
    · 봉 i 음봉 (close < open) 이고 close < close[i-1]
    · 최근 4봉(i-3..i) 고가가 7일(42봉) 최고가
  SHORT: 신호 뒤 12봉 안에 4H MACD 히스토그램이 2봉 연속 감소한 봉 k(≥ i) 마감에 진입
         · 최근 20일(i-120..i-24) 안에 48h ×1.5 앞선 급등이 없을 것 (2차 급등 제외)
         · k 이전(신호 뒤)에 4H 종가가 hi7 를 넘었으면 SHORT 안 함
         · 손절 = min(peak × 1.02, 진입 × 1.25) · 익절 = 진입 × 0.875 · 기한 10일
  LONG : 신호 뒤 60봉(10일) 안에 4H 종가 > hi7 → 그 봉 종가에 진입
         · 손절 = 진입 × 0.85 · 익절 = 진입 × 1.25 · 기한 10일
  한 종목 한 포지션 · 한 급등에 신호 하나: 신호 뒤 cooldown(기본 10일) 안의 새 정점 신호는 무시한다
  (재현 372건: 같은 급등의 두 번째 이후 신호는 SHORT 17번 −11 · LONG 5번 −71 — 첫 신호만 남김).
청산 판정은 15분봉 고가·저가 — 한 봉에 손절·익절이 둘 다 닿으면 손절(보수) · 시가가 이미 손절가를 넘어 열리면 시가로 체결(갭).
지표는 워커가 항상 4H 200봉으로 계산한다(연구 자료와 같은 길이 — RSI·MACD 시작점 의존을 맞춘다).
"""
from __future__ import annotations

from dataclasses import dataclass, field

FEE_ROUND_TRIP_PCT = 0.10     # 수수료 0.05% × 2 (명목 기준) — 결과 ROI 에서 뺀다
_FRACTIONS = {"short_peak_buf", "short_max_sl", "short_tp", "long_sl", "long_tp", "long_max_dip", "short_min_drop", "long_max_brk"}
_BOUNDS = {"rise48": (1.1, 20.0), "width": (0.1, 10.0), "rsi": (50.0, 100.0), "e3_window": (1, 60), "watch_bars": (1, 180),
           "prior_lookback": (24, 180), "prior_rise": (1.1, 10.0), "hold_ms": (3_600_000, 30 * 86_400_000),
           "cooldown_ms": (0, 60 * 86_400_000),
           "short_max_sl": (0.01, 0.25), "long_sl": (0.01, 0.15),
           "long_max_dip": (0.05, 0.9), "short_min_drop": (0.01, 0.6), "long_max_brk": (0.01, 0.9),
           "max_gap": (0.05, 5.0)}   # 손절 폭은 검증한 한도 안에서만 좁힐 수 있다
_OFF_ZERO = {"long_max_dip", "short_min_drop", "long_max_brk", "max_gap"}
_FIXED = {"leverage"}   # 레버리지 2배 고정(D-144 사장님) — 설정으로 바꾸지 않는다


@dataclass(frozen=True)
class Params:
    rise48: float = 2.0
    width: float = 1.0
    rsi: float = 80.0
    e3_window: int = 12
    watch_bars: int = 60
    prior_lookback: int = 120
    prior_rise: float = 1.5
    short_peak_buf: float = 0.02
    short_max_sl: float = 0.25
    short_tp: float = 0.125
    long_sl: float = 0.15
    long_tp: float = 0.25
    hold_ms: int = 10 * 86_400_000
    leverage: int = 2
    cooldown_ms: int = 10 * 86_400_000
    # Fix 511 손절 줄이기 (0 = 끔 · 사장님 「손절한 경우을 분석하고 그런 문제가 없거나 적게 전략을 만들어줘」 · 180일 재생 근거
    #   scripts/entry_condition_study/pump_sl_study_2026_12_04.py · 값은 Claude가 정함):
    #   long_max_dip   — 감시 중 최저가가 hi7 아래 이 비율보다 깊게 빠졌다가 hi7 를 되찾은 LONG 은 하지 않는다(무너진 뒤 재돌파 = 손절 잦음)
    #   short_min_drop — SHORT 진입가가 감시 중 최고가 아래 이 비율 미만이면 하지 않는다(정점에 너무 붙은 진입 = 손절 잦음)
    long_max_dip: float = 0.0
    short_min_drop: float = 0.0
    # Fix 512 (2026-12-05 사장님 「감시하고 이전 거래를 분석해서 수익이 있는 로직으로 만들어줘」 · 값은 Claude가 정함):
    #   long_max_brk — 돌파 봉 종가가 hi7 위로 이 비율보다 크게 올라 마감한 LONG 은 하지 않는다(과열 봉 종가 추격 = 손절 잦음)
    #   근거 scripts/entry_condition_study/ana_next_2026_12_05.py · 일봉 LONG 8% 초과 13건 −233 / 이하 9건 +128 (두 반기 같은 방향)
    long_max_brk: float = 0.0
    # Fix 532 (2026-12-09 SNXXUSDT 8:1 계약 크기 변경 — 가격 2.06→16.5 불연속을 「48h +624% 급등」으로 읽어 실주문 가족까지 사전 조건 4/4):
    #   max_gap — 판정 창 안에 「시가 ÷ 직전 종가 − 1」 절댓값이 이 값을 넘는 봉(가격 불연속)이 있으면 신호·이전 급등으로 세지 않는다.
    #   24시간 거래라 정상 봉은 시가 ≈ 직전 종가 — 50% 넘는 틈은 계약 변경·데이터 단절뿐. 0 = 끔(옛 동작). 값은 Claude가 정함.
    max_gap: float = 0.5

    @classmethod
    def from_dict(cls, d: dict | None) -> "Params":
        base = cls()
        if not d:
            return base
        kw = {}
        for k, v in d.items():
            if not hasattr(base, k) or k in _FIXED:
                continue
            cur = getattr(base, k)
            try:
                nv = type(cur)(v)
            except (TypeError, ValueError):
                continue
            if k in _OFF_ZERO and nv == 0:                                    # Fix 511 필터는 0 = 끔을 설정으로 줄 수 있다
                kw[k] = 0.0
                continue
            if nv != nv or nv in (float("inf"), float("-inf")) or nv <= 0:   # NaN·무한·0 이하는 기본값 유지
                continue
            if k in _FRACTIONS and nv >= 1:                                   # 비율은 0~1 (손절·익절가가 음수가 되지 않게)
                continue
            lo_hi = _BOUNDS.get(k)
            if lo_hi and not (lo_hi[0] <= nv <= lo_hi[1]):
                continue
            kw[k] = nv
        return cls(**{**base.__dict__, **kw})


# ─────────────── 지표 (4H 종가 기준) ───────────────
def _ema(xs: list[float], n: int) -> list[float]:
    k = 2 / (n + 1)
    out, e = [], None
    for x in xs:
        e = x if e is None else e + k * (x - e)
        out.append(e)
    return out


def indicators(bars: list[dict]) -> list[dict]:
    """bars: [{t,o,h,l,c}] 오래된 것부터. 각 봉에 rsi6 · up/mb/dn · hist 를 붙인 새 리스트."""
    c = [float(b["c"]) for b in bars]
    out = []
    g = l = 0.0
    n = 6
    macd = [a - b for a, b in zip(_ema(c, 12), _ema(c, 26))]
    sig = _ema(macd, 9)
    for i, b in enumerate(bars):
        rsi = None
        if i >= 1:
            ch = c[i] - c[i - 1]
            up, dn = max(ch, 0.0), max(-ch, 0.0)
            if i <= n:
                g += up / n
                l += dn / n
            else:
                g = (g * (n - 1) + up) / n
                l = (l * (n - 1) + dn) / n
            if i >= n:
                rsi = 100.0 if l == 0 else 100 - 100 / (1 + g / l)
        w = c[max(0, i - 19):i + 1]
        mu = sum(w) / len(w)
        sd = (sum((y - mu) ** 2 for y in w) / len(w)) ** 0.5
        out.append({**b, "rsi6": rsi, "mb": mu, "up": mu + 2 * sd, "dn": mu - 2 * sd, "hist": macd[i] - sig[i]})
    return out


# ─────────────── 판정 ───────────────
def gap_in(b: list[dict], lo: int, hi: int, max_gap: float) -> bool:
    """lo < k ≤ hi 인 봉 k 중 |시가 ÷ 직전 종가 − 1| > max_gap 이 있으면 True (Fix 532 가격 불연속). max_gap ≤ 0 = 끔."""
    if not max_gap or max_gap <= 0:
        return False
    for k in range(max(1, lo + 1), min(hi, len(b) - 1) + 1):
        pc, o = b[k - 1]["c"], b[k]["o"]
        if pc and pc > 0 and o and o > 0 and abs(o / pc - 1.0) > max_gap:
            return True
    return False


def is_peak_signal(b: list[dict], i: int, p: Params) -> bool:
    if i < 42 or i >= len(b):
        return False
    if gap_in(b, i - 42, i, p.max_gap):      # Fix 532: 창 [i−42, i] 안 가격 불연속 = 급등이 아니다
        return False
    x, prev = b[i], b[i - 1]
    if not prev["mb"] or b[i - 13]["c"] <= 0:
        return False
    rise = prev["c"] / b[i - 13]["c"]
    width = (prev["up"] - prev["dn"]) / prev["mb"]
    r3 = max((b[k]["rsi6"] or 0.0) for k in range(i - 3, i))
    top = max(b[k]["h"] for k in range(i - 3, i + 1))
    before = max(b[k]["h"] for k in range(i - 42, i - 3))
    return (rise >= p.rise48 and width >= p.width and r3 >= p.rsi
            and x["c"] < x["o"] and x["c"] < prev["c"] and top >= before)


def had_prior_pump(b: list[dict], i: int, p: Params) -> bool:
    lo = max(12, i - p.prior_lookback)
    return any(b[q - 12]["c"] > 0 and b[q]["c"] / b[q - 12]["c"] >= p.prior_rise and not gap_in(b, q - 12, q, p.max_gap)
               for q in range(lo, max(lo, i - 24)))


def is_e3(b: list[dict], k: int) -> bool:
    return k >= 2 and b[k]["hist"] < b[k - 1]["hist"] < b[k - 2]["hist"]


def near_signal(b: list[dict], p: Params) -> dict:
    """감시 후보 표시용(Fix 506 · 판정에 안 쓴다): 마지막 마감 봉 i 를 「다음 봉의 직전 봉」으로 보고
    다음 4H 마감에 정점 신호가 나려면 필요한 사전 조건 4개 값·충족 수. 다섯째(다음 봉 음봉 마감)는 아직 모른다."""
    out = {"rise": None, "width": None, "rsi3": None, "near_high": None, "met": 0, "hist_down": 0, "gap": False}
    i = len(b) - 1
    if i >= 2:
        h0, h1, h2 = (b[i - k].get("hist") for k in (0, 1, 2))
        if None not in (h0, h1, h2):
            out["hist_down"] = 2 if h0 < h1 < h2 else (1 if h0 < h1 else 0)
    if i < 41:                    # 다음 봉 j=i+1 이 is_peak_signal 의 j ≥ 42 를 만족하는 첫 시점과 같게 (Gemini 심판)
        return out
    out["gap"] = gap_in(b, i - 41, i, p.max_gap)   # Fix 532: 다음 봉 창 [i−41, i+1] 안 불연속 — 있으면 다음 마감에 신호가 나지 않는다
    x = b[i]
    rise = x["c"] / b[i - 12]["c"] if b[i - 12]["c"] > 0 else None
    width = (x["up"] - x["dn"]) / x["mb"] if x.get("mb") else None
    rsi3 = max((b[k].get("rsi6") or 0.0) for k in range(i - 2, i + 1))   # 결측 = 0 (is_peak_signal 과 똑같이)
    # 7일 고점: 다음 봉 자신의 고가는 아직 모른다 → 지금까지 3봉으로만 본다(다음 봉이 새 고점을 찍으면 그걸로도 충족)
    near_high = max(b[k]["h"] for k in range(i - 2, i + 1)) >= max(b[k]["h"] for k in range(i - 41, i - 2))
    out.update(rise=None if rise is None else round(rise, 3), width=None if width is None else round(width, 3),
               rsi3=None if rsi3 is None else round(rsi3, 1), near_high=near_high,
               met=sum((rise is not None and rise >= p.rise48, width is not None and width >= p.width,
                        rsi3 is not None and rsi3 >= p.rsi, near_high)))   # 충족 판정은 반올림 전 값으로 (is_peak_signal 과 같은 비교)
    return out


def roi_pct(side: str, entry: float, exit_: float, leverage: int) -> float:
    move = (entry - exit_) / entry if side == "SHORT" else (exit_ - entry) / entry
    return round(move * leverage * 100 - FEE_ROUND_TRIP_PCT * leverage, 4)


def new_state(prev: dict | None = None) -> dict:
    """IDLE 로 돌아가되 마지막 신호 시각은 남긴다(같은 급등 재신호 막기)."""
    last = (prev or {}).get("last_sig_t")
    return {"mode": "IDLE", "last_sig_t": last} if last is not None else {"mode": "IDLE"}


def on_4h_close(state: dict, b: list[dict], p: Params, tf_ms: int = 4 * 3_600_000) -> tuple[dict, list[dict]]:
    """b = 지표 붙은 마감 봉 리스트(마지막이 방금 마감). 상태 전이와 사건 목록을 돌려준다.
    tf_ms = 봉 길이(기본 4H · Fix 509 1시간봉·일봉 그림자 가족이 다른 값으로 부른다) — 진입 시각 = 봉 시작 + tf_ms.
    봉 수 기준(42봉·13봉·e3_window·watch_bars·prior_lookback)은 봉 길이와 무관하게 봉 수 그대로(연구와 같음)."""
    st = dict(state)
    ev: list[dict] = []
    i = len(b) - 1
    if i < 42:
        return st, ev
    x = b[i]
    mode = st.get("mode", "IDLE")

    if mode == "IDLE":
        last = st.get("last_sig_t")
        if is_peak_signal(b, i, p) and (last is None or x["t"] - last >= p.cooldown_ms):
            hi7 = max(y["h"] for y in b[i - 42:i + 1])
            st = {"mode": "WATCH", "sig_t": x["t"], "last_sig_t": x["t"], "hi7": hi7, "peak": hi7, "bars": 0,
                  "prior": had_prior_pump(b, i, p), "low": x["l"]}
            ev.append({"type": "signal", "t": x["t"], "hi7": hi7, "prior": st["prior"]})
            mode = "WATCH"
        else:
            return st, ev

    if mode == "WATCH":
        meta = {"sig_t": st["sig_t"], "hi7": st["hi7"], "prior": st["prior"]}   # 진입 사건이 신호 정보를 직접 들고 간다
        if x["t"] != st["sig_t"]:
            st["bars"] += 1
            st["peak"] = max(st["peak"], x["h"])
            if st.get("low") is None:      # Fix 511 배포 전 WATCH: 신호 봉부터의 저가를 받은 봉에서 되살린다
                lows = [y["l"] for y in b if y["t"] >= st["sig_t"]]
                st["low"] = min(lows) if lows else None
            else:
                st["low"] = min(st["low"], x["l"])
            if x["c"] > st["hi7"]:
                e = x["c"]
                dip = 1 - st["low"] / st["hi7"] if st.get("low") is not None and st["hi7"] else None
                if p.long_max_dip > 0 and dip is not None and dip > p.long_max_dip:
                    # Fix 511: 연구에선 이 LONG 이 끝날 때까지 종목이 막혀 있었다 → 감시를 끝내 같은 뜻(재신호는 cooldown 이 막는다)
                    ev.append({"type": "skip", "side": "LONG", "t": x["t"], "why": f"dip {dip * 100:.1f}% > {p.long_max_dip * 100:.0f}%", **meta})
                    return new_state(st), ev
                brk = e / st["hi7"] - 1 if st["hi7"] else None
                # 경계는 가격으로 비교한다(108/100-1 = 0.08000000000000007 이라 비율 비교면 정확히 8% 도 막힌다 · /duel 감사)
                if p.long_max_brk > 0 and brk is not None and e > st["hi7"] * (1 + p.long_max_brk):
                    # Fix 512: 고점을 너무 크게 뚫고 마감 = 과열 봉 종가 추격 → 감시를 끝낸다(dip 과 같은 뜻)
                    ev.append({"type": "skip", "side": "LONG", "t": x["t"], "why": f"brk {brk * 100:.1f}% > {p.long_max_brk * 100:.0f}%", **meta})
                    return new_state(st), ev
                st = {"mode": "LONG", "entry": e, "entry_t": x["t"] + tf_ms,
                      "sl": e * (1 - p.long_sl), "tp": e * (1 + p.long_tp), "sig_t": st["sig_t"], "last_sig_t": st["sig_t"]}
                ev.append({"type": "open", "side": "LONG", "price": e, "t": st["entry_t"], "sl": st["sl"], "tp": st["tp"], **meta})
                return st, ev
        if (not st["prior"] and st["bars"] <= p.e3_window and is_e3(b, i)):
            e = x["c"]
            drop = 1 - e / st["peak"] if st["peak"] else None
            if p.short_min_drop > 0 and drop is not None and drop < p.short_min_drop:
                ev.append({"type": "skip", "side": "SHORT", "t": x["t"], "why": f"drop {drop * 100:.1f}% < {p.short_min_drop * 100:.0f}%", **meta})
                return new_state(st), ev
            sl = min(st["peak"] * (1 + p.short_peak_buf), e * (1 + p.short_max_sl))
            st = {"mode": "SHORT", "entry": e, "entry_t": x["t"] + tf_ms, "sl": sl,
                  "tp": e * (1 - p.short_tp), "sig_t": st["sig_t"], "last_sig_t": st["sig_t"]}
            ev.append({"type": "open", "side": "SHORT", "price": e, "t": st["entry_t"], "sl": sl, "tp": st["tp"], **meta})
            return st, ev
        if st["bars"] >= p.watch_bars:
            ev.append({"type": "expire", "t": x["t"]})
            return new_state(st), ev
    return st, ev


def close_event(st: dict, price: float, t: int, why: str, p: Params) -> dict:
    side = st["mode"]
    return {"type": "close", "side": side, "entry": st["entry"], "price": price, "t": t, "why": why,
            "roi": roi_pct(side, st["entry"], price, p.leverage), "entry_t": st["entry_t"], "sig_t": st.get("sig_t")}


def on_15m_bar(state: dict, bar: dict, p: Params) -> tuple[dict, list[dict]]:
    """열린 포지션의 손절·익절·기한 판정 (15분봉 마감, 진입 뒤 봉만)."""
    st = dict(state)
    side = st.get("mode")
    if side not in ("SHORT", "LONG") or bar["t"] < st["entry_t"]:
        return st, []
    end_t = bar["t"] + 15 * 60_000
    if side == "SHORT":
        if bar["h"] >= st["sl"]:
            return new_state(st), [close_event(st, max(bar["o"], st["sl"]), end_t, "손절", p)]
        if bar["l"] <= st["tp"]:
            return new_state(st), [close_event(st, st["tp"], end_t, "익절", p)]
    else:
        if bar["l"] <= st["sl"]:
            return new_state(st), [close_event(st, min(bar["o"], st["sl"]), end_t, "손절", p)]
        if bar["h"] >= st["tp"]:
            return new_state(st), [close_event(st, st["tp"], end_t, "익절", p)]
    if end_t - st["entry_t"] >= p.hold_ms:
        return new_state(st), [close_event(st, bar["c"], end_t, "기한", p)]
    return st, []
