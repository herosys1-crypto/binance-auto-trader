"""🧪 Fix 549 급등 정점 1번이 손절된 뒤 「꼭대기 근처에서 다시 SHORT」 — 순수 함수 · 그림자 전용 (2026-12-14 사장님 「그림자로 개발해서 서버에 배포해줘」).

근거: scripts/entry_condition_study/pump_near_top_{reentry_study,check,slip}_2026_12_14.py — 135칸 중 사전 기준 통과 0, 가장 일관된 후보 하나를 값 고정해 앞으로의 기록으로만 가린다.
재진입 자리(손절된 시간봉이 끝난 뒤 240시간 안 · 15분봉 마감마다 · 다음 15분봉 시가):
  ① 손절가보다 +20% 이상 더 오른 적이 있고 ② 1시간 거래량이 지난 13시간 안에 그 앞 72시간 평균의 4배 이상 터진 뒤 마지막 마감 시간이 그 절반 이하이고
  ③ 15분봉 RSI14<50 · MACD 히스토그램<0 · OBV<20평균 · CCI20<0 모두.
  「새로」의 정의(연구와 같음): t0(또는 앞 시도의 진입) 뒤에 ②③ 이 아닌 봉이 **한 번이라도** 있었고, 지금 ②③ 이 맞고 ① 과 free 도 지났으면 들어간다.
  그래서 ②③ 이 이어지는 동안 ① 이나 free 가 뒤늦게 풀려도 들어간다 — 시작부터 줄곧 맞던 경우만 한 번 풀릴 때까지 기다린다.
손절 = 그때까지의 꼭대기 +3%(가격 3~30% 로 제한) · 2배 · 25% 사다리 익절 · 확장 없음 · 손절되면 같은 조건이 새로 맞을 때 최대 3번까지.
값은 Claude가 정함(연구에서 고른 값) — 판정 전에는 바꾸지 않는다. 체결 미끄러짐 1%씩 = ROI 에서 −4%p (SLIP_ROI).
"""
from __future__ import annotations

import json
from dataclasses import dataclass

from app.services import pump_flip_confirm as C

H1, M15 = C.H1, 900_000
WARM = 500                                # 손절 앞 15분봉 수(지표 시작값·거래량 평균) — 연구와 같음
MIN_WARM = 100
BASE_H = 84                               # 거래량 비교에 필요한 앞 시간 수(평균 72 + 최근 12) — 모자라면 판정하지 않는다(상장 직후)
LEV = 2
SLIP_ROI = 2 * LEV * 1.0                  # 들어갈 때·나올 때 각 1% 밀림
CAUSE = "손절"


@dataclass(frozen=True)
class Params:
    wait_h: int = 240
    rise: float = 0.20
    vol_mul: float = 4.0
    vol_cut: float = 0.5
    sl_buf: float = 0.03
    sl_min: float = 0.03
    sl_max: float = 0.30
    tries: int = 3

    @classmethod
    def from_raw(cls, raw: str | None) -> "Params":
        """설정 JSON → 범위 밖·깨진 값은 기본값."""
        try:
            d = json.loads(raw) if raw else {}
        except (TypeError, ValueError):
            d = {}
        d = d if isinstance(d, dict) else {}

        def num(k, lo, hi):
            v = d.get(k)
            return v if isinstance(v, (int, float)) and not isinstance(v, bool) and lo <= v <= hi else getattr(cls, k)
        return cls(wait_h=int(num("wait_h", 12, 240)), rise=float(num("rise", 0, 2)), vol_mul=float(num("vol_mul", 1, 20)),
                   vol_cut=float(num("vol_cut", 0.05, 1)), sl_buf=float(num("sl_buf", 0.005, 0.2)), tries=int(num("tries", 1, 3)))


def stop_price(entry: float, peak: float, p: Params) -> float:
    """손절가 = 꼭대기 + 여유, 진입가에서 3~30% 사이."""
    return entry * (1 + min(p.sl_max, max(p.sl_min, peak * (1 + p.sl_buf) / entry - 1)))


def _hours(b: list[dict]) -> tuple[dict[int, int], list[float]]:
    """마감된 15분봉 4개 = 1시간. → ({시간 끝: 순번}, [거래량])"""
    i0 = next((i for i, x in enumerate(b) if x["t"] % H1 == 0), len(b))
    q = [b[i:i + 4] for i in range(i0, len(b) - 3, 4)]
    return {z[0]["t"] + H1: n for n, z in enumerate(q)}, [sum(x["v"] for x in z) for z in q]


def find_retry(bars: list[dict], t0: int, ref: float, p: Params, start: int | None = None, free: int = 0) -> tuple[int, float, float] | str | None:
    """다시 들어갈 자리 (시각, 가격, 그때까지의 꼭대기) | "expired" | "void" | "nodata" | None(아직).
    bars = 15분봉 [{t,o,h,l,c,v,done}] (t0 앞 WARM 개 포함) · t0 = 손절된 시간봉의 끝 · ref = 손절 체결가.
    start = 이 봉부터 조건을 새로 본다(앞 시도의 진입 봉) · free = 이 시각 전에는 들어가지 않는다(앞 시도가 닫힌 시각). 꼭대기는 늘 t0 부터 센다."""
    b: list[dict] = []
    for x in bars:
        if b and x["t"] != b[-1]["t"] + M15:
            if x["t"] >= t0:
                break                                        # 빠진 봉 뒤는 믿지 않는다
            b = []
        b.append(x)
    i0 = next((i for i, x in enumerate(b) if x["t"] >= t0), None)
    end = t0 + p.wait_h * H1
    if i0 is None:
        return None
    if i0 < MIN_WARM or b[i0]["t"] != t0:
        return "nodata"
    done = [x for x in b if x["done"]]
    weak, (at, vol) = C.bearish(done), _hours(done)
    pk, fresh, start = ref, False, t0 if start is None else start
    for i in range(i0, len(b)):
        x = b[i]
        if C.is_break(b[i - 1]["c"], x["o"]):
            return "void"
        if not x["done"]:
            return None
        pk, nxt = max(pk, x["h"]), x["t"] + M15
        if nxt >= end:
            return "expired"
        if x["t"] < start:
            continue
        n = at.get(nxt // H1 * H1)
        ok = False
        if weak[i] and n is not None and n >= BASE_H:
            top = max(vol[n - 12:n + 1])
            ok = top > 0 and top >= p.vol_mul * sum(vol[n - 84:n - 12]) / 72 and vol[n] <= p.vol_cut * top
        if not ok:
            fresh = True
        elif fresh and nxt >= free and pk >= ref * (1 + p.rise):
            if i + 1 >= len(b):
                return None                                  # 다음 봉이 아직 안 열렸다
            o = b[i + 1]["o"]
            return "void" if C.is_break(x["c"], o) else (nxt, o, pk)
    return None


def first_hour(part: list[dict], entry: float, entry_ts: int, now: int) -> dict | None:
    """진입한 시간의 남은 15분봉들 → 1시간봉 하나(연구와 같은 재생용). 그 시간이 안 끝났거나 봉이 모자라면 None."""
    h0 = entry_ts // H1 * H1
    q = [x for x in part if entry_ts <= x["t"] < h0 + H1 and x["done"]]
    if now < h0 + H1 or [x["t"] for x in q] != list(range(entry_ts, h0 + H1, M15)):
        return None
    return {"t": h0, "o": entry, "h": max(x["h"] for x in q), "l": min(x["l"] for x in q), "c": q[-1]["c"], "v": 0.0, "done": True}


def replay(entry: float, sl: float, head: dict, hours: list[dict]) -> dict:
    """진입부터 — 실주문과 같은 25% 사다리·−5%p 추적·손절 먼저 (2배)."""
    return C.replay(entry, sl, head["t"], [head, *[x for x in hours if x["t"] > head["t"]]], lev=LEV, sl_why=CAUSE)


def slipped(roi: float) -> float:
    """들어갈 때·나올 때 1%씩 밀렸다면 — 증거금보다 더 잃지는 않는다."""
    return max(-100.0, roi - SLIP_ROI)
