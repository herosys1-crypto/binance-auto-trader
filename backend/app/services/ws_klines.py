"""📡 공용 봉 저장소 — 순수 함수 (2026-12-16 사장님 「1단계 개발 진행해줘」 · 기획 docs/spec/SYMBOL_SCAN_COVERAGE_PLAN_2026-12-16.md 단계 A).

주문·판정 없음. 워커(workers/market_kline_stream.py)가 웹소켓 1시간봉 마감 이벤트와 REST 메우기 결과를 여기로 넣는다.
봉 = {"t","o","h","l","c","v"} (t = 봉 시작 ms, 오름차순). 마감 봉만 저장한다.

불변식(속성 테스트 tests/properties/test_pbt_ws_klines.py):
  · merge 결과는 t 오름차순 · 중복 없음 · 길이 ≤ cap · 마감 봉만(t + step ≤ now)
  · 같은 t 는 새 값이 이긴다(REST 로 다시 받은 확정 봉이 웹소켓 값을 고친다)
  · 넣는 순서와 상관없이 같은 집합이면 같은 결과(마지막 값 규칙 제외)
4시간봉은 1시간봉 4개(UTC 0·4·8·…시 시작)를 묶어 만든다 — 4개가 다 있고 연속일 때만.
"""
from __future__ import annotations

import math
from typing import Iterable

M15 = 900_000
H1 = 3_600_000
H4 = 4 * H1
STEP = {"15m": M15, "1h": H1, "4h": H4}
CAP = {"15m": 500, "1h": 500, "4h": 300}       # Claude가 정함 — 15분 500봉(≈5일) · 1H 500봉(≈21일) · 4H 300봉(50일)
MIN_KEEP = {"15m": 300, "1h": 300, "4h": 200}  # Claude가 정함 — 이보다 짧으면 REST 로 처음부터 받는다
STREAM_IVS = ("15m", "1h")                     # 웹소켓으로 받는 간격 (4H 는 1H 묶음) — 15분봉 = 사장님 12/16 「15분봉은 추가해줘」
MAX_STREAMS_PER_CONN = 400              # Claude가 정함 — 바이낸스 한도 1,024 의 40% (518 종목 → 연결 2개)
SUB_CHUNK = 100                         # Claude가 정함 — SUBSCRIBE 한 메시지의 스트림 수
FIELDS = ("t", "o", "h", "l", "c", "v")


def valid_bar(b: dict) -> bool:
    try:
        t = int(b["t"])
        o, h, l, c, v = (float(b[k]) for k in "ohlcv")
    except (KeyError, TypeError, ValueError):
        return False
    if t < 0 or not all(math.isfinite(x) and x > 0 for x in (o, h, l, c)) or not (math.isfinite(v) and v >= 0):
        return False
    return l <= min(o, c) and h >= max(o, c)


def norm(b: dict) -> dict:
    return {"t": int(b["t"]), "o": float(b["o"]), "h": float(b["h"]), "l": float(b["l"]), "c": float(b["c"]), "v": float(b["v"])}


def merge(old: Iterable[dict], new: Iterable[dict], step: int, now_ms: int, cap: int) -> list[dict]:
    """old + new → 마감 봉만, t 오름차순, 같은 t 는 new 가 이김, 뒤에서 cap 개. 깨진 봉·step 에 안 맞는 t 는 버린다."""
    by_t: dict[int, dict] = {}
    for src in (old, new):
        for b in src or ():
            if not valid_bar(b):
                continue
            x = norm(b)
            if x["t"] % step or x["t"] + step > now_ms:
                continue
            by_t[x["t"]] = x
    out = [by_t[t] for t in sorted(by_t)]
    return out[-cap:] if cap > 0 else []


def last_closed_start(now_ms: int, step: int) -> int:
    """지금 마감된 가장 최근 봉의 시작 시각."""
    return (now_ms // step) * step - step


def missing_from(bars: list[dict], step: int, now_ms: int) -> int | None:
    """끝에서 비는 곳의 시작 시각(받아야 할 첫 봉) · 최신이면 None · 비어 있으면 -1(처음부터)."""
    if not bars:
        return -1
    want = last_closed_start(now_ms, step)
    nxt = bars[-1]["t"] + step
    return nxt if nxt <= want else None


def first_hole(bars: list[dict], step: int, skip: frozenset[int] | set[int] = frozenset()) -> int | None:
    """중간에 빠진 첫 봉의 시작 시각 · skip(거래소에도 없다고 확인된 시각)은 건너뛴다 · 없으면 None."""
    for k in range(1, len(bars)):
        t = bars[k - 1]["t"] + step
        while t < bars[k]["t"]:
            if t not in skip:
                return t
            t += step
    return None


def holes(bars: list[dict], step: int) -> int:
    """중간에 빠진 봉 수(끝 쪽 지연은 missing_from 이 본다)."""
    return sum(max(0, (bars[k]["t"] - bars[k - 1]["t"]) // step - 1) for k in range(1, len(bars)))


def four_hour(h1: list[dict], now_ms: int) -> list[dict]:
    """1시간봉 → 4시간봉. 묶음 시작(t % 4H == 0)부터 4개가 연속으로 다 있고 마감된 것만."""
    by_t = {b["t"]: b for b in h1}
    out = []
    for t0 in sorted({b["t"] - b["t"] % H4 for b in h1}):
        grp = [by_t.get(t0 + k * H1) for k in range(4)]
        if any(g is None for g in grp) or t0 + H4 > now_ms:
            continue
        out.append({"t": t0, "o": grp[0]["o"], "h": max(g["h"] for g in grp), "l": min(g["l"] for g in grp),
                    "c": grp[3]["c"], "v": sum(g["v"] for g in grp)})
    return out


def parse_event(msg: dict) -> tuple[str, str, dict] | None:
    """결합 스트림 메시지 → (종목, 간격, 마감 봉) · 마감 아님·깨짐 = None."""
    d = msg.get("data") if isinstance(msg, dict) and "data" in msg else msg
    if not isinstance(d, dict) or d.get("e") != "kline":
        return None
    k = d.get("k")
    if not isinstance(k, dict) or k.get("x") is not True:
        return None
    sym, iv = str(d.get("s") or k.get("s") or "").upper(), str(k.get("i") or "")
    if not sym or iv not in STEP:
        return None
    try:
        b = {"t": int(k["t"]), "o": float(k["o"]), "h": float(k["h"]), "l": float(k["l"]), "c": float(k["c"]), "v": float(k["v"])}
    except (KeyError, TypeError, ValueError):
        return None
    return (sym, iv, b) if valid_bar(b) else None


def rest_rows(raw) -> list[dict]:
    """REST /fapi/v1/klines 행 → 봉(마감 여부는 merge 가 거른다). 깨진 행은 건너뛴다."""
    out = []
    for x in raw or []:
        try:
            b = {"t": int(x[0]), "o": float(x[1]), "h": float(x[2]), "l": float(x[3]), "c": float(x[4]), "v": float(x[5])}
        except (TypeError, ValueError, IndexError):
            continue
        if valid_bar(b):
            out.append(b)
    return out


def shard(symbols: Iterable[str], per_conn: int = MAX_STREAMS_PER_CONN) -> list[list[str]]:
    """종목(=스트림) 목록을 연결별로 나눈다 — 정렬해서 재시작해도 같은 배치."""
    s = sorted({x.upper() for x in symbols if x})
    per = max(1, int(per_conn))
    return [s[i:i + per] for i in range(0, len(s), per)]


def sub_messages(symbols: list[str], method: str = "SUBSCRIBE", chunk: int = SUB_CHUNK, first_id: int = 1,
                 ivs: tuple[str, ...] = ("1h",)) -> list[dict]:
    params = [f"{x.lower()}@kline_{iv}" for x in symbols for iv in ivs]
    c = max(1, int(chunk))
    return [{"method": method, "params": params[i:i + c], "id": first_id + n} for n, i in enumerate(range(0, len(params), c))]


def pack(bars: list[dict]) -> dict:
    return {"bars": [[b[k] for k in FIELDS] for b in bars]}


def unpack(d: dict | None) -> list[dict]:
    if not isinstance(d, dict):
        return []
    out = []
    for row in d.get("bars") or []:
        try:
            b = dict(zip(FIELDS, row))
            if len(row) == 6 and valid_bar(b):
                out.append(norm(b))
        except TypeError:
            continue
    return out
