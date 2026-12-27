"""🪜 Fix 601 「1번 신호 전 고점」 신호 찾기 — 공개 시세 조회와 Redis 기록만. 주문·DB 행은 newpeak_live_worker 가 맡는다.

4시간봉이 마감될 때마다 거래대금 큰 코인을 PER_RUN 개씩 나눠 「준비」인지 보고, 준비된 코인만 1시간봉 마감마다 꺾임을 본다.
Redis 가 비면 처음부터 다시 볼 뿐이다(같은 신호의 두 번 진입은 DB 의 순환 유일 키가 막는다). 못 받은 종목은 다음 회차에 다시, MAX_TRY 번까지.
"""
from __future__ import annotations

import json
import logging

from app.services import newpeak_early as E
from app.services import newpeak_ladder as L

logger = logging.getLogger(__name__)
KEY, PER_RUN, MAX_TRY = "npl:early", 40, 4       # Claude가 정함 — 한 회차 무게 약 80


def _load(r) -> dict:
    try:
        v = json.loads(r.get(KEY) or "{}")
        return v if isinstance(v, dict) else {}
    except Exception:                                                       # noqa: BLE001
        return {}


def names(cx) -> list[str]:
    from app.workers.newpeak_ladder_worker import universe
    got = universe(cx.bc.get_exchange_info() or {}, cx.bc.get_24hr_ticker() or [])
    if not got:
        raise RuntimeError("종목 목록이 비었음 — 다음 회차에 다시")
    return got


def bars(cx, sym: str, interval: str, iv: int) -> list[dict]:
    from app.workers.newpeak_ladder_worker import _bars
    return _bars(cx.bc.get_klines(symbol=sym, interval=interval, limit=200) or [], iv, cx.now)


def _try(st: dict, tag: str, fn):
    """돌려줌 (끝났나, 값). 실패는 세어 두고 MAX_TRY 번이면 버린다."""
    try:
        return True, fn()
    except Exception as e:                                                  # noqa: BLE001 — 한 종목 실패가 다른 종목을 막지 않게
        st["tries"][tag] = st["tries"].get(tag, 0) + 1
        logger.warning("[Fix601] %s 실패: %s", tag, type(e).__name__)
        return st["tries"][tag] >= MAX_TRY, None


def _last_bar(bs: list[dict], t: int) -> list[dict]:
    if not bs or bs[-1]["t"] < t:
        raise ValueError("마감된 봉이 아직 없음")
    return bs


def _armed2(bs: list[dict], bar4: int) -> tuple[bool, bool]:
    return E.armed(bs, bar4), E.armed(bs, bar4 - L.H4)


def signals(cx, since: int) -> list[tuple[str, int, float, float]]:
    """방금 마감된 1시간봉의 새 신호 [(종목, 순환 = 그 1시간봉 시작, 그때 7일 최고가, 신호가)] — 종목 이름순."""
    from app.integrations.binance.client import get_ip_ban_remaining_sec as ban
    bar4, hour = cx.now // L.H4 * L.H4 - L.H4, cx.now // L.H1 * L.H1 - L.H1
    st = _load(cx.r)
    if st.get("bar") != bar4:
        prev = st["armed"] if st.get("bar") == bar4 - L.H4 else []
        st = {"bar": bar4, "armed": [], "prev": prev, "todo": names(cx), "tries": {}, "hour": 0, "res": {}}
    for sym in list(st["todo"][:PER_RUN]):
        if ban() > 0:
            break
        end, ok = _try(st, f"{sym}:4h", lambda: _armed2(_last_bar(bars(cx, sym, "4h", L.H4), bar4), bar4))
        st["todo"].remove(sym)
        if not end:
            st["todo"].append(sym)
        elif ok:
            if ok[0]:
                st["armed"].append(sym)
            if ok[1] and sym not in st["prev"]:          # 재시작·자리 없음으로 못 봤던 앞 구간도 같은 자료로
                st["prev"].append(sym)
    if st["hour"] != hour:
        st["hour"], st["res"] = hour, {}
    need = hour // L.H4 * L.H4 - L.H4                                       # 이 1시간봉 바로 앞에 마감된 4시간봉
    for sym in st["armed"] if need == bar4 else st["prev"]:
        if sym in st["res"] or ban() > 0:
            continue
        end, sig = _try(st, f"{sym}:{hour}", lambda: E.turn(_last_bar(bars(cx, sym, "1h", L.H1), hour), hour))
        if end:
            st["res"][sym] = [sig["ref"], sig["price"]] if sig else None
    cx.stat["early"] = {"armed": len(st["armed"]), "todo": len(st["todo"])}
    try:
        cx.r.setex(KEY, 86_400, json.dumps(st))
    except Exception as e:                                                  # noqa: BLE001
        cx.stat["errors"].append(f"early:save:{type(e).__name__}")
        logger.error("[Fix601] 진행 상태 저장 실패 — 뒤쪽 종목을 못 볼 수 있음: %s", type(e).__name__)
    return [(s, hour, v[0], v[1]) for s, v in sorted(st["res"].items()) if v] if hour + L.H1 >= since else []
