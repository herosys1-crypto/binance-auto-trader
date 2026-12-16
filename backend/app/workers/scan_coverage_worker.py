"""🔎 Fix 564 종목 감시 누락 감사 워커 (기획 3단계 C — 감사·그림자 부분). 주문 없음 · 바이낸스 요청 = 종목 목록 1번(무게 1) · 봉은 공용 봉 저장소만.

① 실시간 점검 run_scan_realtime_once — 4시간봉 마감 뒤 :35 UTC (1번 정상 회차 :01·:16 · 재시도 :04·:08 뒤).
   저장소의 전 종목(코인만) 막 마감한 4시간봉으로 1번 판정(같은 함수·설정·창)을 다시 하고 1번 기록과 대조.
   놓침(missed)이면 텔레그램 경고 + `scan:pf_all:miss`(최근 200) · 결과 `scan:pf_all:last`.
② 하루 감사 run_scan_audit_once — 매일 00:10 UTC (어제 UTC 하루 4시간봉 6개 × 전 종목 · 그림자 하루 보고 KST 09:20 = 00:20 UTC 전에).
   + 그림자 워커 4개 나란히 비교(scan:cmp:*) 합계 + 저장소 건강(wsk:last). 결과 `scan:audit:last` · `scan:audit:<날짜>`(30일).
   놓침·봉 다름·신호 다름·저장소 이상이 있을 때만 텔레그램(보고 맨 위 한 줄은 매일).
설정: scan_audit_mode = on(기본) | off · scan_audit_telegram = 1(기본) | 0
대상 = 거래소 거래 중 코인(exchangeInfo 1번 · 무게 1, 실패면 저장소 키) — 봉은 저장소만.
🚫 1번의 판정·주문 경로(pump_flip_worker · pump_flip_i4_live_worker)는 건드리지 않는다. 주문·계정 코드 import 없음.
"""
from __future__ import annotations

import json
import logging
from datetime import datetime, timezone

from app.core.database import SessionLocal
from app.services import scan_bars as SB
from app.services import scan_coverage as C
from app.services import ws_klines as K
from app.workers import pump_flip_worker as W

logger = logging.getLogger(__name__)
H4 = C.H4
DAY = 86_400_000
WORKERS = ("vsw", "vsh", "xds", "btcweak")
MISS_KEY = "scan:pf_all:miss"
PENDING_KEY = "scan:pf_all:pending"
MAX_LINES = 20           # 알림 한 통에 적는 종목 줄 수 (Claude가 정함 · 줄당 ≈60자 → 4,096자 안)
TITLE = "🔎 종목 감시 누락 감사"


def _r():
    from app.core.redis_client import get_redis_client
    return get_redis_client()


def _dec(x):
    return x.decode() if isinstance(x, bytes) else x


def _off(db) -> bool:
    return W._setting(db, "scan_audit_mode", "on").lower() in ("off", "0", "false", "no")


def _tg_on(db) -> bool:
    return W._setting(db, "scan_audit_telegram", "1").lower() not in ("0", "off", "false", "no")


def _exchange_coins() -> list[str] | None:
    """거래소 기준 거래 중 USDT 무기한 코인(공개 · 무게 1). 실패 = None → 저장소 키로 대신."""
    try:
        from app.integrations.binance.client import BinanceClient, get_ip_ban_remaining_sec
        from app.workers.market_kline_stream import coin_universe
        if get_ip_ban_remaining_sec() > 0:
            return None
        info = BinanceClient(api_key="", api_secret="", is_testnet=False).get_exchange_info()
        syms = coin_universe(info)
        return syms or None
    except Exception as e:                                                   # noqa: BLE001
        logger.warning("[Fix564] 거래소 종목 목록 실패 → 저장소 키: %s", type(e).__name__)
        return None


def _universe(db, r) -> tuple[list[str], str]:
    """감사 대상 = 거래소 거래 중 코인(Codex: 저장소 키가 빠진 종목도 「판정 못 함」으로 세려고) − 주식형(1번과 같은 기준)."""
    from app.services.pump_flip_live import non_coin_symbols
    syms, src = _exchange_coins(), "exchange"
    if syms is None:
        pre = f"kc:{SB.STORE_PREFIX}:4h:"
        syms, src = sorted({_dec(k)[len(pre):] for k in r.scan_iter(pre + "*", count=1000)}), "store"
    syms = [s for s in syms if s.endswith("USDT")]
    drop = non_coin_symbols(db, syms)
    return [s for s in syms if s not in drop], src


def _recorded(r) -> dict[str, list[int]]:
    items = []
    for raw in r.lrange("pumpflip:signals", 0, -1) or []:
        try:
            items.append(json.loads(raw))
        except (TypeError, ValueError):
            continue
    return C.recorded_from(items)


def _state(r, sym: str) -> dict | None:
    try:
        raw = r.get(W._k_state(sym))
        return json.loads(raw) if raw else None
    except (TypeError, ValueError):
        return None


def _bars(store, sym: str, now: int, need: int) -> tuple[list[dict] | None, str]:
    """(봉, 이유) — 이유 = ok · missing(저장소에 없음) · stale(늦음·끊김). 새 상장(저장소 = 상장 뒤 전부)은 짧아도 그대로(1번도 받은 만큼으로 판정)."""
    try:
        raw = store.load(sym, "4h")
    except Exception:                                                        # noqa: BLE001
        return None, "stale"
    if not raw:
        return None, "missing"
    try:
        bars = K.unpack(raw)
    except Exception:                                                        # noqa: BLE001 — 한 종목 깨짐이 감사 전체를 멈추지 않게(Gemini)
        return None, "stale"
    closed = [b for b in bars if b["t"] + H4 <= now]
    got = SB.fresh_closed(bars, H4, now, min(need, len(closed)) if 43 <= len(closed) < need else need)
    return (got, "ok") if got else (None, "stale")


def _busy(db, sym: str, t: int) -> bool | None:
    """그 시각에 1번 4시간봉 행(mode=shadow — 1번은 실주문 때도 이 행을 늘 남긴다: pump_flip_worker._record(…, "shadow"))이 열려 있었나 — 하루 감사용(지금 상태 대신 DB 기록). 조회 실패 = None(확인 못 함).
    감시(WATCH) 중은 행이 없지만 감시는 신호(pumpflip:signals)로 시작하고 watch_bars 안에 끝나므로 classify 의 span 이 덮는다."""
    try:
        from sqlalchemy import or_, select
        from app.models.pump_flip_trade import PumpFlipTrade as Row
        q = select(Row.id).where(Row.mode == "shadow", Row.symbol == sym, Row.entry_ts <= t,
                                 or_(Row.closed_at.is_(None), Row.closed_at > W._dt(t + H4)))
        return db.execute(q).first() is not None
    except Exception:                                                        # noqa: BLE001
        return None


def check(db, r, store, now: int, t_lo: int, t_hi: int, realtime: bool) -> dict:
    """[t_lo, t_hi] 시작 시각의 4시간봉마다 전 종목 1번 판정 → 분류. 네트워크 없음(저장소·Redis 만)."""
    p = W._params(db)
    rec = _recorded(r)
    syms, src = _universe(db, r)
    need = C.WINDOW + (t_hi - t_lo) // H4 + (K.last_closed_start(now, H4) - t_hi) // H4
    out = {"symbols": len(syms), "universe_src": src, "stale": 0, "missing": 0, "gap_syms": [],
           "signals": 0, "seen": 0, "cooldown": 0, "pending": 0, "missed": 0, "unknown": 0, "list": []}
    for sym in syms:
        bars, why = _bars(store, sym, now, min(need, K.CAP["4h"]))
        if bars is None:
            out[why] += 1
            if len(out["gap_syms"]) < 20:
                out["gap_syms"].append(f"{sym}:{why}")
            continue
        for t in C.pf_signal_times(bars, p, t_lo, t_hi):
            if realtime:
                st = _state(r, sym)
                watched = st is not None or bool(r.exists(W._k_arm(sym)))
                kind = C.classify(sym, t, rec, p, st, watched, True)
            else:
                b = _busy(db, sym, t)
                kind = "unknown" if b is None and C.classify(sym, t, rec, p) == "missed" else C.classify(sym, t, rec, p, busy=bool(b))
            out["signals"] += 1
            out[kind] += 1
            out["list"].append({"sym": sym, "t": t, "kind": kind})
    return out


def _store():
    from app.services.kline_store import RedisKlineStore
    return RedisKlineStore(SB.STORE_PREFIX, frozenset({"4h"}))


def _send(db, body: str) -> None:
    try:
        from app.services.notification_service import NotificationService
        NotificationService(db).send_system_alert(title=TITLE, body=body)
    except Exception as e:                                                   # noqa: BLE001
        logger.warning("[Fix564] 텔레그램 실패: %s", type(e).__name__)


def _fail_alert(what: str, e: Exception) -> None:
    """감사 자체가 실패하면 조용히 넘어가지 않고 알린다(Gemini) — 설정을 못 읽어도 보낸다."""
    try:
        with SessionLocal() as db:
            _send(db, f"감시 누락 {what} 실패({type(e).__name__}) — 이번 회차는 판정하지 못했습니다. scheduler 로그 [Fix564] 확인.")
    except Exception:                                                        # noqa: BLE001
        pass


def _kst(t: int) -> str:
    return datetime.fromtimestamp((t + 9 * 3_600_000) / 1000, tz=timezone.utc).strftime("%m/%d %H:%M")


def run_scan_realtime_once(now_ms: int | None = None) -> dict:
    stat: dict = {"skipped": None}
    try:
        now = now_ms or W._now_ms()
        r = _r()
        with SessionLocal() as db:
            if _off(db):
                stat["skipped"] = "off"
                return stat
            t = K.last_closed_start(now, H4)
            res = check(db, r, _store(), now, t, t, realtime=True)
            stat.update({k: v for k, v in res.items()})
            miss = [x for x in res["list"] if x["kind"] == "missed"]
            # Codex: 지난 실시간 점검의 「처리 대기」를 다시 본다 — 아직도 1번 기록·쉬는 중이 아니면 놓침(처리 안 됨)
            try:
                prev = json.loads(r.get(PENDING_KEY) or "[]")
            except (TypeError, ValueError):
                prev = []
            rec, p = _recorded(r), W._params(db)
            late, keep = [], []
            for x in prev:
                if not isinstance(x, dict) or "sym" not in x or "t" not in x:
                    continue
                if int(x["t"]) >= t:                                         # 같은 봉 재실행 — 아직 기한 전이라 그대로 둔다(Codex)
                    keep.append({"sym": x["sym"], "t": int(x["t"])})
                    continue
                b = _busy(db, str(x["sym"]), int(x["t"]))
                if b is None:                                               # 확인 못 함 — 다음 회차에 다시
                    keep.append({"sym": x["sym"], "t": int(x["t"])})
                elif C.classify(str(x["sym"]), int(x["t"]), rec, p, busy=b) == "missed":
                    late.append({"sym": x["sym"], "t": int(x["t"]), "kind": "missed", "late": True})
            stat["late_missed"] = len(late)
            miss += late
            now_pending = [{"sym": x["sym"], "t": x["t"]} for x in res["list"] if x["kind"] == "pending"]
            merged = {(x["sym"], x["t"]): x for x in keep + now_pending}
            r.setex(PENDING_KEY, 3 * 86_400, json.dumps(list(merged.values())))
            for x in miss:
                r.lpush(MISS_KEY, json.dumps({**x, "at": now}))
            if miss:
                r.ltrim(MISS_KEY, 0, 199)
            if miss and _tg_on(db):
                shown = [f"  {x['sym']} 4시간봉 {_kst(x['t'])} KST" + (" — 처리 대기였는데 다음 회차에도 기록 없음" if x.get("late") else " — 감시 목록 밖")
                         for x in miss[:MAX_LINES]]
                if len(miss) > MAX_LINES:
                    shown.append(f"  … 외 {len(miss) - MAX_LINES}건 (Redis {MISS_KEY})")   # 텔레그램 4,096자 안으로(Gemini)
                _send(db, "1번(급등 정점)이 판정하지 않은 신호(주문 없음, 기록만):\n" + "\n".join(shown))
    except Exception as e:                                                   # noqa: BLE001 — 잡이 죽지 않게
        logger.exception("[Fix564] 실시간 점검 실패: %s", type(e).__name__)
        stat["skipped"] = f"error:{type(e).__name__}"
        _fail_alert("실시간 점검", e)
    try:
        _r().setex("scan:pf_all:last", 3 * 86_400, json.dumps({"at": W._now_ms(), **stat}, ensure_ascii=False))
    except Exception:                                                        # noqa: BLE001
        pass
    logger.info("[Fix564] 1번 전 종목 실시간 점검 %s", {k: v for k, v in stat.items() if k != "list"})
    return stat


def run_scan_audit_once(now_ms: int | None = None) -> dict:
    a: dict = {"skipped": None}
    try:
        now = now_ms or W._now_ms()
        r = _r()
        day_start = now // DAY * DAY - DAY
        a["day"] = datetime.fromtimestamp(day_start / 1000, tz=timezone.utc).strftime("%Y-%m-%d")
        with SessionLocal() as db:
            if _off(db):
                a["skipped"] = "off"
                return a
            a["pf"] = check(db, r, _store(), now, day_start, day_start + DAY - H4, realtime=False)
            cmp = {w: {_dec(k): _dec(v) for k, v in (r.hgetall(f"scan:cmp:{w}:{a['day']}") or {}).items()} for w in WORKERS}
            a["shadow"] = C.shadow_health(cmp)
            try:
                ws = json.loads(r.get("wsk:last") or "{}")
            except (TypeError, ValueError):
                ws = {}
            fresh = isinstance(ws.get("at"), int) and now - ws["at"] < 10 * 60_000
            lag = sum(int(ws.get(f"behind_{iv}", 0) or 0) for iv in ("15m", "1h", "4h"))
            a["store"] = {"fresh": fresh, "connected": ws.get("connected"), "conns": ws.get("conns"), "behind": lag,
                          "stale_syms": a["pf"]["stale"]}
            a["store_bad"] = ((not fresh) or ws.get("connected") != ws.get("conns") or a["pf"]["stale"] + a["pf"]["missing"] > 0   # 하나라도 판정 못 하면 불완전(Codex)
                              or a["pf"]["universe_src"] != "exchange" or a["pf"]["unknown"] > 0)          # 종목 원본·과거 보유를 확인 못 함 = 불완전
            a["line"] = C.summary_line(a)
            r.setex("scan:audit:last", 3 * DAY // 1000, json.dumps(a, ensure_ascii=False))
            r.setex(f"scan:audit:{a['day']}", 30 * DAY // 1000, json.dumps(a, ensure_ascii=False))
            bad = a["pf"]["missed"] or a["shadow"]["bad"] or a["store_bad"]
            if bad and _tg_on(db):
                miss = [x for x in a["pf"]["list"] if x["kind"] == "missed"]
                body = [a["line"]] + [f"  놓침 {x['sym']} 4시간봉 {_kst(x['t'])} KST" for x in miss[:MAX_LINES]]
                if len(miss) > MAX_LINES:
                    body.append(f"  … 외 {len(miss) - MAX_LINES}건")
                for w, row in a["shadow"]["per"].items():
                    if row["bar_diff"] or row["sig_diff"]:
                        body.append(f"  {w}: 봉 다름 {row['bar_diff']} · 신호 다름 {row['sig_diff']} (비교 {row['sampled']})")
                if a["pf"]["universe_src"] != "exchange" or a["pf"]["unknown"]:
                    body.append(f"  확인 못 함: 종목 목록 {'거래소' if a['pf']['universe_src'] == 'exchange' else '저장소 키로 대신(거래소 목록 실패)'} · 과거 보유 확인 실패 신호 {a['pf']['unknown']}")
                if a["store_bad"]:
                    body.append(f"  저장소: 최근 상태 {'있음' if fresh else '없음/오래됨'} · 연결 {ws.get('connected')}/{ws.get('conns')} · "
                                f"늦은 종목 {a['pf']['stale']} · 없는 종목 {a['pf']['missing']} {' '.join(a['pf']['gap_syms'][:5])}")
                _send(db, "\n".join(body)[:4000])
    except Exception as e:                                                   # noqa: BLE001
        logger.exception("[Fix564] 하루 감사 실패: %s", type(e).__name__)
        a["skipped"] = f"error:{type(e).__name__}"
        _fail_alert("하루 감사", e)
    logger.info("[Fix564] 하루 감사 %s", a.get("line") or a)
    return a


def audit_line(now_ms: int) -> str | None:
    """하루 보고(KST 09:20) 맨 위에 붙일 한 줄 — 어제 감사가 있을 때만."""
    try:
        a = json.loads(_r().get("scan:audit:last") or "null")
        want = datetime.fromtimestamp((now_ms // DAY * DAY - DAY) / 1000, tz=timezone.utc).strftime("%Y-%m-%d")
        return a.get("line") if isinstance(a, dict) and a.get("day") == want and not a.get("skipped") else None
    except Exception:                                                        # noqa: BLE001
        return None
