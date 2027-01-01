"""⛔ Fix 612 상장폐지 예정 종목 가려내기 (2027-01-02 사장님 「상장페지는 되어 급락되는건 조회해서 사전에 막는 로직도 넣어줘」). 순수 함수.

바이낸스 exchangeInfo 는 무기한 종목의 deliveryDate 를 2100년으로 두었다가, 거래를 끝내기로 정하면 실제 날짜로 바꾼다(그동안 status 는 TRADING).
그래서 거래 종료일이 정해진 종목 = 아직 거래 중인데 deliveryDate 가 NEAR 안인 종목. 값을 못 읽으면 막지 않는다(옛 동작).
실측(끝난 135종목, 2020~26): 끝나기 7일 전에서 끝까지 가운데 −21%, 30일 전에서 −34%, 30일 동안 내린 종목 84%(같은 때 비트코인 −0.2%).
"""
from __future__ import annotations

from typing import Any

NEAR = 365 * 86_400_000                     # 이보다 먼 날짜는 「끝나는 날 없음」으로 본다 — Claude가 정함
WHY = "폐지예정"


def ending(info: Any, now: int) -> dict[str, int]:
    """{거래 중인 무기한 종목: 거래 종료 시각 ms}. 이미 지난 날짜도 담는다(곧 멈춘다)."""
    out: dict[str, int] = {}
    for s in (info or {}).get("symbols", []) if isinstance(info, dict) else []:
        t = s.get("deliveryDate")
        if s.get("contractType") == "PERPETUAL" and s.get("status") == "TRADING" and type(t) is int and 0 < t < now + NEAR:
            out[str(s.get("symbol"))] = t
    return out


def leave(held: list[dict], events: list[dict], bars: list[dict], upto: int, hour: int = 3_600_000) -> tuple[list[dict], list[dict]]:
    """거래가 끝날 종목: (이미 열려 있던 거래의 사건만 남긴 것, 방금 마감한 봉의 종가로 닫을 거래). 진입 뒤 봉이 하나라도 비었으면 그사이 손절·익절을 알 수 없어 기다린다."""
    mine = {(x["mode"], x["entry_t"]) for x in held}
    kept = [e for e in events if (e["mode"], e["entry_t"]) in mine]
    done = {(e["mode"], e["entry_t"]) for e in kept if e["kind"] == "close"}
    good = {b["t"]: b for b in bars if b["t"] <= upto and 0 < b["l"] <= min(b["o"], b["c"]) <= max(b["o"], b["c"]) <= b["h"] < 1e15}
    out = [x for x in held if (x["mode"], x["entry_t"]) not in done and x["entry_t"] <= upto and all(t in good for t in range(x["entry_t"], upto + 1, hour))]
    return kept, [{"kind": "close", "mode": x["mode"], "entry": x["entry"], "entry_t": x["entry_t"], "price": good[upto]["c"], "end": upto + hour, "why": WHY} for x in out]
