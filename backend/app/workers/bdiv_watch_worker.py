"""🔻 Fix 586 4시간봉 약세 다이버전스 감시 목록 워커 — 표시만 · 주문 없음 (판정 = app/services/bdiv.py).

  scan  (4시간봉 마감 뒤 :14 UTC — 0·4·8·12·16·20시): 코인마다 마감 4시간봉 → 막 마감한 봉이 신호면 `bdiv:sig:<종목>` 에 적는다
        (유효 시간 bdiv_valid_hours 동안 · 같은 종목에 새 신호가 나면 새 값으로 덮는다).
  board (15분마다 :10·:25·:40·:55 UTC + scan 직후): 유효한 신호 종목마다 15분봉 21개 → 볼린저 상단·진입 자리(상단 × 1.15)·현재가·남은 거리
        → `bdiv:board`(화면 카드가 읽는다).
설정: bdiv_mode (기본 on = 감시만 · off = 끔) · bdiv_valid_hours 24 · bdiv_lookback 20 · bdiv_pullback_pct 3 (모두 Claude가 정함)
🚫 실주문·인스턴스·계정 코드를 import 하지 않는다. 공개 시세만(키 없음).
"""
from __future__ import annotations

import json
import math
import logging
import time

from app.core.database import SessionLocal
from app.services import bdiv as D
from app.services import scan_bars as SB
from app.workers import btc_weak_short_worker as BW
from app.workers import pump_flip_worker as W

logger = logging.getLogger(__name__)
PACE_S = 0.2                    # REST 를 부른 종목 사이 쉼(초) — Claude가 정함
SIG_KEY, BOARD_KEY, LAST_KEY = "bdiv:sig:", "bdiv:board", "bdiv:last"
DEFAULT_VALID_H = 24            # 신호 뒤 15분 진입 자리를 기다리는 시간 — Claude가 정함(측정 뒤 다시 정한다)


def _num(db, key: str, default: float, lo: float, hi: float) -> float:
    try:
        v = float(W._setting(db, key, str(default)))
    except (TypeError, ValueError):
        return default
    return v if lo <= v <= hi else default


def params(db) -> tuple[D.Params, int]:
    p = D.Params(lookback=int(_num(db, "bdiv_lookback", 20, 3, 60)), pullback=_num(db, "bdiv_pullback_pct", 3, 0, 50) / 100)
    return p, int(_num(db, "bdiv_valid_hours", DEFAULT_VALID_H, 1, 240))


def _off(db) -> bool:
    return W._setting(db, "bdiv_mode", "on").strip().lower() in ("off", "0", "false", "no")


def _redis():
    from app.core.redis_client import get_redis_client
    return get_redis_client()


def _fetcher():
    from app.integrations.binance.client import BinanceClient, get_ip_ban_remaining_sec
    bc = BinanceClient(api_key="", api_secret="", is_testnet=False)        # 공개 시세만 — 키 없음

    def fetch(sym, interval, limit, start_ms):
        if get_ip_ban_remaining_sec() > 0:
            raise W.Banned()
        kw = {"start_time": start_ms} if start_ms is not None else {}
        return bc.get_klines(symbol=sym, interval=interval, limit=limit, **kw) or []
    return bc, fetch, get_ip_ban_remaining_sec


def scan(db, bc, fetch, now: int, r, p: D.Params, valid_h: int, stat: dict, ban_left=lambda: 0) -> None:
    from app.services.pump_flip_live import non_coin_symbols
    tickers = bc.get_24hr_ticker()
    syms = sorted({str(t.get("symbol", "")) for t in (tickers if isinstance(tickers, list) else []) if str(t.get("symbol", "")).endswith("USDT")})
    drop = non_coin_symbols(db, syms)
    syms = [s for s in syms if s not in drop]
    stat["universe"] = len(syms)
    need = D.need_bars(p)
    src = SB.Source.from_db(db, fetch, now, "bdiv")
    src.pick(syms)
    try:
        for sym in syms:
            if ban_left() > 0:
                raise W.Banned("bdiv scan")                               # 회차 중 차단 = board 도 돌리지 않고 끝냄
            try:
                done, _live, used = src.window(sym, "4h", need + 1, fires=lambda d: D.signal(d[-need:], p) is not None)
            except W.Banned:
                raise
            except Exception as e:                                        # noqa: BLE001 — 이 종목만
                stat["failed"] += 1
                logger.debug("[Fix586] %s 4시간봉 실패: %s", sym, type(e).__name__)
                time.sleep(PACE_S)
                continue
            if used:
                time.sleep(PACE_S)
            try:
                done = done[-need:]
                if not done or not BW._contig(done, D.H4) or done[-1]["t"] + D.H4 > now or now - (done[-1]["t"] + D.H4) >= D.H4:
                    continue                                              # 막 마감한 봉이 아니면 판정하지 않는다
                s = D.signal(done, p)
                if s is None:
                    continue
                s["at"] = now
                s["until"] = done[-1]["t"] + D.H4 + valid_h * 3_600_000
                if s["until"] <= now:
                    continue                                              # 유효 시간이 이미 지난 신호는 올리지 않음
                # 보관은 유효 시간 + 1시간 — 유효 시간 끝 무렵 마감한 15분봉도 그림자(Fix 587)가 볼 수 있게(화면은 until 로 거른다)
                r.setex(SIG_KEY + sym, max(1, (s["until"] - now) // 1000 + 3600), json.dumps(s, allow_nan=False))
                stat["sig"] += 1
                stat["syms"].append(sym)
            except Exception as e:                                        # noqa: BLE001 — 이 종목만(깨진 봉·저장 실패)
                stat["failed"] += 1
                logger.debug("[Fix586] %s 판정·저장 실패: %s", sym, type(e).__name__)
    finally:
        stat["src"] = src.flush()


def _fin(x):
    return x if isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x) else None


def board(r, fetch, now: int, p: D.Params, stat: dict, clock=None) -> list[dict]:
    """clock: 지금 시각(ms)을 돌려주는 함수 — 종목마다 다시 읽어 회차가 15분 경계를 넘어도 진행 중 봉을 바르게 가른다."""
    clock = clock or (lambda: now)
    rows, seen, failed = [], set(), 0                                     # failed = 이 board 회차의 실패만(scan 실패와 섞지 않음)
    for k in r.scan_iter(SIG_KEY + "*"):
        key = k.decode() if isinstance(k, bytes) else k
        if key in seen:
            continue                                                      # SCAN 은 같은 키를 두 번 줄 수 있다
        seen.add(key)
        sym = key[len(SIG_KEY):]
        try:
            s = json.loads(r.get(key) or "null")
            until = int(s.get("until") or 0) if isinstance(s, dict) else 0
            if isinstance(s, dict):
                s["sig_t"] = int(s.get("sig_t") or 0)
        except Exception as e:                                            # noqa: BLE001 — 깨진 값·읽기 실패 = 이 종목만 건너뜀
            failed += 1
            logger.debug("[Fix586] %s 신호 읽기 실패: %s", sym, type(e).__name__)
            continue
        t_now = clock()
        if not isinstance(s, dict) or t_now >= until:
            continue
        row = {"symbol": sym, "sig_t": s["sig_t"], "until": until,
               **{x: _fin(s.get(x)) for x in ("peak", "high", "close", "rsi", "rsi_peak", "cci", "cci_peak", "vol_ratio")}}   # NaN·inf 는 빈 값
        try:
            done, live = SB.rest_bars(fetch(sym, "15m", D.BB_N + 1, None), D.M15, t_now)
        except W.Banned:
            raise
        except Exception as e:                                            # noqa: BLE001 — 이 종목만 값 없이
            failed += 1
            logger.debug("[Fix586] %s 15분봉 실패: %s", sym, type(e).__name__)
            done, live = [], None
        fresh = bool(live) and live.get("t") == t_now // D.M15 * D.M15 and bool(done) and done[-1]["t"] + D.M15 == live["t"]
        g = D.trigger15(done, p) if fresh and BW._contig(done, D.M15) else None   # 묵은 15분봉이면 진입 자리를 계산하지 않음
        px = live.get("c") if fresh else None
        px = px if isinstance(px, (int, float)) and math.isfinite(px) and px > 0 else None
        if g:
            row.update(upper=g["upper"], trigger=g["trigger"])
            hi = live.get("h")
            row["touched"] = bool(isinstance(hi, (int, float)) and math.isfinite(hi) and hi >= g["trigger"])
            if px:
                row["price"] = px
                row["gap_pct"] = _fin(round((g["trigger"] / px - 1) * 100, 2))
        rows.append(row)
        time.sleep(PACE_S)
    rows.sort(key=lambda x: (x.get("gap_pct") is None, x.get("gap_pct") if x.get("gap_pct") is not None else 0, -(x.get("sig_t") or 0)))
    stat["failed"] += failed
    if not rows and failed:
        return rows                                                       # 이 회차 읽기가 실패해 비었으면 직전 표를 남긴다(빈 표로 덮지 않음)
    r.setex(BOARD_KEY, 6 * 3600, json.dumps({"at": clock(), "rows": rows}, allow_nan=False))
    stat["board"] = len(rows)
    return rows


def run_bdiv_watch_once(kind: str = "board", now_ms: int | None = None) -> dict:
    stat: dict = {"kind": kind, "universe": 0, "sig": 0, "syms": [], "board": 0, "failed": 0, "skipped": None}
    try:
        with SessionLocal() as db:
            if _off(db):
                stat["skipped"] = "off"
                return _save(stat)
            bc, fetch, ban_left = _fetcher()
            if ban_left() > 0:
                stat["skipped"] = "ip_ban"
                return _save(stat)
            now = now_ms or W._now_ms()
            p, valid_h = params(db)
            r = _redis()
            try:
                if kind == "scan":
                    scan(db, bc, fetch, now, r, p, valid_h, stat, ban_left)
                clock = (lambda: now) if now_ms else W._now_ms
                board(r, fetch, now, p, stat, clock=clock)                # scan 이 오래 걸려도 board 는 그때 시각으로
                from app.workers import bdiv_short_shadow as SH
                mode, sp = SH.settings(db)
                if mode == "shadow":
                    SH.run(r, fetch, p, sp, stat, clock)                   # Fix 587 가상 2단계 SHORT
            except W.Banned:
                stat["skipped"] = "ip_ban_mid"
    except Exception as e:                                                # noqa: BLE001 — 잡이 죽지 않게
        logger.exception("[Fix586] 실패: %s", type(e).__name__)
        stat["skipped"] = f"error:{type(e).__name__}"
    return _save(stat)


def _save(stat: dict) -> dict:
    try:
        _redis().setex(LAST_KEY, 3 * 86_400, json.dumps({"at": W._now_ms(), **stat}, ensure_ascii=False))
    except Exception:                                                     # noqa: BLE001
        pass
    logger.info("[Fix586] 4시간봉 약세 다이버전스 감시 %s", stat)
    return stat
