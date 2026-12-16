"""🧭 Fix 563 그림자 워커 봉 출처 — 공용 봉 저장소(Fix 562 kline-stream) 먼저, 모자라면 REST.

종목 감시 누락 0 기획 2단계(docs/spec/SYMBOL_SCAN_COVERAGE_PLAN_2026-12-16.md 5절 B).
워커는 지금까지 종목마다 REST 로 봉 L 개(마감 L−1 + 진행 중 1)를 받아 판정했다. 바뀐 뒤:
  ① 저장소에서 마감 봉 L−1 개를 읽는다(최신 마감 봉까지 있고 끊김 없을 때만 — 아니면 그 종목은 REST, 지금 방식).
  ② 그 봉으로 신호를 미리 본다(fires). 신호가 없으면 REST 를 부르지 않는다.
  ③ 신호가 있으면 REST 로 다시 받아 **REST 봉으로** 판정·진입가(진행 중 봉 시가)를 정한다 = 기록은 지금과 똑같은 입력.
  ④ 매 회차 무작위 N 종목(기본 20)은 신호와 상관없이 REST 도 받아 봉·신호가 같은지 센다(나란히 비교 → `scan:cmp:<워커>:<날짜>`).
설정: scan_source = ws(기본) | rest(지금 방식 그대로) · scan_compare_n = 20 (Claude가 정함, 0~200)
🚫 주문·계정과 무관. 공개 시세만.
"""
from __future__ import annotations

import logging
import random
from datetime import datetime, timezone
from typing import Callable

from app.services import ws_klines as K

logger = logging.getLogger(__name__)
STORE_PREFIX = "ws"            # 메인넷 저장소 접두사 (= market_kline_stream.PREFIX[False]) — 그림자 워커는 메인넷 시세만 본다
CMP_TTL_S = 14 * 86_400        # 나란히 비교 기록 보관 (Claude가 정함)
DEFAULT_COMPARE_N = 20         # 회차마다 REST 와 나란히 볼 종목 수 (Claude가 정함)


def rest_bars(raw, step: int, now: int) -> tuple[list[dict], dict | None]:
    """거래소 행 → (마감 봉 오름차순, 진행 중 봉 또는 None). btc_weak_short_worker._bars 와 같은 규칙."""
    done, live = [], None
    for x in raw or []:
        try:
            b = {"t": int(x[0]), "o": float(x[1]), "h": float(x[2]), "l": float(x[3]), "c": float(x[4]), "v": float(x[5])}
        except (TypeError, ValueError, IndexError):
            break
        if not all(0 < b[k] < float("inf") for k in "ohlc") or not 0 <= b["v"] < float("inf"):
            break
        if b["t"] + step <= now:
            done.append(b)
        elif b["t"] <= now:
            live = b
    return done, live


def fresh_closed(bars: list[dict] | None, step: int, now: int, need: int) -> list[dict] | None:
    """저장소 봉에서 마감 봉 끝 need 개 — 최신 마감 봉까지 있고 끊김이 없을 때만, 아니면 None(= REST 로)."""
    if not bars or need <= 0:
        return None
    closed = [b for b in bars if b["t"] + step <= now]
    if len(closed) < need or closed[-1]["t"] != K.last_closed_start(now, step):
        return None
    out = closed[-need:]
    if any(out[k]["t"] - out[k - 1]["t"] != step for k in range(1, len(out))):
        return None
    return out


def same_bars(a: list[dict], b: list[dict]) -> bool:
    """시각·OHLC 같고 거래량은 상대 1e-6 안(4시간봉 거래량은 1시간봉 합이라 소수 끝자리만 다를 수 있다)."""
    if len(a) != len(b):
        return False
    for x, y in zip(a, b):
        if x["t"] != y["t"] or any(float(x[k]) != float(y[k]) for k in "ohlc"):
            return False
        if abs(float(x["v"]) - float(y["v"])) > 1e-6 * max(1.0, abs(float(y["v"]))):
            return False
    return True


class Source:
    """한 회차의 봉 출처. window() 가 (마감 봉, 진행 중 봉 또는 None, REST 를 불렀나) 를 돌려준다."""

    def __init__(self, mode: str, fetch: Callable, now: int, worker: str, store=None, compare_n: int = DEFAULT_COMPARE_N,
                 rng: random.Random | None = None) -> None:
        self.mode = "ws" if mode == "ws" and store is not None else "rest"
        self.fetch, self.now, self.worker, self.store = fetch, now, worker, store
        self.compare_n = max(0, min(200, int(compare_n)))
        self.rng = rng or random.Random(now)
        self.sample: set[str] = set()
        self.stat = {"src": self.mode, "store": 0, "fallback": 0, "rest": 0, "sampled": 0, "bar_diff": 0, "sig_diff": 0, "diff_syms": []}

    @classmethod
    def from_db(cls, db, fetch: Callable, now: int, worker: str) -> "Source":
        from app.workers import pump_flip_worker as W
        mode = W._setting(db, "scan_source", "ws").strip().lower()
        try:
            n = int(float(W._setting(db, "scan_compare_n", str(DEFAULT_COMPARE_N))))
        except (TypeError, ValueError):
            n = DEFAULT_COMPARE_N
        store = None
        if mode == "ws":
            try:
                from app.services.kline_store import RedisKlineStore
                store = RedisKlineStore(STORE_PREFIX, frozenset({"15m", "1h", "4h"}))
            except Exception as e:                                           # noqa: BLE001 — 저장소 없으면 지금 방식
                logger.warning("[Fix563] 저장소 열기 실패 → REST: %s", type(e).__name__)
        return cls(mode, fetch, now, worker, store, n)

    def pick(self, syms: list[str]) -> None:
        """이번 회차 나란히 비교할 종목(ws 일 때만)."""
        if self.mode == "ws" and self.compare_n and syms:
            self.sample = set(self.rng.sample(sorted(syms), min(self.compare_n, len(syms))))

    def _rest(self, sym: str, iv: str, limit: int) -> tuple[list[dict], dict | None]:
        self.stat["rest"] += 1
        return rest_bars(self.fetch(sym, iv, limit, None), K.STEP[iv], self.now)

    def _stored(self, sym: str, iv: str, need: int) -> list[dict] | None:
        try:
            raw = self.store.load(sym, iv)
        except Exception:                                                    # noqa: BLE001 — 읽기 실패 = 그 종목만 REST
            return None
        return fresh_closed(K.unpack(raw), K.STEP[iv], self.now, need) if raw else None

    def window(self, sym: str, iv: str, limit: int, fires: Callable[[list[dict]], bool] | None = None
               ) -> tuple[list[dict], dict | None, bool]:
        """REST limit 개와 같은 창. ws 이고 저장소가 최신이며 신호가 없으면 (저장소 봉, None, False) — 진행 중 봉 없음 = 진입 안 함.
        신호가 있거나 비교 종목이면 REST 봉을 돌려준다(기록 입력은 지금과 같다). fires=None 이면 마감 봉만 필요한 경우(예: BTC 기준선)."""
        if self.mode != "ws":
            return (*self._rest(sym, iv, limit), True)
        mine = self._stored(sym, iv, limit - 1)
        if mine is None:
            self.stat["fallback"] += 1
            return (*self._rest(sym, iv, limit), True)
        self.stat["store"] += 1
        hit = bool(fires(mine)) if fires is not None else False
        sampled = sym in self.sample
        if not hit and not sampled:
            return mine, None, False
        done, live = self._rest(sym, iv, limit)
        if sampled:
            self.stat["sampled"] += 1
            tail = done[-len(mine):]
            if not same_bars(mine, tail):
                self.stat["bar_diff"] += 1
                self._diff(sym, iv, "bar")
            if fires is not None and len(done) >= len(mine) and hit != bool(fires(tail)):
                self.stat["sig_diff"] += 1
                self._diff(sym, iv, "sig")
        elif fires is not None and len(done) >= len(mine) and not bool(fires(done[-len(mine):])):
            self.stat["sig_diff"] += 1                                     # 저장소는 신호, REST 는 아님 → REST 를 따른다
            self._diff(sym, iv, "sig")
        return done, live, True

    def _diff(self, sym: str, iv: str, kind: str) -> None:
        if len(self.stat["diff_syms"]) < 10:
            self.stat["diff_syms"].append(f"{sym}:{iv}:{kind}")
        logger.warning("[Fix563] %s %s %s 저장소≠REST (%s)", self.worker, sym, iv, kind)

    def flush(self) -> dict:
        """회차 합계를 날짜별 비교 기록에 더하고 stat 을 돌려준다."""
        if self.mode == "ws":
            try:
                from app.core.redis_client import get_redis_client
                r = get_redis_client()
                day = datetime.fromtimestamp(self.now / 1000, tz=timezone.utc).strftime("%Y-%m-%d")
                key = f"scan:cmp:{self.worker}:{day}"
                p = r.pipeline()
                p.hincrby(key, "runs", 1)
                for k in ("store", "fallback", "rest", "sampled", "bar_diff", "sig_diff"):
                    p.hincrby(key, k, int(self.stat[k]))
                p.expire(key, CMP_TTL_S)
                p.execute()
            except Exception:                                                # noqa: BLE001
                pass
        return dict(self.stat)
