"""🧪 Fix 543 급등 정점 SHORT 「내려온 것을 확인하고 진입」 — 순수 함수 (2026-12-14 사장님 「Fix 543 그림자 로직 개발 진행해줘」).

근거: scripts/entry_condition_study/pump_confirm_entry_study_2026_12_14.py — 손절 52건 중 46건이 24시간 안에 손절된 뒤 10일 안에
  진입가로 돌아왔다(너무 이른 진입). 신호가보다 3~10% 내려온 1시간봉 종가를 보고 들어가면 앞 18개월·최근 6개월 모두 +.
갈래: 00 = 바로 · 03 = 3% 확인 · 10 = 10% 확인 (셋은 같은 청산) ·
  i4 = 3% 확인 + 지표 합의(사장님 「보조지표의 rsi macd obv cci 지표를 같이 활용해서 … 성공율이 90% 이상이면 좋을것 같아」):
  RSI14<50 · MACD 히스토그램<0 · OBV<OBV 20평균 · CCI20<0 가 1시간봉·4시간봉 **둘 다** 4개 모두 → 익절 가격 8% 전량 · 손절 40%.
  (근거 pump_confirm_indicator_study/check_2026_12_14.py — 102건 승 91.2%(본전 83.7%) · 지면 원금 −80% 라 승률만 보지 않는다)
  s6·n1 = i4 와 같은 진입 · **레버리지 1배** · 익절 가격 12.5% 전량 (Fix 546 · 2026-12-14 사장님 「레버리지를 사용하지 않고 숏으로 진입하고 손절을 하지 않은 방식」
  → 「두 가지 모두 그림자로 개발」): s6 = 손절 60% · n1 = 손절 없음 — 1배도 약 +95% 에서 거래소 강제청산이라 그 직전 +90% 에서 먼저 닫는다.
  (근거 no_stop_1x_check_2026_12_14.py — s6 101건 91.1% +5,898 · n1 99건 94.9% +6,961 · 증거금 1,000)
  g1 = 신호 뒤 내려오지 않았어도 **지표 8개가 처음 모두 약세가 된 1시간봉**의 다음 시가 · 1배 · 익절 10% 전량 · 손절 60% (Fix 547 · 2026-12-14 사장님
  「1번 개선안으로 개발하고 배포까지」 — 급등 정점 4H(1번) 실주문이 이 갈래를 주문한다). 근거 pump_4h_winrate_*_2026_12_14.py — 118건 94.1% +6,664.
  📐 확장 갈래(Fix 548 · 2026-12-14 사장님 「진입 1000 … -58% 에 500 … 전체 1500 이 -60% 면 손절 … tp1 25% 부터 분할 익절」 · 「이걸로 개발해서 자동매매를
  진행해줘 나머진 만들고 그림자로」): g2 = 1번 진입(g1)·2배 · h2 = 3번 진입(s6)·2배 — 이 둘이 실주문 신호 · g3·h3 = 같은 것 1배(그림자만).
  손실 −58%(증거금 대비)에 첫 증거금의 절반만큼 수량을 한 번 더한다(첫 익절 전에만) · 손절 = 합친 증거금의 60% · 익절 = 아래 25% 사다리.
  roi 는 **첫 증거금** 대비라 확장한 손절은 −90% 근처로 찍힌다. 근거 pump_extend_500_study_2026_12_14.py — 1번 2배 117건 88.9% +14,916 · 3번 2배 100건 87.0% +10,304.
  ⬆ 오른 뒤 진입 갈래(Fix 555 · 2026-12-15 사장님 「급등 정점 SHORT는 진입한 뒤 잠깐 더 오르고 나서 떨어지는 경우가 많습니다. 이경우에 진입하는걸로
  만들어줘」): g4 = 1번 진입 자리(g2)·h4 = 3번 진입 자리(h2)가 난 뒤 그 가격보다 r_up(3%) 오른 자리에 지정가 SHORT · r_wait_h(72시간) 안에 안 오르면 미진입 ·
  2배 · 확장 없음 · 손절 가격 +r_sl(30% = 증거금 −60%) · 익절 = 25% 사다리. 근거 pump_rise_entry_study_2026_12_15.py — 안 본 자료 1번 31건 74.2% +987(바로 진입 +472) ·
  3번 31건 +971(+339) · 쓴 자료는 바로 진입과 비슷(1번 +9,281 vs +9,339) · 30건이라 우연 범위 안.
청산 = 실주문 엔진 흉내(1시간봉): TP1 25 부터 5 간격으로 남은 수량 25%씩 · 첫 익절 뒤 고점 −5%p 추적 · 손절 = 행의 sl_price.
  연구 재생(pump_stop_rescue_study_2026_12_13.sim "now")과 같은 값이 나와야 한다(시험으로 고정). SHORT 전용 · 주문 없음.
"""
from __future__ import annotations

import json
from dataclasses import dataclass

H1 = 3_600_000
LEV = 2
COST = 0.001                                        # 체결마다 명목 대비(수수료 0.05% + 슬리피지 0.05%) — 연구와 같음
TP_LADDER = tuple(25.0 + 5.0 * k for k in range(20))   # 실주문 TP1 25 · +5 간격 · TP20 까지
TP_PART = 0.25
TRAIL = 5.0
MAX_DAYS = 60                                       # 실주문은 기한 없음 — 기록이 영원히 열려 있지 않게만 (Claude가 정함)
MAX_GAP = 0.5                                       # 1시간봉 시가/직전 종가 차이 50%↑ = 계약 변경 같은 가격 단절 (Fix 532 와 같은 값)
ARMS = {"00": 0.0, "03": 0.03, "10": 0.10, "i4": 0.03, "s6": 0.03, "n1": 0.03, "g1": None, "g2": None, "g3": None, "h2": 0.03, "h3": 0.03, "g4": None, "h4": 0.03}      # None = 가격 조건 없음(지표만)
IND_ARM = "i4"
IND_ARMS = {"i4": 2, "s6": 1, "n1": 1, "g1": 1, "g2": 2, "g3": 1, "h2": 2, "h3": 1, "g4": 2, "h4": 2}     # 지표 합의로 들어가는 갈래 → 레버리지 (i4·s6·n1 은 진입이 같다 · g1 은 가격 조건 없음)
NO_STOP_ARM = "n1"
EXT_ARMS = frozenset({"g2", "g3", "h2", "h3"})      # 포지션 확장 한 번 + 25% 사다리 (Fix 548)
RISE_ARMS = frozenset({"g4", "h4"})                 # 진입 자리 뒤 r_up 오른 자리에 지정가 · 확장 없음 · 25% 사다리 (Fix 555)
LADDER_ARMS = EXT_ARMS | RISE_ARMS                  # 전량 익절가가 아니라 사다리로 닫는 지표 갈래
EXT_MAX_ROI = 70.0                                       # 봉 시가가 이미 이 손실을 넘으면 확장 없이 손절 (실주문 pump_flip_live.EXT_MAX_ROI 와 같다)
IND_WARM = 100 * 4 * H1                             # 지표 예열 = 4시간봉 100개 (RSI·EMA 시작값 영향이 사라지는 길이)
IND_MIN = 34                                        # 지표가 나오기 시작하는 봉 수 (연구와 같음)


@dataclass(frozen=True)
class Params:
    wait_h: int = 120                               # 확인을 기다리는 시간 (연구 값)
    sl: float = 0.25                                # 손절 가격폭 (실주문 최대 손절 −50% ÷ 2배)
    ind_tp: float = 0.08                            # 지표 합의 갈래의 익절·손절 가격폭 (연구 값)
    ind_sl: float = 0.40
    one_tp: float = 0.125                           # 1배 갈래(s6·n1) 익절 · s6 손절 · n1 강제청산 직전 멈춤 (가격폭 · Fix 546 연구 값)
    one_sl: float = 0.60
    one_cap: float = 0.90
    g_tp: float = 0.10                              # g1 갈래(Fix 547) 익절·손절 가격폭
    g_sl: float = 0.60
    x_sl: float = 0.60                              # 확장 갈래(Fix 548): 손절·확장 = 증거금 대비 손실 비율(가격폭 아님) · 확장 크기 = 첫 증거금의 몇 배 (사장님 값)
    x_at: float = 0.58
    x_part: float = 0.50
    r_up: float = 0.03                              # 오른 뒤 진입 갈래(Fix 555): 진입 자리보다 몇 % 오른 곳에 지정가 · 기다리는 시간 · 손절 가격폭 — Claude가 정함(연구 값)
    r_wait_h: int = 72
    r_sl: float = 0.30

    def ext(self, arm: str) -> tuple[float, float, float] | None:
        """확장 갈래의 (확장 손실 %, 확장 크기, 손절 %) — 그 밖은 None."""
        return (round(self.x_at * 100, 6), self.x_part, round(self.x_sl * 100, 6)) if arm in EXT_ARMS and self.x_at < self.x_sl else None

    def exits(self, arm: str) -> tuple[float, float]:
        """지표 합의 갈래의 (익절, 손절) 가격폭. 확장 갈래의 익절 = 첫 익절(TP1) 자리."""
        if arm in EXT_ARMS:
            return TP_LADDER[0] / 100 / IND_ARMS[arm], self.x_sl / IND_ARMS[arm]
        if arm in RISE_ARMS:
            return TP_LADDER[0] / 100 / IND_ARMS[arm], self.r_sl
        return {"i4": (self.ind_tp, self.ind_sl), "s6": (self.one_tp, self.one_sl), "n1": (self.one_tp, self.one_cap), "g1": (self.g_tp, self.g_sl)}[arm]

    @classmethod
    def from_raw(cls, raw: str | None) -> "Params":
        """설정 JSON → 범위 밖·깨진 값은 기본값."""
        try:
            d = json.loads(raw) if raw else {}
        except (TypeError, ValueError):
            d = {}
        d = d if isinstance(d, dict) else {}

        def num(k, lo, hi, default):
            v = d.get(k, default)
            ok = isinstance(v, (int, float)) and not isinstance(v, bool) and lo <= v <= hi      # NaN 은 비교에서 걸러진다
            return v if ok else default
        return cls(wait_h=int(num("wait_h", 12, 240, cls.wait_h)), sl=float(num("sl", 0.05, 0.40, cls.sl)),
                   ind_tp=float(num("ind_tp", 0.02, 0.30, cls.ind_tp)), ind_sl=float(num("ind_sl", 0.05, 0.45, cls.ind_sl)),
                   one_tp=float(num("one_tp", 0.02, 0.45, cls.one_tp)), one_sl=float(num("one_sl", 0.05, 0.85, cls.one_sl)),
                   one_cap=float(num("one_cap", 0.60, 0.92, cls.one_cap)),
                   g_tp=float(num("g_tp", 0.02, 0.45, cls.g_tp)), g_sl=float(num("g_sl", 0.05, 0.85, cls.g_sl)),
                   x_sl=float(num("x_sl", 0.05, 0.80, cls.x_sl)), x_at=float(num("x_at", 0.05, 0.79, cls.x_at)),
                   x_part=float(num("x_part", 0.05, 1.0, cls.x_part)),
                   r_up=float(num("r_up", 0.005, 0.30, cls.r_up)), r_wait_h=int(num("r_wait_h", 1, 240, cls.r_wait_h)),
                   r_sl=float(num("r_sl", 0.05, 0.45, cls.r_sl)))


def is_break(prev_c: float, o: float) -> bool:
    return prev_c > 0 and o > 0 and abs(o / prev_c - 1) > MAX_GAP


def _ema(x: list[float], n: int) -> list[float]:
    a, o = 2 / (n + 1), [x[0]]
    for v in x[1:]:
        o.append(o[-1] + a * (v - o[-1]))
    return o


def bearish(b: list[dict]) -> list[bool]:
    """봉마다 RSI14<50 · MACD(12,26,9) 히스토그램<0 · OBV<20평균 · CCI20<0 이 모두인가 (그 봉 마감까지만 사용 · 앞 34봉은 False)."""
    if not b:
        return []
    c = [x["c"] for x in b]
    macd = [p - q for p, q in zip(_ema(c, 12), _ema(c, 26))]
    sig, tp = _ema(macd, 9), [(x["h"] + x["l"] + x["c"]) / 3 for x in b]
    obv, g, d, out = [0.0], 0.0, 0.0, [False]
    for i in range(1, len(b)):
        m = c[i] - c[i - 1]
        up, dn = max(m, 0.0), max(-m, 0.0)
        obv.append(obv[-1] + (b[i]["v"] if m > 0 else -b[i]["v"] if m < 0 else 0.0))
        g, d = (g + up / 14, d + dn / 14) if i <= 14 else ((g * 13 + up) / 14, (d * 13 + dn) / 14)
        if i < IND_MIN:
            out.append(False)
            continue
        rsi = 100 - 100 / (1 + g / d) if d else 100.0
        w = tp[i - 19:i + 1]
        out.append(rsi < 50 and macd[i] < sig[i] and obv[i] < sum(obv[i - 19:i + 1]) / 20 and tp[i] < sum(w) / 20)   # CCI<0 ⇔ 대표가 < 20평균
    return out


def indicator_gate(rows: list[dict]) -> dict[int, bool]:
    """1시간봉 시작 시각 → 그 봉 마감 순간 1시간봉과 「마지막으로 마감된 4시간봉」이 둘 다 약세 합의인가. 빠진 봉이 있으면 그 앞은 버린다."""
    r: list[dict] = []
    for x in rows:
        if not x["done"]:
            break
        if r and x["t"] != r[-1]["t"] + H1:
            r = []
        r.append(x)
    h4 = [r[i:i + 4] for i in range(next((i for i, x in enumerate(r) if x["t"] % (4 * H1) == 0), len(r)), len(r) - 3, 4)]
    big = [{"t": q[0]["t"], "h": max(x["h"] for x in q), "l": min(x["l"] for x in q), "c": q[3]["c"], "v": sum(x["v"] for x in q)} for q in h4]
    closed = {b["t"] + 4 * H1: z for b, z in zip(big, bearish(big))}
    return {x["t"]: z and closed.get((x["t"] + H1) // (4 * H1) * 4 * H1, False) for x, z in zip(r, bearish(r))}


def find_entry(sig_px: float, sig_ts: int, rows: list[dict], drop: float | None, wait_h: int,
               gate: dict[int, bool] | None = None) -> tuple[int, float] | str | None:
    """신호 뒤 처음으로 1시간봉 종가가 sig_px×(1−drop) 이하로 마감한 봉의 **다음 봉 시가**. → (시각, 가격) | "expired" | "void" | None(아직).
    rows = sig_ts 부터 이어진 1시간봉 [{t,o,h,l,c,done}] — 빠진 봉이 있으면 그 뒤는 믿지 않는다. gate = 확인 봉이 함께 만족해야 할 조건.
    drop None = 가격은 보지 않고 gate 만(Fix 547) — 신호 봉이 마감된 순간(sig_ts)부터 본다. gate 없이 부르면 들어가지 않는다."""
    if drop is not None and drop <= 0:
        return sig_ts, sig_px
    level = float("inf") if drop is None else sig_px * (1 - drop) * (1 + 1e-12)       # 정확히 −3% 가 부동소수 오차로 빠지지 않게
    want, prev_c, armed = sig_ts, sig_px, drop is None and gate is not None and gate.get(sig_ts - H1, False)
    for x in rows:
        if x["t"] < sig_ts:
            continue
        if x["t"] != want:
            return None
        if is_break(prev_c, x["o"]):
            return "void"
        if armed:
            return x["t"], x["o"]
        if x["t"] >= sig_ts + wait_h * H1:
            return "expired"
        if not x["done"]:
            return None
        armed = x["c"] <= level and (drop is not None if gate is None else gate.get(x["t"], False))
        want, prev_c = want + H1, x["c"]
    return "expired" if not armed and want >= sig_ts + wait_h * H1 else None


def find_rise(base_ts: int, base_px: float, rows: list[dict], up: float, wait_h: int) -> tuple[int, float] | str | None:
    """진입 자리(base_ts 봉 시가 base_px)가 난 뒤 base_px×(1+up) 지정가 SHORT 가 처음 닿는 봉 → (그 봉 시각, 체결가) | "expired" | "void" | None(아직).
    체결가 = max(지정가, 그 봉 시가)(위로 건너뛰어 열리면 시가) · 닿은 봉은 진행 중이어도 체결로 본다(지정가는 닿는 순간 체결) ·
    base_ts 부터 wait_h 개 봉 안에서만 · 빠진 봉이 있으면 그 뒤는 믿지 않는다 · 가격 단절(MAX_GAP)이면 무효."""
    level = float(f"{base_px * (1 + up):.10g}")         # 지정가를 유효숫자 10자리로 정규화(100×1.03 의 오차 → 103) 뒤 그대로 비교 — 그보다 낮은 고가는 체결 아님(Codex)
    want, prev_c = base_ts, base_px
    for x in rows:
        if x["t"] < base_ts:
            continue
        if x["t"] != want:
            return None
        if x["t"] >= base_ts + wait_h * H1:
            return "expired"
        if x["t"] > base_ts and is_break(prev_c, x["o"]):
            return "void"
        if x["h"] >= level:
            return x["t"], max(level, x["o"])
        if not x["done"]:
            return None
        want, prev_c = want + H1, x["c"]
    return "expired" if want >= base_ts + wait_h * H1 else None


def replay(entry: float, sl: float, entry_ts: int, rows: list[dict], tp_all: float | None = None,
           lev: int = LEV, sl_why: str = "손절", ext: tuple[float, float, float] | None = None, fill_bar: bool = False) -> dict:
    """진입부터 마감된 1시간봉을 차례로 — 같은 입력이면 늘 같은 답(상태 저장 없음). roi = 증거금 대비 %(비용·부분 익절 포함).
    tp_all 을 주면 사다리·추적 대신 그 가격에서 전량 익절(지표 합의 갈래). 1배는 격리 증거금이 전부라 −100% 밑으로 내려가지 않는다.
    ext = (확장 손실 %, 크기, 손절 %): 첫 익절 전에 손실이 그만큼 되면 한 번 더한다 → 평단·손절가가 바뀐다(Fix 548). 그 봉에서는 익절을 보지 않는다(보수적).
    fill_bar = 진입 봉 안에서 지정가로 체결된 갈래(Fix 555) — 1시간봉으로는 체결 전·후 순서를 모르므로 그 봉에서는 손절만 보고 익절·고점은 다음 봉부터(보수적)."""
    avg, w, added = entry, 1.0, False                        # 평단 · 증거금(첫 증거금 = 1)
    roi = lambda px: (avg - px) / avg * 100 * lev            # noqa: E731
    px_of = lambda r: avg * (1 - r / (100 * lev))            # noqa: E731
    leg = lambda q, px: q * w * (roi(px) - 100 * lev * COST * px / avg)   # noqa: E731 — 그 몫의 손익 − 정리 비용 (첫 증거금 대비 %)
    real, qty, k, peak = -100.0 * lev * COST, 1.0, 0, -1e9
    want, prev_c, last_ts = entry_ts, entry, entry_ts

    def out(status, px=None, why=None, ts=None, r=None):
        return {"status": status, "exit_px": px, "why": why, "closed_ts": ts, "roi": r, "tp_n": k, "added": added,
                "peak": round(peak, 2) if peak > -1e9 else None, "last_ts": last_ts,
                "mark_roi": None if why == "무효" else round(real + leg(qty, px if px is not None else prev_c), 4)}

    for x in rows:
        if x["t"] < entry_ts:
            continue
        if x["t"] != want or not x["done"]:
            break
        t_end, o, h, l, c = x["t"] + H1, x["o"], x["h"], x["l"], x["c"]
        if is_break(prev_c, o):
            return out("CLOSED", o, "무효", x["t"])
        last_ts = t_end
        grew = False
        if ext and not added and not k and h >= px_of(-ext[0]) and o <= px_of(-EXT_MAX_ROI):      # 손절보다 먼저 닿는다 — 실주문도 손절 판정 앞에서 확장한다
            a = max(o, px_of(-ext[0]))
            avg, w, added, grew = (w + ext[1]) / (w / avg + ext[1] / a), w + ext[1], True, True
            real -= 100.0 * lev * COST * ext[1]
            sl = px_of(-ext[2])
        if h >= sl:                                          # 같은 봉 안이면 손절 먼저(보수적)
            px = max(o, sl)
            r = real + leg(qty, px)
            return out("CLOSED", px, sl_why, t_end, max(r, -100.0 * w) if lev == 1 or ext else r)
        if grew or (fill_bar and x["t"] == entry_ts):
            want, prev_c = want + H1, c
            continue
        if tp_all is not None:
            if l <= tp_all:
                return out("CLOSED", tp_all, "익절", t_end, real + leg(qty, tp_all))
        elif k and roi(h) <= peak - TRAIL:                   # 앞 봉까지의 고점 기준
            px = max(px_of(peak - TRAIL), o)
            return out("CLOSED", px, "추적", t_end, real + leg(qty, px))
        while tp_all is None and k < len(TP_LADDER) and l <= px_of(TP_LADDER[k]):
            part = qty * TP_PART
            real += leg(part, px_of(TP_LADDER[k]))
            qty -= part
            k += 1
        peak = max(peak, roi(l))
        if k and roi(c) <= peak - TRAIL:
            return out("CLOSED", c, "추적", t_end, real + leg(qty, c))
        if t_end - entry_ts >= MAX_DAYS * 24 * H1:
            return out("CLOSED", c, "기한", t_end, real + leg(qty, c))
        want, prev_c = want + H1, c
    return out("OPEN")
