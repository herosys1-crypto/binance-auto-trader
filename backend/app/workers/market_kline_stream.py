"""📡 공용 봉 저장소 프로세스 — 단계 A (2026-12-16 사장님 「1단계 개발 진행해줘」 · docs/spec/SYMBOL_SCAN_COVERAGE_PLAN_2026-12-16.md).

🚫 주문·판정·키 없음. 바이낸스 공개 웹소켓으로 코인 무기한(USDT·TRADING·주식형 제외) 전 종목의 1시간봉 마감을 받아
Redis `kc:ws:1h:<종목>`(500봉) · 15분봉 `kc:ws:15m:<종목>`(500봉 · 설정 kline_stream_15m=0 이면 끔) 에 붙이고, 4시간봉은 1시간봉 4개를 묶어 `kc:ws:4h:<종목>`(300봉) 에 붙인다.
지금은 아무 워커도 이 저장소를 읽지 않는다(단계 B 에서 옮김). 상태 `wsk:last`(60초마다).

빠지는 봉이 없게:
  · 시작·재연결 뒤와 매시 마감 90초 뒤에 저장소가 뒤처진 종목만 REST 로 메운다(startTime 지정 · 최대 499봉 = 무게 2 이하 · 0.25초 간격).
  · 처음 채울 때 4시간봉 300봉은 REST 로 한 번 받는다(1시간봉 500개로는 4시간봉 125개뿐).
  · REST 는 IP 차단 중이면 나가기 전에 멈춘다 · 호출자 이름 kline_stream = 낮은 우선순위 예산(weight_priority).
바이낸스 웹소켓 규칙: 연결당 스트림 400(한도 1,024) · 구독 메시지 0.3초 간격(초당 10 한도) · 23시간마다 스스로 다시 연결(24시간 끊김 전) ·
  핑 180초 · 재연결 지수 대기(최대 60초). testnet 은 다른 주소·다른 키 접두사(wst)로 섞지 않는다.
끄기: system_settings `kline_stream_mode` = off (기본 on · 60초 안에 연결을 닫고 쉰다).
"""
from __future__ import annotations

import json
import logging
import threading
import time
from typing import Callable

from app.services import ws_klines as K

logger = logging.getLogger(__name__)

WS_BASE = {False: "wss://fstream.binance.com", True: "wss://stream.binancefuture.com"}
PREFIX = {False: "ws", True: "wst"}
TTL_S = 7 * 86_400                 # Claude가 정함 — 매시 다시 쓰이므로 며칠 멈춰도 남는다
CALLER = "kline_stream"
REST_PACE_S = 0.25                 # Claude가 정함 — 처음 채우기 ≈1,036회 ≈ 4~5분 · 분당 무게 ≈ 480
SUB_PACE_S = 0.3
RECONNECT_S = 23 * 3600
HOUR_GRACE_MS = 90_000             # 매시 마감 뒤 이만큼 기다렸다가 뒤처진 종목 메우기
UNIVERSE_REFRESH_S = 6 * 3600
HEALTH_S = 60
MODE_S = 30
LAST_KEY = "wsk:last"


def _now_ms() -> int:
    return int(time.time() * 1000)


def coin_universe(info: dict) -> list[str]:
    from app.services.prepump_long import is_coin
    return sorted(s["symbol"] for s in (info or {}).get("symbols", [])
                  if s.get("quoteAsset") == "USDT" and s.get("contractType") == "PERPETUAL"
                  and s.get("status") == "TRADING" and is_coin(s))


class BarBook:
    """저장소 읽기·쓰기 + 봉 합치기. 웹소켓 스레드와 메우기 스레드가 같이 쓰므로 한 잠금 안에서."""

    def __init__(self, store, now: Callable[[], int] = _now_ms) -> None:
        self.store = store
        self.now = now
        self.lock = threading.Lock()
        self.stat = {"ws_bars": 0, "rest_bars": 0, "h4_bars": 0, "save_fail": 0, "load_fail": 0}
        # 종목·간격별 요약 — 상태 점검이 Redis 를 매번 풀지 않게. 없으면 다음 behind 가 저장소에서 다시 읽는다.
        self.info: dict[tuple[str, str], dict] = {}
        self.young: set[tuple[str, str]] = set()      # 처음부터 받았는데도 짧음 = 새 상장 → 다시 받지 않는다
        self.accepted: dict[tuple[str, str], set[int]] = {}  # 거래소에도 없다고 확인된 봉 시각(거래 중지 등) — 다시 받지 않는다

    def _load(self, sym: str, iv: str) -> list[dict] | None:
        """읽기 실패 = None (빈 저장소 [] 와 구분 — 실패한 채 쓰면 기존 이력을 지운다)."""
        try:
            return K.unpack(self.store.load(sym, iv))
        except Exception:  # noqa: BLE001
            self.stat["load_fail"] += 1
            return None

    def _save(self, sym: str, iv: str, bars: list[dict]) -> bool:
        try:
            self.store.save(sym, iv, K.pack(bars))
            return True
        except Exception:  # noqa: BLE001
            self.stat["save_fail"] += 1
            return False

    def _note(self, sym: str, iv: str, bars: list[dict]) -> None:
        key = (sym, iv)
        self.info[key] = {"last": bars[-1]["t"] if bars else None, "n": len(bars),
                          "hole": K.first_hole(bars, K.STEP[iv], self.accepted.get(key, frozenset()))}

    def _put(self, sym: str, iv: str, old: list[dict], bars: list[dict], now: int, stored: list[dict] | None = None) -> list[dict]:
        """stored = 저장소에 실제로 있는 것(교체 때 old 와 다름) — 저장 실패면 그것을 기준으로 상태를 적는다."""
        stored = old if stored is None else stored
        merged = K.merge(old, bars, K.STEP[iv], now, K.CAP[iv])
        if merged != stored and not self._save(sym, iv, merged):
            merged = stored                                # 저장 실패 = 저장소는 옛것 그대로 → 다음 메우기가 다시 한다
        self._note(sym, iv, merged)
        return merged

    def add(self, sym: str, iv: str, bars: list[dict], src: str, replace: bool = False) -> list[dict] | None:
        """bars 를 합쳐 저장하고 합친 결과를 돌려준다(읽기 실패 = None, 아무것도 안 씀).
        1시간봉이면 저장된 1시간봉 전체에서 완결된 4시간 묶음을 다시 만들어 4시간봉에 없는(또는 OHLC 가 다른) 것만 넣는다."""
        now = self.now()
        if src == "ws" and bars:                          # 마감 이벤트는 거래소가 마감이라 했다 — 이 서버 시계가 조금 늦어도 버리지 않는다
            now = max(now, max(int(b["t"]) for b in bars) + K.STEP[iv])
        with self.lock:
            old = self._load(sym, iv)
            if old is None:
                self.info.pop((sym, iv), None)
                return None
            stored = old
            if replace:                                    # 저장 길이보다 오래 끊겼다 — 끊기기 전 봉은 버리고 새로 받은 것으로 바꾼다
                old = [b for b in old if bars and b["t"] >= min(int(x["t"]) for x in bars)]
            n0 = len(old)
            merged = self._put(sym, iv, old, bars, now, stored)
            if merged is not stored and merged != stored:
                self.stat["ws_bars" if src == "ws" else "rest_bars"] += max(1, len(merged) - n0)
            if iv == "1h" and merged:
                old4 = self._load(sym, "4h")
                if old4 is None:
                    self.info.pop((sym, "4h"), None)
                    return merged
                have = {b["t"]: b for b in old4}
                h4 = [x for x in K.four_hour(merged, now)
                      if x["t"] not in have or any(x[k] != have[x["t"]][k] for k in "ohlcv")]
                # 거래량까지 정확히 비교 — 한 번 묶음 값으로 바뀌면 같은 1시간봉에서 같은 합이 나와 다시 쓰지 않는다(반복 저장 없음)
                m4 = self._put(sym, "4h", old4, h4, now) if h4 else old4
                self.stat["h4_bars"] += len(m4) != len(old4) or m4 != old4
                if not h4:
                    self._note(sym, "4h", old4)
            return merged

    def behind(self, sym: str, iv: str) -> int | None:
        """받아야 할 첫 봉 시각: -1 = 처음부터 · None = 최신이고 구멍 없음 · 그 밖 = 가장 이른 구멍 또는 끝 지연."""
        key = (sym, iv)
        with self.lock:
            if key not in self.info:
                bars = self._load(sym, iv)
                if bars is None:
                    return None                              # 읽기 실패 — 이번엔 건너뛰고 다음 회차에
                self._note(sym, iv, bars)
            d = self.info[key]
            if d["last"] is None or (d["n"] < K.MIN_KEEP[iv] and key not in self.young):
                return -1
            tail = K.missing_from([{"t": d["last"]}], K.STEP[iv], self.now())
            gaps = [x for x in (d["hole"], tail) if x is not None]
            return min(gaps) if gaps else None


class Filler:
    """REST 메우기 — 구멍·끝 지연이 있는 종목만, 차단 중엔 나가지 않는다."""

    MAX_PAGES = 3                                          # 1H 499봉 × 3 > 저장 500봉 — 한 종목이 메우기를 오래 붙잡지 않게

    def __init__(self, book: BarBook, fetch: Callable[..., list], banned: Callable[[], bool], pace_s: float = REST_PACE_S,
                 sleep: Callable[[float], None] = time.sleep) -> None:
        self.book, self.fetch, self.banned, self.pace_s, self.sleep = book, fetch, banned, pace_s, sleep
        self.stat = {"rest_calls": 0, "rest_fail": 0, "skipped_ban": 0, "accepted_gaps": 0}
        self.ivs: tuple[str, ...] = ("1h", "4h")          # 메울 간격 — 서비스가 15분봉 켜짐에 따라 바꾼다
        self.keep_going: Callable[[], bool] = lambda: True  # 요청마다 확인 — False 면 이 종목도 바로 멈춘다(설정 off·간격 변경)

    def _get(self, sym: str, iv: str, limit: int, start: int | None) -> list[dict] | None:
        if self.banned():
            self.stat["skipped_ban"] += 1
            return None
        self.stat["rest_calls"] += 1
        try:
            rows = K.rest_rows(self.fetch(sym, iv, limit, start))
        except Exception as e:  # noqa: BLE001
            self.stat["rest_fail"] += 1
            logger.warning("[kline_stream] %s %s REST 실패: %s", sym, iv, type(e).__name__)
            rows = None
        self.sleep(self.pace_s)
        return rows

    def fill(self, sym: str) -> str:
        """이 종목의 1시간봉·4시간봉 구멍과 끝을 메운다 → "ok" · "ban"(차단 — 회차 전체를 멈춤) · "fail"(이 종목만 다음 회차에)."""
        for iv in self.ivs:
            step, cap = K.STEP[iv], K.CAP[iv]
            for _ in range(self.MAX_PAGES):
                frm = self.book.behind(sym, iv)
                if frm is None:
                    break
                if iv == "4h" and frm != -1:              # 4시간봉 빈 곳은 먼저 1시간봉에서 묶어 본다(REST 아끼기)
                    self.book.add(sym, "1h", [], "rest")
                    frm = self.book.behind(sym, iv)
                    if frm is None:
                        break
                last = K.last_closed_start(self.book.now(), step)
                replace = False
                if frm == -1:
                    start, limit = None, min(cap, 499)
                elif (last - frm) // step + 2 > 499:      # 499봉보다 오래 비었으면 끝 499봉으로 통째로 바꾼다(끊기기 전 봉은 버림)
                    start, limit, replace = None, 499, True
                else:
                    start, limit = frm, max(2, (last - frm) // step + 2)
                if self.banned():
                    self.stat["skipped_ban"] += 1
                    return "ban"
                if not self.keep_going():
                    return "stop"
                rows = self._get(sym, iv, limit, start)
                if rows is None:
                    return "fail"
                got = self.book.add(sym, iv, rows, "rest", replace=replace)
                if got is None:
                    return "fail"
                key = (sym, iv)
                if start is None and 0 < len(got) < K.MIN_KEEP[iv] and len(rows) < limit:
                    self.book.young.add(key)
                after = self.book.behind(sym, iv)
                if after is not None and after == frm and after != -1:
                    got_t = {r["t"] for r in rows}
                    if start == frm and frm not in got_t and (not rows or min(got_t) > frm):
                        # frm 부터 달라고 했는데 거래소가 그 뒤부터 줬거나 아무것도 안 줬다 = 거래소에도 그 봉이 없다(거래 중지 등)
                        # → 그 시각만 받아들인다(같은 자리를 매번 다시 받지 않게)
                        self.book.accepted.setdefault(key, set()).add(frm)
                        self.book.add(sym, iv, [], "rest")
                        self.stat["accepted_gaps"] += 1
                        logger.info("[kline_stream] %s %s 거래소에도 없는 봉 %s — 받아들임", sym, iv, frm)
                    else:
                        return "fail"                     # 받았는데 저장이 안 됨(저장 실패 등) — 이 종목만 다음 회차에
        return "ok"


class StreamConn:
    """연결 하나 = 종목 묶음 하나의 kline_1h 스트림."""

    def __init__(self, name: str, url: str, symbols: list[str], on_bar: Callable[[str, str, dict], None],
                 on_connect: Callable[[], None], ivs: tuple[str, ...] = ("1h",)) -> None:
        self.name, self.url, self.symbols, self.ivs = name, url, symbols, ivs
        self.on_bar, self.on_connect = on_bar, on_connect
        self.ws = None
        self.stop = threading.Event()
        self.stat = {"connects": 0, "msgs": 0, "closed_bars": 0, "last_msg_ms": 0, "connected": False}

    def run(self) -> None:
        import websocket
        from app.utils.backoff import exponential_backoff
        attempt = 0
        while not self.stop.is_set():
            self.ws = websocket.WebSocketApp(self.url, on_open=self._open, on_message=self._msg,
                                             on_error=lambda ws, e: logger.warning("[kline_stream] %s 오류: %s", self.name, e),
                                             on_close=self._close)
            timer = threading.Timer(RECONNECT_S, self._recycle)
            timer.daemon = True
            timer.start()
            t0 = time.time()
            try:
                self.ws.run_forever(ping_interval=180, ping_timeout=10)
            except Exception as e:  # noqa: BLE001
                logger.warning("[kline_stream] %s 연결 예외: %s", self.name, e)
            finally:
                timer.cancel()
                self.stat["connected"] = False
            if self.stop.is_set():
                return
            attempt = 0 if time.time() - t0 > 300 else attempt + 1
            time.sleep(exponential_backoff(attempt, base=1.0, cap=60.0, jitter=True) if attempt else 1.0)

    def _recycle(self) -> None:
        logger.info("[kline_stream] %s 23시간 — 다시 연결", self.name)
        self.close()

    def close(self) -> None:
        try:
            if self.ws:
                self.ws.close()
        except Exception:  # noqa: BLE001
            pass

    def _open(self, ws) -> None:
        self.stat["connects"] += 1
        self.stat["connected"] = True
        for m in K.sub_messages(self.symbols, ivs=self.ivs):
            if self.stop.is_set():
                return
            try:
                ws.send(json.dumps(m))
            except Exception as e:  # noqa: BLE001
                logger.warning("[kline_stream] %s 구독 실패: %s", self.name, e)
                return
            time.sleep(SUB_PACE_S)
        logger.info("[kline_stream] %s 연결·구독 %d 종목 × %s", self.name, len(self.symbols), "·".join(self.ivs))
        try:
            self.on_connect()
        except Exception:  # noqa: BLE001
            logger.warning("[kline_stream] 재연결 메우기 예약 실패", exc_info=True)

    def _msg(self, ws, message: str) -> None:
        self.stat["msgs"] += 1
        self.stat["last_msg_ms"] = _now_ms()
        if '"x":true' not in message and '"x": true' not in message:    # 진행 중 봉 갱신(종목당 초당 ≈3개)은 풀지 않는다
            return
        try:
            ev = K.parse_event(json.loads(message))
        except (ValueError, TypeError):
            return
        if ev:
            self.stat["closed_bars"] += 1
            try:
                self.on_bar(*ev)
            except Exception:  # noqa: BLE001 — 저장 실패는 매시 메우기가 고친다
                logger.warning("[kline_stream] %s 봉 저장 실패", ev[0], exc_info=True)

    def _close(self, ws, code, msg) -> None:
        self.stat["connected"] = False
        if not self.stop.is_set():
            logger.warning("[kline_stream] %s 끊김 code=%s", self.name, code)


class Service:
    def __init__(self, *, is_testnet: bool) -> None:
        from app.integrations.binance.client import BinanceClient, get_ip_ban_remaining_sec, set_caller
        from app.services.kline_store import RedisKlineStore
        set_caller(CALLER)
        self.is_testnet = is_testnet
        self.bc = BinanceClient(api_key="", api_secret="", is_testnet=is_testnet)     # 공개 시세만 — 키 없음
        self.book = BarBook(RedisKlineStore(PREFIX[is_testnet], frozenset({"15m", "1h", "4h"}), ttl_s=TTL_S))
        self.stream_ivs: tuple[str, ...] = K.STREAM_IVS
        self.filler = Filler(self.book, self._fetch, lambda: get_ip_ban_remaining_sec() > 0)
        self.filler.keep_going = lambda: self._tick()
        self.conns: list[StreamConn] = []
        self.universe: list[str] = []
        self.universe_at = 0.0
        self.fill_wanted = threading.Event()
        self.last_fill_hour = 0
        self.fill_stat: dict = {}
        self._mode_at = self._health_at = self._ivs_at = 0.0
        self._off = False

    def _fetch(self, sym: str, iv: str, limit: int, start: int | None) -> list:
        return self.bc.get_klines(symbol=sym, interval=iv, limit=limit, start_time=start)

    def _refresh_ivs(self) -> bool:
        """설정 kline_stream_15m (기본 1 · 0 = 15분봉 끔). 바뀌면 연결을 다시 만들고 True."""
        want = K.STREAM_IVS if self._setting("kline_stream_15m", "1") not in ("0", "off", "false") else ("1h",)
        if want == self.stream_ivs:
            return False
        logger.info("[kline_stream] 간격 %s → %s", self.stream_ivs, want)
        self.stream_ivs = want
        self.filler.ivs = tuple(iv for iv in ("15m", "1h", "4h") if iv == "4h" or iv in want)
        if self.universe:
            self._restart_conns()
        self.fill_wanted.set()
        return True

    @staticmethod
    def _setting(key: str, default: str) -> str:
        from app.core.database import SessionLocal
        from app.models.system_setting import SystemSetting
        try:
            with SessionLocal() as db:
                row = db.get(SystemSetting, key)
                return (str(row.value).strip().lower() if row and row.value is not None else default) or default
        except Exception:  # noqa: BLE001
            return default

    @staticmethod
    def _mode() -> str:
        from app.core.database import SessionLocal
        from app.models.system_setting import SystemSetting
        try:
            with SessionLocal() as db:
                row = db.get(SystemSetting, "kline_stream_mode")
                return (str(row.value).strip().lower() if row and row.value is not None else "on") or "on"
        except Exception:  # noqa: BLE001 — 설정을 못 읽으면 하던 대로
            return "keep"

    def _refresh_universe(self) -> None:
        from app.integrations.binance.client import get_ip_ban_remaining_sec
        if self.universe and time.time() - self.universe_at < UNIVERSE_REFRESH_S:
            return
        if get_ip_ban_remaining_sec() > 0:
            return
        try:
            syms = coin_universe(self.bc.get_exchange_info())
        except Exception as e:  # noqa: BLE001
            logger.warning("[kline_stream] 종목 목록 실패: %s", type(e).__name__)
            return
        if syms and syms != self.universe:
            logger.info("[kline_stream] 종목 %d → %d", len(self.universe), len(syms))
            self.universe = syms
            self._restart_conns()
        self.universe_at = time.time()

    def _restart_conns(self) -> None:
        self._stop_conns()
        url = f"{WS_BASE[self.is_testnet]}/market/stream"
        self.filler.ivs = tuple(iv for iv in ("15m", "1h", "4h") if iv == "4h" or iv in self.stream_ivs)
        per = max(1, K.MAX_STREAMS_PER_CONN // len(self.stream_ivs))     # 연결당 스트림 400 = 종목 수 × 간격 수
        for n, grp in enumerate(K.shard(self.universe, per)):
            c = StreamConn(f"conn{n}", url, grp, self.book.add_ws, self.fill_wanted.set, self.stream_ivs)
            threading.Thread(target=c.run, daemon=True, name=f"kline-{n}").start()
            self.conns.append(c)

    def _stop_conns(self) -> None:
        for c in self.conns:
            c.stop.set()
            c.close()
        self.conns = []

    def fill_all(self) -> dict:
        """뒤처진 종목 메우기. 처음 채우기는 수 분 걸리므로 중간중간 설정·상태를 본다 — off 면 바로 멈춘다."""
        t0, done, behind, failed, stopped = time.time(), 0, 0, 0, None
        for sym in list(self.universe):
            if not self._tick():
                stopped = "off" if self._off else "ivs_changed"
                break
            if any(self.book.behind(sym, iv) is not None for iv in self.filler.ivs):
                behind += 1
                r = self.filler.fill(sym)
                if r == "stop":
                    stopped = "off" if self._off else "ivs_changed"
                    break
                if r == "ban":
                    stopped = "ban"                           # IP 차단 — 회차 전체를 멈춘다(다음 회차에)
                    break
                if r == "fail":
                    failed += 1                               # 이 종목만 다음 회차에 — 다른 종목은 계속
                    continue
                done += 1
        self.fill_stat = {"behind": behind, "filled": done, "failed": failed, "stopped": stopped,
                          "secs": round(time.time() - t0, 1), "at": _now_ms()}
        if behind or stopped:
            logger.info("[kline_stream] 메우기 %s", self.fill_stat)
        return self.fill_stat

    def _tick(self) -> bool:
        """30초마다 설정, 60초마다 상태. off 면 연결을 닫고 False."""
        t = time.time()
        if t - self._mode_at >= MODE_S:
            self._mode_at = t
            if self._mode() == "off":
                if self.conns:
                    logger.info("[kline_stream] kline_stream_mode=off — 연결 닫음")
                    self._stop_conns()
                self.universe, self.universe_at = [], 0.0
                self._off = True                          # on 을 다시 확인할 때까지 연결·종목 갱신 안 함
                return False
        if t - self._ivs_at >= MODE_S:
            self._ivs_at = t
            if self._refresh_ivs():
                return False                              # 간격이 바뀜 — 하던 메우기를 멈추고 새 간격으로
        if t - self._health_at >= HEALTH_S:
            self._health_at = t
            self.health()
        return True

    def health(self) -> dict:
        now = _now_ms()
        lag = {iv: sum(self.book.behind(sym, iv) is not None for sym in self.universe) for iv in self.filler.ivs}
        d = {"at": now, "testnet": self.is_testnet, "universe": len(self.universe), "conns": len(self.conns),
             "connected": sum(c.stat["connected"] for c in self.conns),
             "msgs": sum(c.stat["msgs"] for c in self.conns), "closed_bars": sum(c.stat["closed_bars"] for c in self.conns),
             "last_msg_age_s": round((now - max([c.stat["last_msg_ms"] for c in self.conns] or [0])) / 1000) if self.conns else None,
             "ivs": list(self.stream_ivs), **{f"behind_{iv}": n for iv, n in lag.items()}, **self.book.stat, **self.filler.stat, "fill": self.fill_stat}
        try:
            from app.core.redis_client import get_redis_client
            get_redis_client().setex(LAST_KEY, 3600, json.dumps(d))
        except Exception:  # noqa: BLE001
            pass
        return d

    def loop(self) -> None:
        while True:
            if self._off:
                time.sleep(MODE_S)
                self._mode_at = time.time()
                m = self._mode()
                if m != "keep":                           # 설정을 못 읽으면 하던 대로(꺼진 채) — 장애로 저절로 켜지지 않게
                    self._off = m == "off"
                if self._off:
                    self.health()
                continue
            if not self._tick():
                continue
            self._refresh_universe()
            hour = (_now_ms() - HOUR_GRACE_MS) // min(K.STEP[iv] for iv in self.stream_ivs)   # 15분봉이면 15분마다
            if self.universe and (self.fill_wanted.is_set() or hour != self.last_fill_hour):
                self.fill_wanted.clear()
                self.last_fill_hour = hour
                self.fill_all()
            time.sleep(5)


def _add_ws(self: BarBook, sym: str, iv: str, bar: dict) -> None:
    self.add(sym, iv, [bar], "ws")


BarBook.add_ws = _add_ws


def main() -> None:
    import app.core.logging  # noqa: F401
    from app.core.database import SessionLocal
    from app.services.primary_account import primary_account
    with SessionLocal() as db:
        acc = primary_account(db)
        is_testnet = bool(acc.is_testnet) if acc else False
    logger.info("[kline_stream] 시작 (testnet=%s)", is_testnet)
    Service(is_testnet=is_testnet).loop()


if __name__ == "__main__":
    main()
