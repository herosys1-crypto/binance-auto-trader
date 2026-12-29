"""🧺 Fix 603 분산 묶음 — 일봉·펀딩비 받기 (공개 조회만 · 주문 없음).

일봉: 종목마다 최근 499일(무게 2)을 하루 한 번 통째로 다시 받는다 — 저장하지 않으니 어긋날 것이 없다. 받다 끊기면 받은 데서 이어 간다.
펀딩비: 처음 한 번만 종목별로 499일치, 그 뒤는 전 종목 한꺼번에 새로 생긴 것만. backend/var/bundle_funding.npz 에 둔다(없어지면 다시 받는다).
"""
from __future__ import annotations

import logging
import os
import time

import numpy as np

from app.services.bundle_logics import DAY, WINDOW

logger = logging.getLogger(__name__)
PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "var", "bundle_funding.npz")
H = 3_600_000
_BARS: dict = {"day": None, "bars": {}}


class NotReady(Exception):
    """아직 다 못 받음 — 다음 차례에 이어서."""


def fetch_bars(client, syms: list[str], today: int, deadline: float, *, sleep=time.sleep, clock=time.time) -> dict[str, list]:
    """{종목: [[시각, 시, 고, 저, 종, 거래대금], …]}. 오늘 봉이 없는 종목(거래 정지)은 뺀다."""
    if _BARS["day"] != today:
        _BARS.update(day=today, bars={})
    got = _BARS["bars"]
    miss = 0
    for s in syms:
        if s in got:
            continue
        if clock() > deadline:
            raise NotReady(f"일봉 {len(got)}/{len(syms)}")
        try:
            raw = client.get_klines(symbol=s, interval="1d", limit=WINDOW, start_time=today - (WINDOW - 1) * DAY)
        except Exception as e:  # noqa: BLE001
            miss += 1
            if miss >= 5:
                raise NotReady(f"일봉 {len(got)}/{len(syms)} — {type(e).__name__}") from e
            sleep(15)
            continue
        got[s] = [[int(b[0]), float(b[1]), float(b[2]), float(b[3]), float(b[4]), float(b[7])] for b in raw]
        sleep(0.35)
    if any(s not in got for s in syms):
        raise NotReady(f"일봉 {len(got)}/{len(syms)}")
    out = {s: got[s] for s in syms if got[s] and got[s][-1][0] == today}
    if len(out) < 0.97 * len([s for s in syms if got[s]]):            # 새 봉이 아직 안 만들어졌다
        _BARS.update(day=None, bars={})
        raise NotReady("오늘 일봉이 아직 없음")
    for s in [s for s in syms if s not in out]:                        # 늦게 나오는 종목은 다시 부르면 다시 받는다
        del got[s]
    return out


def _load() -> tuple[dict, dict]:
    try:
        with np.load(PATH, allow_pickle=False) as z:
            syms, upto, cut, h, r = (z[k] for k in ("syms", "upto", "cut", "h", "r"))
        return {str(s): (h[cut[i]:cut[i + 1]], r[cut[i]:cut[i + 1]]) for i, s in enumerate(syms)}, {str(s): int(upto[i]) for i, s in enumerate(syms)}
    except FileNotFoundError:
        return {}, {}
    except Exception as e:  # noqa: BLE001 — 깨진 파일은 다시 받는다
        logger.warning("[Fix603] 펀딩비 파일을 못 읽어 다시 받습니다: %s", e)
        return {}, {}


def _save(data: dict, upto: dict) -> None:
    os.makedirs(os.path.dirname(PATH), exist_ok=True)
    syms = sorted(data)
    tmp = PATH + ".tmp.npz"
    np.savez_compressed(tmp, syms=np.array(syms, dtype="U40"), upto=np.array([upto[s] for s in syms], dtype=np.int64), cut=np.cumsum([0] + [len(data[s][0]) for s in syms]),
                        h=np.concatenate([data[s][0] for s in syms] or [np.zeros(0)]).astype(np.int64), r=np.concatenate([data[s][1] for s in syms] or [np.zeros(0)]).astype(float))
    os.replace(tmp, PATH)


def _merge(old, rows: list[tuple[int, float]], first_h: int):
    d = dict(zip(old[0].tolist(), old[1].tolist())) if old is not None else {}
    d.update(rows)
    h = np.array(sorted(k for k in d if k >= first_h), dtype=np.int64)
    return h, np.array([d[k] for k in h.tolist()], dtype=float)


def _pages(client, start: int, end: int, symbol, deadline, sleep, clock) -> list[dict]:
    out, t = [], start
    while t < end:
        if clock() > deadline:
            raise NotReady("펀딩비 받는 중")
        page = client.get_funding_rates(symbol=symbol, start_time=t, end_time=end - 1, limit=1000)
        sleep(0.8)                                                    # 거래소 한도 5분 500회
        out += page
        if len(page) < 1000:
            break
        last = int(page[-1]["fundingTime"])
        t = last if last > t else t + 1                               # 같은 시각이 쪽에 걸치면 겹쳐 받는다(중복은 아래서 합쳐진다)
    return out


def update_funding(client, syms: list[str], today: int, deadline: float, *, sleep=time.sleep, clock=time.time) -> dict[str, tuple]:
    """오늘 0시까지의 펀딩비 {종목: (시각 h, 비율)}."""
    data, upto = _load()
    end, first = today + 10 * 60_000, today - (WINDOW - 1) * DAY       # 0시 펀딩은 몇 초 늦게 찍힌다
    first_h = first // H
    fresh = [s for s in syms if today - 5 * DAY <= upto.get(s, 0) < end]
    dirty = False
    try:
        if fresh:
            t = min(upto[s] for s in fresh)
            rows: dict[str, list] = {}
            for x in _pages(client, t - H, end, None, deadline, sleep, clock):
                rows.setdefault(x["symbol"], []).append((round(int(x["fundingTime"]) / H), float(x["fundingRate"])))
            for s in fresh:
                data[s], upto[s] = _merge(data[s], rows.get(s, []), first_h), end
            dirty = True
        for s in syms:
            if upto.get(s, 0) >= end:
                continue
            rows_ = [(round(int(x["fundingTime"]) / H), float(x["fundingRate"])) for x in _pages(client, first, end, s, deadline, sleep, clock)]
            data[s], upto[s] = _merge(None, rows_, first_h), end
            dirty = True
    except NotReady:
        raise NotReady(f"펀딩비 {sum(upto.get(s, 0) >= end for s in syms)}/{len(syms)}") from None
    finally:
        if dirty:
            _save(data, upto)
    return {s: data[s] for s in syms}
