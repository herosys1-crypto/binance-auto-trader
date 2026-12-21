"""🧪 가상 매매 학습 워커 (Fix 361, 2026-09-08) — 매 15분 감시 대상을 훑어 가상 진입·관리·기록, 학습 일지로 부트스트랩.

사장님 (2026-09-08 verbatim): "지금부터 실시간 자동은 종료했어 가상으로 포지션 진입해서 성공과 실패를 기록저장 학습해서
다시 실시간 운영시작 하면 그때 적용할 수 있게 학습해줘 꼭 성리할수 있는 롱과숏 포지션 진입하고 익절중에 포지션 추가해서
수익을 만들 자리를 찾아줘"

🚨 주문 0건 — 이 워커는 `bc.get_24hr_ticker()` / `bc.get_klines()` 로 **읽기만** 한다. 실주문 경로와 무관.

  once     : 15분마다(cron 1,16,31,46). 감시 대상(당일 상승/하락 top N ∪ 열린 가상 포지션의 심볼)을 훑어
             ① 열린 가상 포지션을 진입 이후 완성봉으로 재관리(`paper_trading.manage_trade`, 미래참조 없음 — 상태 없이 매번 처음부터)
             ② `chart_learning.RULES` 12종 + 기준선 2종이 그 봉에서 발동했으면 가상 진입(`paper_trading.open_trade`).
             사이클 끝에 학습 일지 백필을 이어서(설정 ON 이고 미완이면) 진행한다.
  backfill : `chart_learning_days`(라벨링 완료 행)을 오래된 것부터 같은 엔진으로 되돌려 첫 표본을 만든다. API 호출 없음.
  report   : `paper_trading.build_report` → markdown/JSON.
  status   : source×status 건수, 백필 커서, 마지막 사이클 요약(Redis).

3·5일 태그·변동률은 자체 계산하지 않고 오늘/어제 `chart_learning_days` 스냅샷에서 병합한다 —
같은 정보를 두 워커가 각자 API 로 다시 재는 낭비를 없앤다(스냅샷이 없으면 3·5일 태그 없이 진행 = fail-open).

CLI (컨테이너 안):
  python -m app.workers.paper_trading_worker once
  python -m app.workers.paper_trading_worker backfill --limit 300
  python -m app.workers.paper_trading_worker report --days 60 [--json]
  python -m app.workers.paper_trading_worker status
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import sys
import time
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import IntegrityError

from app.core.database import SessionLocal
from app.models.chart_learning_day import ChartLearningDay
from app.services import chart_learning as CL
from app.services import paper_trading as PT
from app.services.market_movers import MIN_QUOTE_VOLUME, change_pct, quote_volume
from app.services.kline_incremental import IncrementalKlines
from app.services import kline_store as KS
from app.workers.chart_learning_worker import MAX_CONSEC_FAIL, SLEEP, _klines, _now_ms, _open

logger = logging.getLogger(__name__)

FIX = "Fix361"
MIN_LIVE_BARS = 30          # Series.build 에 최소 필요한 15m 완성봉 (부족하면 그 심볼만 건너뜀 = fail-open)
CURSOR_KEY = "paper_backfill_last_id"     # system_settings — 백필 진행 커서(마지막 처리 chart_learning_days.id)
DONE_KEY = "paper_backfill_done"          # system_settings — "1" 이면 부트스트랩 완료
REDIS_KEY = "paper_trading:last_cycle"
REDIS_TTL = 172800           # 2일

# ⚖️ 2026-10-02 IP 무게 절감 (Duel kline-incremental): 515종목 × (15m 262 + 4h 82) 를 매 사이클 통째로 받던 것(≈1,545/사이클)을
#   완료봉 증분 캐시로 ≈580 으로. 결과는 전체 조회 + compact 와 같다(시뮬 2,000스텝·3일 동등성 테스트). 프로세스 메모리 캐시라
#   재시작하면 첫 사이클만 예전 무게. 끄기 = system_settings `paper_kline_incremental` = 0 (재시작 불필요, 다음 사이클부터).
KLINE_INCR_KEY = "paper_kline_incremental"
# 💾 Fix 451 (2026-10-14 사장님 「1번 진행해줘」 — 저장 방식 A): 열린 가상 포지션은 마지막 저장 뒤 N분이 지나야 다시 저장한다.
#   10/14 실측: 열린 8,577건이 15분마다 100% 다시 저장(엔진 미실현 값이 매번 바뀜) → DB 변경 기록 하루 ≈1GB.
#   마감(CLOSED)·버전 변경·엔진 없음은 바로 저장 — 판정(마감 행)은 그대로 정확하다. 열린 포지션 화면 값만 최대 N분 늦다.
#   기본 60분(Claude가 정함) · 0 = 예전처럼 매 사이클 저장. 재시작 불필요.
OPEN_WRITE_KEY = "paper_open_write_minutes"
_KC_BC: list = [None]                                   # 이번 사이클의 BinanceClient (fetch 가 매번 읽는다)
# 🗄 Fix 446: 일봉은 Redis 에도 보관 → 재시작해도 꼬리(무게 1)만 · 일봉 전체 재조회 7일마다 (끄기 kline_daily_persist=0)
_KC_STORE = KS.RedisKlineStore("paper")
_KC = IncrementalKlines(lambda s, i, n: _klines(_KC_BC[0], symbol=s, interval=i, limit=n), store=_KC_STORE)


# ══════════════════════════════════════════════════════════════════════
# 설정 (system_settings)
# ══════════════════════════════════════════════════════════════════════

def _open_skip_write(row: Any, res: dict, now: datetime, every_s: float) -> bool:
    """💾 Fix 451: 이번 사이클에 이 열린 행의 저장을 건너뛰나.
    건너뛰지 않음 = 끄기(0) · 이번에 마감 · 엔진 기록 없음 · 엔진 버전 다름 · 마지막 저장 시각 모름 · N분 지남 · 시계 역행."""
    if every_s <= 0 or res.get("status") == "CLOSED":
        return False
    if row.engines is None or row.version != PT.VERSION:
        return False
    ua = getattr(row, "updated_at", None)
    if ua is None:
        return False
    if ua.tzinfo is None:
        ua = ua.replace(tzinfo=timezone.utc)
    age = (now - ua).total_seconds()
    return 0 <= age < every_s


def _setting(db: Any, key: str) -> str | None:
    if db is None:
        return None
    try:
        from app.models.system_setting import SystemSetting
        row = db.get(SystemSetting, key)
        if row is None or row.value is None:
            return None
        v = str(row.value).strip()
        return v or None
    except Exception as e:  # noqa: BLE001
        logger.warning("[%s] %s 조회 실패 → 기본값: %s", FIX, key, e)
        return None


def _set_setting(db: Any, key: str, value: str) -> None:
    from app.models.system_setting import SystemSetting
    row = db.get(SystemSetting, key)
    if row is None:
        db.add(SystemSetting(key=key, value=str(value)))
    else:
        row.value = str(value)
    db.commit()


def _bool_setting(db: Any, key: str, default: bool) -> bool:
    v = _setting(db, key)
    return default if v is None else v.lower() in ("1", "true", "on", "yes")


def _float_setting(db: Any, key: str, default: float, lo: float, hi: float) -> float:
    v = _setting(db, key)
    try:
        f = float(v) if v is not None else float(default)
    except (TypeError, ValueError):
        f = float(default)
    return f if lo <= f <= hi else float(default)


ENGINE_VERSION_KEY = "paper_engine_version"     # Fix 366: 엔진 버전이 바뀌면 백필 커서를 0 으로 되돌려 옛 행을 갱신한다
UPGRADE_PER_SYMBOL = 20                          # 실시간 CLOSED 옛 행 재계산 상한(심볼·사이클당, Claude가 정함)
BREADTH_REDIS_KEY = "market:breadth"
BREADTH_SETTING_KEY = "market_breadth_last"


def _int_setting(db: Any, key: str, default: int, lo: int, hi: int) -> int:
    v = _setting(db, key)
    try:
        return max(lo, min(hi, int(float(v)))) if v is not None else default
    except (TypeError, ValueError):
        return default


RULES_OFF_KEY = "paper_rules_off"   # 🧹 Fix 486 (사장님 11/11 「무작위보다 나쁜 11개 전략 지금 가상매매에서 꺼줘」) — 쉼표 목록


def rules_off_set(raw: str | None) -> frozenset[str]:
    """`paper_rules_off` → 새 가상 진입을 건너뛸 규칙 키. 기준선(무작위)은 비교 기준이라 끌 수 없다."""
    keys = {s.strip() for s in (raw or "").split(",") if s.strip()}
    return frozenset(keys - set(PT.BASELINE_KEYS))


# ══════════════════════════════════════════════════════════════════════
# 1) 실시간 사이클 — 15분마다
# ══════════════════════════════════════════════════════════════════════

def _daily_tags(db: Any) -> dict[str, dict[str, Any]]:
    """오늘/어제 chart_learning_days 스냅샷에서 심볼별 (tags, chg_3d, chg_5d) — 같은 심볼이 둘 다 있으면 최신(오늘)."""
    today = datetime.now(timezone.utc).date()
    out: dict[str, dict[str, Any]] = {}
    rows = db.execute(
        select(ChartLearningDay.symbol, ChartLearningDay.tags, ChartLearningDay.chg_3d, ChartLearningDay.chg_5d)
        .where(ChartLearningDay.snap_date >= today - timedelta(days=1))
        .order_by(ChartLearningDay.snap_date.desc())
    ).all()
    for sym, tags, c3, c5 in rows:
        if sym in out:      # 정렬이 최신 먼저라 이미 있으면 더 옛 행 = 건너뜀
            continue
        out[sym] = {"tags": list(tags or []),
                    "chg_3d": float(c3) if c3 is not None else None,
                    "chg_5d": float(c5) if c5 is not None else None}
    return out


def _store_cycle_summary(summary: dict[str, Any]) -> None:
    try:
        from app.core.redis_client import get_redis_client
        get_redis_client().setex(REDIS_KEY, REDIS_TTL, json.dumps(summary, ensure_ascii=False))
    except Exception as e:  # noqa: BLE001
        logger.debug("[%s] redis 저장 실패 (무시): %s", FIX, e)


def _k_daily_done(sym: str, dc: int) -> str:
    return f"paper:daily_done:{sym}:{dc}"


def _paper_daily_done(sym: str, dc: int) -> bool:
    """Fix 427: 이 심볼의 이 일봉을 이미 판정했나. Redis 실패 = 아니라고 본다(판정 누락보다 창 안 재판정이 낫다)."""
    try:
        from app.core.redis_client import get_redis_client
        return bool(get_redis_client().get(_k_daily_done(sym, dc)))
    except Exception:  # noqa: BLE001
        return False


def _mark_paper_daily_done(sym: str, dc: int) -> None:
    try:
        from app.core.redis_client import get_redis_client
        get_redis_client().setex(_k_daily_done(sym, dc), 2 * 86400, "1")
    except Exception:  # noqa: BLE001
        pass


def _ext_paper_interval(db) -> str:
    """운영 판정 봉을 가상 규칙에 알려 주고, 규칙이 실제로 쓰는 값을 돌려준다(교차 감사: 실패해도 둘이 어긋나지 않게 — 직전 값 유지)."""
    from app.services import external_strategies as ES
    try:
        ES.set_paper_interval(ES.setting(db, "ext_interval"))
    except Exception as e:  # noqa: BLE001
        logger.warning("[Fix427] 외부 전략 판정 봉 조회 실패 → 직전 값 유지(%s): %s", ES.PAPER_INTERVAL, e)
    return ES.PAPER_INTERVAL


def _emapb_coins(db, symbols) -> set[str] | None:
    try:
        from app.services import ema_pullback as EP
        from app.services import external_strategies as ES
        if not EP.coin_only_on(lambda k: ES.setting(db, k)):
            return None
        return set(EP.coin_symbols(None, symbols))       # 조회 전용 세션 (가상매매 세션은 건드리지 않는다)
    except Exception as e:  # noqa: BLE001
        logger.debug("[Fix425] 코인 목록 실패 → 거르지 않음: %s", e)
        return None


def _emapb_params(db) -> None:
    try:
        from app.services import ema_pullback as EP
        from app.services import external_strategies as ES
        EP.set_paper_params(lambda k: ES.setting(db, k))
        from app.services import bb_ema as BE                  # 📊 Fix 429: 볼린저 EMA 가상 판정도 운영 설정 숫자로
        BE.set_paper_params(lambda k: ES.setting(db, k))
        from app.services import bb_wave as BW, triple_ma as TM   # 🌊📐 Fix 431·432
        BW.set_paper_params(lambda k: ES.setting(db, k))
        TM.set_paper_params(lambda k: ES.setting(db, k))
        from app.services import trend_pullback as TRPB           # 🏔 Fix 475
        TRPB.set_paper_params(lambda k: ES.setting(db, k))
        from app.services import consensus_long as CON           # 🤝 Fix 437
        CON.set_paper_params(lambda k: _setting(db, k))
        from app.services import pump_top_short as PTS           # 🔺 Fix 438
        PTS.set_paper_params(lambda k: _setting(db, k))
    except Exception as e:  # noqa: BLE001 — 실패하면 기본값/직전 값으로 판정
        logger.debug("[Fix423] EMA 눌림 가상 인자 갱신 실패: %s", e)


def run_paper_trading_once(decrypt_text, *, limit_symbols: int | None = None) -> dict[str, Any]:
    db, bc = _open(decrypt_text)
    if db is None:
        return {"error": "no account"}
    try:
        from app.models.paper_trade import PaperTrade

        if not _bool_setting(db, PT.S_ENABLED, True):
            return {"skipped": "disabled"}

        # Fix 370 (리드 지시 2026-09-14): 이 코드가 실제로 도는 첫 사이클 시각을 못박는다(있으면 절대 덮지 않는다) —
        #   배포 전에 이미 열려 있던 실시간 행(구 청산 정의로 관리되다 새 엔진값이 그대로 덧씌워진 것)이
        #   새 청산 변형·필터 채택(paper_report_v3) 표본에 섞이면 9/14 분석 창과 겹쳐 사전등록이 무의미해진다.
        #   가상매매가 꺼진 사이클에서는 기록하지 않는다(위 disabled 뒤). 보고서 모듈 문제로 가상 엔진 사이클이 멈추면 안 된다 → try.
        try:
            from app.services import paper_report_v3 as PR3
            if not _setting(db, PR3.PREREG_SETTING_KEY):
                _prereg_now = datetime.now(timezone.utc).isoformat()
                _set_setting(db, PR3.PREREG_SETTING_KEY, _prereg_now)
                db.commit()
                logger.info("[Fix370] 사전등록 시각 기록(최초 1회, 이후 절대 덮지 않음): %s", _prereg_now)
        except Exception as _e370:  # noqa: BLE001
            db.rollback()
            logger.warning("[Fix370] 사전등록 시각 기록 실패 (무시 · 다음 사이클 재시도): %s", _e370)
        t0 = time.time()
        _emapb_params(db)                                   # 📈 Fix 423: EMA 눌림 가상 판정도 운영 설정 숫자로
        n = _int_setting(db, PT.S_TOP_N, 50, 5, 200)

        tickers = bc.get_24hr_ticker()
        if not isinstance(tickers, list) or not tickers:
            logger.warning("[%s] 티커 없음 → 사이클 건너뜀", FIX)
            return {"error": "no tickers"}
        usdt = [t for t in tickers if str(t.get("symbol") or "").endswith("USDT")]
        chg = {str(t["symbol"]): change_pct(t) for t in usdt}
        qv = {str(t["symbol"]): quote_volume(t) for t in usdt}
        # rets={} — 다일 순위는 자체 계산하지 않는다(속도 우선). 3·5일 태그는 아래서 학습 일지로 병합.
        uni = CL.tag_universe(chg, qv, {}, n=n, min_quote_volume=MIN_QUOTE_VOLUME)
        daily = _daily_tags(db)
        # Fix 366 ⑦: 시장 국면 = 거래량 문턱 넘는 심볼 중 24h 상승 비율
        breadth = PT.market_breadth(chg, qv, min_quote_volume=MIN_QUOTE_VOLUME)
        mtag = PT.breadth_tag(breadth, up=_float_setting(db, "paper_breadth_up", PT.BREADTH_UP, 0.5, 1.0),
                              down=_float_setting(db, "paper_breadth_down", PT.BREADTH_DOWN, 0.0, 0.5))
        _publish_breadth(db, breadth, mtag)

        open_syms = set(db.execute(select(PaperTrade.symbol).where(PaperTrade.status == "OPEN")).scalars())
        process_symbols = sorted(set(uni) | open_syms)
        _ep_coins = _emapb_coins(db, process_symbols)       # Fix 425: EMA 눌림은 코인 무기한만 (None = 거르지 않음)
        _ext_daily = _ext_paper_interval(db) == "1d"         # Fix 427: 후지모토·마하세븐 가상 규칙도 운영 판정 봉(ext_interval)을 따른다
        if limit_symbols:
            process_symbols = process_symbols[:limit_symbols]

        rule_side = {r.key: r.side for r in CL.RULES}
        rules_off = rules_off_set(_setting(db, RULES_OFF_KEY))   # 🧹 Fix 486: 진입만 건너뜀 (판정·합의·열린 거래는 그대로)
        now = datetime.now(timezone.utc)
        now_ms = _now_ms()
        opened = managed = closed = processed = 0
        upgraded = upgrade_skipped = 0
        _mass_n: dict[str, int | None] = {}        # 📣 Fix 442: 종목별 이 봉 LONG 규칙 수 (시장 전체 동시 반등 감지)
        _mass_ts = 0
        fails = 0
        # 📐 Fix 372: 규칙이 발동한 심볼만 일봉·5분·1분 차트 상태를 조회해 진입 기록에 붙인다 (사이클당 심볼 1회)
        from app.services import chart_state as CS
        _cs_on = CS.setting_on(db, CS.S_ENABLED, True)
        _cs_1m = CS.setting_on(db, CS.S_1M, True)
        _cs_th = CS.thresholds(db)
        _cs_cache: dict[str, dict[str, Any]] = {}
        _KC_BC[0] = bc
        KS.apply_settings(_KC, _KC_STORE, KS.db_getter(db))      # 🗄 Fix 446
        _incr = _float_setting(db, KLINE_INCR_KEY, 1.0, 0.0, 1.0) >= 0.5
        _open_write_s = _float_setting(db, OPEN_WRITE_KEY, 60.0, 0.0, 1440.0) * 60.0     # 💾 Fix 451
        PT.set_costs(_setting(db, "paper_fee_pct"), _setting(db, "paper_slip_pct"))      # 💸 Fix 452
        PT.set_limit_params(_setting(db, "dir_limit_valid_bars"), _setting(db, "paper_maker_fee_pct"))   # 🧭 Fix 488
        PT.set_limit_shadow(_setting(db, PT.LMT_SHADOW_KEY))   # 🧭 Fix 589: 기본 끔
        write_skipped = 0
        _kc0 = _KC.stats()

        def _kl(sym_: str, interval: str, limit: int) -> list:
            """완료봉만 쓰는 가상매매용 — 증분 캐시(켜짐) 또는 예전처럼 전체 조회. 둘 다 아래 compact 로 진행 중 봉을 뺀다."""
            if _incr:
                return _KC.get_closed(sym_, interval, limit, now_ms)
            return _klines(bc, symbol=sym_, interval=interval, limit=limit)

        for sym in process_symbols:
            try:
                k15 = CL.compact(_kl(sym, interval="15m", limit=262), now_ms=now_ms)
                k4 = CL.compact(_kl(sym, interval="4h", limit=82), now_ms=now_ms, interval_ms=CL.MS_4H)   # Fix 366b: 게이트 재현 80봉
                fails = 0
            except Exception as e:  # noqa: BLE001
                if sym not in uni:
                    # Fix 361b: 감시 밖(열린 가상 포지션만 있는 심볼)의 조회 실패는 연속 실패로 세지 않는다 —
                    #   상장폐지·거래정지 심볼 3개가 나란히 있으면 사이클 전체가 죽는 것을 막는다. 3사이클 연속이면
                    #   그 심볼의 열린 가상 포지션을 SYMBOL_UNAVAILABLE 로 닫아 좀비를 없앤다.
                    n_fail = _bump_fetch_fail(sym)
                    logger.warning("[%s] %s 봉 조회 실패 (감시 밖, %d회): %s", FIX, sym, n_fail, e)
                    if n_fail >= 3:
                        closed += _close_unavailable(db, sym, now, str(e)[:120])
                    time.sleep(SLEEP)
                    continue
                fails += 1
                logger.warning("[%s] %s 봉 조회 실패 (%d/%d): %s", FIX, sym, fails, MAX_CONSEC_FAIL, e)
                if fails >= MAX_CONSEC_FAIL:
                    logger.error("[%s] 연속 실패 → 사이클 중단 (ban 보호). 처리 %d", FIX, processed)
                    break
                continue
            _clear_fetch_fail(sym)
            if len(k15) < MIN_LIVE_BARS:
                logger.debug("[%s] %s 15m 봉 부족(%d) → 건너뜀", FIX, sym, len(k15))
                time.sleep(SLEEP)
                continue
            try:
                series = PT.Series.build(k15, k4)
            except Exception as e:  # noqa: BLE001
                logger.warning("[%s] %s 지표 계산 실패 → 건너뜀: %s", FIX, sym, e)     # Fix 361b: 한 심볼이 사이클을 죽이지 않게
                time.sleep(SLEEP)
                continue
            j = len(k15) - 1

            # Fix 366: 엔진 v2 이전에 닫힌 실시간 행은 창(262봉) 안이면 다시 계산해 새 엔진 값을 채운다
            try:
                _u, _uskip = _upgrade_closed_live_rows(db, PaperTrade, sym, series)
                upgraded += _u
                upgrade_skipped += _uskip
            except Exception as e:  # noqa: BLE001
                logger.warning("[%s] %s 옛 행 재계산 실패 (무시): %s", FIX, sym, e)
            open_rows = db.execute(
                select(PaperTrade).where(PaperTrade.symbol == sym, PaperTrade.status == "OPEN")
            ).scalars().all()
            open_rule_set: set[str] = set()
            for row in open_rows:
                trade_map = {"side": row.side, "entry_price": float(row.entry_price),
                            "entry_bar_ts": int(row.entry_bar_ts), "rule": row.rule,     # 🧭 Fix 488: 기준선 행 지정가 엔진
                            "tp1_pct": float(row.tp1_pct) if row.tp1_pct is not None else None,
                            "chg_24h": float(row.chg_24h) if row.chg_24h is not None else None}
                try:
                    res = PT.manage_trade(trade_map, series)
                except Exception as e:  # noqa: BLE001
                    logger.warning("[%s] %s/%s 관리 실패 (열림 유지): %s", FIX, sym, row.rule, e)
                    open_rule_set.add(row.rule)
                    continue
                if res.get("engines") is None:                 # Fix 361b: 진입 봉이 조회 창 밖 = gap → 닫지 않고 유지
                    logger.info("[%s] %s/%s 진입 봉이 창 밖 (gap %s봉) → 열림 유지", FIX, sym, row.rule, res.get("gap_bars"))
                    open_rule_set.add(row.rule)
                    continue
                if _open_skip_write(row, res, now, _open_write_s):      # 💾 Fix 451: 열린 행은 N분마다만 저장
                    managed += 1
                    write_skipped += 1
                    open_rule_set.add(row.rule)
                    continue
                row.engines = res["engines"]
                row.adds = res["adds"]
                row.bars_seen = res["bars_seen"]
                row.mfe = round(float(res["mfe"]), 4)
                row.mae = round(float(res["mae"]), 4)
                row.version = PT.VERSION                    # Fix 366b: 엔진 값이 지금 버전으로 다시 계산됐다
                managed += 1
                if res["status"] == "CLOSED":
                    row.status = "CLOSED"
                    row.close_reason = res["close_reason"]
                    _xb = int(res.get("exit_bars") or 0)      # Fix 361b: closed_at = 마지막 엔진이 끝난 봉의 마감 시각
                    row.closed_at = (row.opened_at + timedelta(minutes=15 * _xb)) if _xb > 0 else now
                    closed += 1
                else:
                    open_rule_set.add(row.rule)

            # 🗺 Fix 379: 기회지도 S4 는 일봉 하단권 조건이 있다 — 봉 조건(급반등+변동성)이 맞은 1시간 마감에서만 일봉을 받는다.
            #   실패해도 사이클은 계속 (S4 만 이번에 불발). 읽기 전용 조회.
            _ep_ok = _ep_coins is None or sym in _ep_coins          # Fix 425: 심볼마다 먼저 정한다 (앞 심볼 값이 새지 않게)
            try:
                from app.services import ema_pullback as _EPF
                _EPF.set_paper_symbol_ok(_ep_ok)
                from app.services import trend_pullback as _TRPBF        # 🏔 Fix 475: 대형 규칙이 시총을 보려면 심볼이 필요
                _TRPBF.set_paper_symbol(sym)
            except Exception:  # noqa: BLE001
                pass
            _need_ep, _dc, _cx = False, None, None                 # Fix 427: 앞 심볼 값이 새지 않게 먼저 초기화
            #   🗓 Fix 424: EMA 추세 눌림(일봉)은 하루 마지막 15분봉에서 일봉 300개를 받는다 (하루 한 번 · 무게 2). 둘 다면 큰 쪽 하나로.
            try:
                from app.services import ema_pullback as EP
                from app.services import opportunity_zones as OZ
                _cx = series.ctx(j)
                # Fix 427: 일봉 마감 뒤 1시간 창 · 심볼별 하루 한 번 (사이클이 밀려 23:45 봉을 놓쳐도 판정, 두 번 판정은 안 함)
                _dc = EP.day_close_of(_cx.kl15) if (_ep_ok or _ext_daily) else None
                _daily_done = _dc is not None and _paper_daily_done(sym, _dc)
                EP.set_paper_daily_done(_daily_done)
                _need_ep = _dc is not None and not _daily_done   # 후지모토·마하세븐(일봉)·EMA 눌림이 같은 일봉을 쓴다
                if _need_ep or OZ.needs_daily(_cx.kl15, _cx.kl1h):
                    series.k1d = CL.compact(_kl(sym, interval="1d", limit=300 if _need_ep else 61), now_ms=now_ms,
                                            interval_ms=CL.MS_DAY)
            except Exception as e:  # noqa: BLE001
                logger.warning("[Fix379] %s 일봉 조회 실패 → 기회지도 S4·EMA 눌림 이번 판정 생략: %s", sym, e)
            try:
                fired = PT.evaluate_rules(series, j)
            except Exception as e:  # noqa: BLE001
                logger.warning("[%s] %s 규칙 평가 실패 → 신규 진입 없음: %s", FIX, sym, e)
                fired = {}
            _con_n = None
            if fired:
                try:                                                # 🤝 Fix 437: 같은 봉 LONG 규칙 수 + 시장폭 → 합의 LONG
                    from app.services import consensus_long as _CON
                    _con_n = _CON.apply(fired, rule_side, breadth)
                except Exception as e:  # noqa: BLE001 — 합의 판정 실패가 다른 규칙 진입을 막지 않게
                    logger.debug("[Fix437] %s 합의 판정 실패: %s", sym, e)
            _mass_n[sym] = _con_n                                   # 📣 Fix 442
            try:
                _mass_ts = max(_mass_ts, int(k15[j][0]))
            except Exception:  # noqa: BLE001
                pass
            _pts_n = None
            if fired:
                try:                                                # 🔺 Fix 438: SHORT 규칙 + 24h 급등(+30% / +10% · 시장폭 중간) → 급등 정점 SHORT
                    from app.services import pump_top_short as _PTS
                    _pts_n = _PTS.apply(fired, rule_side, chg.get(sym), breadth)
                except Exception as e:  # noqa: BLE001 — 실패가 다른 규칙 진입을 막지 않게
                    logger.debug("[Fix438] %s 급등 정점 판정 실패: %s", sym, e)
            try:                                                    # Fix 425: 평가 끝 → 플래그 기본값으로 (회차 밖으로 새지 않게)
                _EPF.set_paper_symbol_ok(True)
                _EPF.set_paper_daily_done(False)
                if _need_ep and _cx is not None and _EPF.daily_is_fresh(series.k1d, _cx.kl15):   # Fix 427: 그날 일봉으로 판정했다 → 오늘은 끝 (실패·묵음이면 다음 사이클 재시도)
                    _mark_paper_daily_done(sym, _dc)
            except Exception:  # noqa: BLE001
                pass
            tags = sorted(set(uni.get(sym, {}).get("tags") or []) | set(daily.get(sym, {}).get("tags") or [])
                          | ({mtag} if mtag else set()))
            chg24 = chg.get(sym)
            chg3 = daily.get(sym, {}).get("chg_3d")
            chg5 = daily.get(sym, {}).get("chg_5d")
            for key, hit in fired.items():
                if not hit or key in open_rule_set or key in rules_off:      # 이미 열린 같은 (심볼, 규칙) = 한 번에 하나만 · Fix 486 끈 규칙
                    continue
                side = PT.BASELINE_KEYS.get(key) or rule_side.get(key)
                if side is None:
                    continue
                try:
                    t = PT.open_trade(symbol=sym, side=side, rule=key, series=series, j=j, tags=tags,
                                      chg_24h=chg24, chg_3d=chg3, chg_5d=chg5, source="live", fired=fired)
                    t["snapshot"]["market_breadth"] = breadth
                    if key == "consensus_long":                    # 🤝 Fix 437: 판정 근거 기록
                        t["snapshot"]["consensus"] = {"n_long": _con_n, "breadth": breadth}
                    elif key in ("pumptop_short_30", "pumptop_short_mid"):   # 🔺 Fix 438: 판정 근거 기록
                        t["snapshot"]["pumptop"] = {"n_short": _pts_n, "chg_24h": chg.get(sym), "breadth": breadth}
                    _cs = _chart_state_for(bc, sym, side, series, now_ms, _cs_cache, on=_cs_on, include_1m=_cs_1m, th=_cs_th)
                    if _cs is not None:
                        t["snapshot"]["chart_state"] = _cs
                except Exception as e:  # noqa: BLE001
                    logger.warning("[%s] %s/%s 가상 진입 기록 실패 → 건너뜀: %s", FIX, sym, key, e)
                    continue
                opened_at = datetime.fromtimestamp(t["entry_bar_ts"] / 1000, tz=timezone.utc) + timedelta(minutes=15)
                row = PaperTrade(source=t["source"], symbol=t["symbol"], side=t["side"], rule=t["rule"],
                                 entry_bar_ts=t["entry_bar_ts"], entry_price=t["entry_price"], tp1_pct=t["tp1_pct"],
                                 opened_at=opened_at, status="OPEN", tags=t["tags"], chg_24h=t["chg_24h"],
                                 chg_3d=t["chg_3d"], chg_5d=t["chg_5d"], snapshot=t["snapshot"], version=t["version"])
                try:
                    with db.begin_nested():
                        db.add(row)
                        db.flush()
                    opened += 1
                    open_rule_set.add(key)
                except IntegrityError as e:
                    logger.debug("[%s] %s/%s 같은 진입봉 중복 → 건너뜀: %s", FIX, sym, key, e)

            processed += 1
            if processed % 25 == 0:
                db.commit()
            time.sleep(SLEEP)
        db.commit()

        try:                                                         # 📣 Fix 442: 시장 전체 동시 반등 (알림·기록 전용)
            from app.services import mass_rebound as MR
            _mp = MR.params_from(lambda k: _setting(db, k))
            _mh = MR.detect(_mass_n, _mp)
            if _mh and _mass_ts:
                from app.core.redis_client import get_redis_client
                MR.record_and_alert(db, get_redis_client(), bar_ts=_mass_ts, symbols=_mh, breadth=breadth, p=_mp)
                logger.warning("[Fix442] 📣 시장 전체 동시 반등 — %d종목 (봉 %s)", len(_mh), _mass_ts)
        except Exception as e:  # noqa: BLE001 — 감지 실패가 가상매매를 막지 않게
            logger.debug("[Fix442] 감지 실패: %s", e)

        backfill_res: dict[str, Any] | None = None
        if _bool_setting(db, PT.S_BACKFILL, True):     # Fix 361b: done 은 정보용 — 늦게 라벨된 행을 위해 매 사이클 확인
            try:
                backfill_res = backfill_from_journal(db, limit_rows=300)
            except Exception as e:  # noqa: BLE001
                logger.warning("[%s] 백필 실패 (무시): %s", FIX, e)

        res: dict[str, Any] = {"at": now.isoformat(), "symbols": len(process_symbols), "opened": opened,
                               "managed": managed, "closed": closed, "seconds": round(time.time() - t0, 1),
                               "write_skipped": write_skipped,
                               "breadth": breadth, "regime": mtag, "engine_version": PT.VERSION,
                               "upgraded": upgraded, "upgrade_skipped": upgrade_skipped}
        if backfill_res is not None:
            res["backfill"] = backfill_res
        _kc1 = _KC.stats()
        res["klines"] = {"enabled": _incr, **{k: _kc1[k] - _kc0.get(k, 0) for k in
                         ("weight", "fetch_calls", "full", "incremental", "closed_hit", "fallback", "fetch_errors")}}
        _store_cycle_summary(res)
        # 🚨 할 일이 0건이어도 한 줄 남긴다 — 침묵을 고장으로 착각하지 않게 (Fix 353 교훈).
        logger.info("[%s] 가상매매: 감시 %d · 열림 %d · 관리 %d(저장 생략 %d) · 마감 %d · 옛행갱신 %d(창밖 %d) · 국면 %s(%s) · %.0fs · 봉 무게 %d(%s)",
                    FIX, res["symbols"], opened, managed, write_skipped, closed, upgraded, upgrade_skipped, mtag, breadth, res["seconds"],
                    res["klines"]["weight"], "증분" if _incr else "전체")
        return res
    finally:
        db.close()


# ══════════════════════════════════════════════════════════════════════
# 2) 백필 — chart_learning_days 를 오래된 것부터 재구성 (API 호출 없음)
# ══════════════════════════════════════════════════════════════════════

def _chart_state_for(bc: Any, sym: str, side: str, series: "PT.Series", now_ms: int, cache: dict[str, dict[str, Any]], *,
                     on: bool, include_1m: bool, th: dict[str, float]) -> dict[str, Any] | None:
    """📐 Fix 372 (2026-09-15 사장님 「가상매매과 모든 거래에서 이제는 5분과 일일차트 그리고 필요하면 1분차트까지 학습」):
    이미 받은 15분·4시간·(15분 합성)1시간 봉은 재사용하고 일봉·5분·1분만 조회한다. 같은 사이클 같은 심볼은 한 번만 조회.
    실패해도 가상 진입은 그대로 기록된다 (chart_state 만 빠진다)."""
    if not on:
        return None
    try:
        if sym not in cache:
            from app.services import chart_state as CS
            have = {"15m": series.allk[-60:], "4h": series.k4h[-60:], "1h": series.k1h[-60:]}
            cache[sym] = CS.capture(bc, sym, side, now_ms=now_ms, klines=have, include_1m=include_1m, th=th)
        return {**cache[sym], "side": side}
    except Exception as e:  # noqa: BLE001
        logger.warning("[Fix372] %s 차트 상태 기록 실패 (가상 진입은 계속): %s", sym, e)
        return None


def _bump_fetch_fail(sym: str) -> int:
    """감시 밖 심볼의 연속 조회 실패 횟수 (Redis, 1일 TTL). Redis 실패 = 1 (정리하지 않음)."""
    try:
        from app.core.redis_client import get_redis_client
        r = get_redis_client()
        n = int(r.incr(f"paper_trading:fetch_fail:{sym}"))
        r.expire(f"paper_trading:fetch_fail:{sym}", 86400)
        return n
    except Exception:  # noqa: BLE001
        return 1


def _clear_fetch_fail(sym: str) -> None:
    try:
        from app.core.redis_client import get_redis_client
        get_redis_client().delete(f"paper_trading:fetch_fail:{sym}")
    except Exception:  # noqa: BLE001
        pass


def _close_unavailable(db: Any, sym: str, now: datetime, why: str) -> int:
    """상장폐지·거래정지 등으로 봉을 못 받는 심볼의 열린 가상 포지션을 닫는다 (좀비 방지). 기록은 그대로, 사유만 남긴다."""
    from app.models.paper_trade import PaperTrade
    rows = db.execute(select(PaperTrade).where(PaperTrade.symbol == sym, PaperTrade.status == "OPEN")).scalars().all()
    for row in rows:
        row.status = "CLOSED"
        row.close_reason = f"SYMBOL_UNAVAILABLE: {why}"[:60]
        row.closed_at = now
    if rows:
        logger.warning("[%s] %s 열린 가상 포지션 %d건 SYMBOL_UNAVAILABLE 로 정리", FIX, sym, len(rows))
    return len(rows)


def _publish_breadth(db: Any, breadth: float | None, tag: str | None) -> None:
    """Fix 366 ⑦: 국면을 Redis(1h) 와 system_settings 에 남긴다 — 나중에 실코드 방향 게이트가 읽을 자리."""
    payload = json.dumps({"at": datetime.now(timezone.utc).isoformat(), "breadth": breadth, "tag": tag}, ensure_ascii=False)
    try:
        from app.core.redis_client import get_redis_client
        get_redis_client().setex(BREADTH_REDIS_KEY, 3600, payload)
    except Exception as e:  # noqa: BLE001
        logger.debug("[%s] breadth redis 저장 실패 (무시): %s", FIX, e)
    try:
        _set_setting(db, BREADTH_SETTING_KEY, payload)
        db.commit()
    except Exception as e:  # noqa: BLE001
        logger.debug("[%s] breadth 설정 저장 실패 (무시): %s", FIX, e)
        db.rollback()


def _upgrade_closed_live_rows(db: Any, PaperTrade, sym: str, series: "PT.Series") -> tuple[int, int]:
    """Fix 366: 엔진 버전이 낮은 실시간 CLOSED 행을 현재 봉 창으로 다시 계산. 창 밖(gap)은 건너뛰고 버전만 그대로 둔다."""
    rows = db.execute(
        select(PaperTrade).where(PaperTrade.symbol == sym, PaperTrade.source == "live",
                                 PaperTrade.status == "CLOSED", PaperTrade.version < PT.VERSION)
        .order_by(PaperTrade.id.desc()).limit(UPGRADE_PER_SYMBOL)
    ).scalars().all()
    n = skipped = 0
    for row in rows:
        trade_map = {"side": row.side, "entry_price": float(row.entry_price), "entry_bar_ts": int(row.entry_bar_ts),
                     "tp1_pct": float(row.tp1_pct) if row.tp1_pct is not None else None,
                     "chg_24h": float(row.chg_24h) if row.chg_24h is not None else None}
        res = PT.manage_trade(trade_map, series)
        if res.get("engines") is None:                    # 진입 봉이 창 밖 = 여기선 못 고친다 (백필 경로가 CLOSED 행을 갱신)
            skipped += 1
            continue
        row.engines, row.adds = res["engines"], res["adds"]
        row.bars_seen = res["bars_seen"]
        row.mfe, row.mae = round(float(res["mfe"]), 4), round(float(res["mae"]), 4)
        if res["status"] == "OPEN":
            # Fix 366b (C2/C7): 새 엔진(TP1 15·손절 10/15)이 아직 안 끝남 → 검열로 못 박지 않고 version 1 유지, 다음 사이클 재시도
            #   (진입이 창 안이면 48h 안에 반드시 끝난다)
            continue
        row.close_reason = res["close_reason"]
        _xb = int(res.get("exit_bars") or 0)
        if _xb > 0:
            row.closed_at = row.opened_at + timedelta(minutes=15 * _xb)
        row.version = PT.VERSION
        n += 1
    return n, skipped


def backfill_from_journal(db: Any, *, limit_rows: int = 300) -> dict[str, Any]:
    from app.models.paper_trade import PaperTrade

    # Fix 366: 엔진 버전이 올라가면 커서를 0 으로 — 옛 백필 행을 새 엔진 값으로 갱신(on_conflict_do_update, version 조건)
    if (_setting(db, ENGINE_VERSION_KEY) or "") != str(PT.VERSION):
        _set_setting(db, CURSOR_KEY, "0")
        _set_setting(db, DONE_KEY, "0")
        _set_setting(db, ENGINE_VERSION_KEY, str(PT.VERSION))
        db.commit()
        logger.info("[%s] 엔진 v%d — 백필 커서 리셋 (옛 행 갱신 시작)", FIX, PT.VERSION)
    last_id = int(_setting(db, CURSOR_KEY) or "0")
    rows = db.execute(
        select(ChartLearningDay)
        .where(ChartLearningDay.id > last_id, ChartLearningDay.outcome_status == "DONE")
        .order_by(ChartLearningDay.id)
        .limit(limit_rows)
    ).scalars().all()
    if not rows:
        if (_setting(db, DONE_KEY) or "") != "1":
            _set_setting(db, DONE_KEY, "1")
            logger.info("[%s] 백필 부트스트랩 완료 (cursor=%d) — 이후 새로 라벨된 행만", FIX, last_id)
        return {"done": True, "last_id": last_id}

    t0 = time.time()
    _emapb_params(db)                                   # 📈 Fix 423
    inserted = skipped_short = skipped_dup = failed = 0
    max_id = last_id
    for i, row in enumerate(rows, start=1):
        max_id = row.id
        kl = row.klines or {}
        pre15, pre4, fwd15 = kl.get("15m") or [], kl.get("4h") or [], kl.get("15m_fwd") or []
        if not pre15 or not fwd15:
            skipped_short += 1
            continue
        try:
            trades = PT.backfill_row(
                symbol=row.symbol, pre15=pre15, pre4h=pre4, fwd15=fwd15, tags=row.tags or [],
                chg_24h=float(row.chg_24h) if row.chg_24h is not None else None,
                chg_3d=float(row.chg_3d) if row.chg_3d is not None else None,
                chg_5d=float(row.chg_5d) if row.chg_5d is not None else None,
            )
        except Exception as e:  # noqa: BLE001
            failed += 1
            logger.warning("[%s] 백필 %s(id=%d) 실패 (건너뜀): %s", FIX, row.symbol, row.id, e)
            continue
        for t in trades:
            opened_at = datetime.fromtimestamp(t["entry_bar_ts"] / 1000, tz=timezone.utc) + timedelta(minutes=15)
            _xb = int(t.get("exit_bars") or 0) or int(t.get("bars_seen") or 0)
            closed_at = opened_at + timedelta(minutes=15 * _xb)      # Fix 361b: 마지막 엔진이 끝난 봉 (미완이면 자료 끝)
            stmt = pg_insert(PaperTrade).values(
                source=t["source"], symbol=t["symbol"], side=t["side"], rule=t["rule"],
                entry_bar_ts=t["entry_bar_ts"], entry_price=t["entry_price"], tp1_pct=t.get("tp1_pct"),
                opened_at=opened_at, closed_at=closed_at, status=t["status"], close_reason=t.get("close_reason"),
                tags=t.get("tags") or [], chg_24h=t.get("chg_24h"), chg_3d=t.get("chg_3d"), chg_5d=t.get("chg_5d"),
                snapshot=t.get("snapshot"), engines=t.get("engines"), adds=t.get("adds"),
                bars_seen=t.get("bars_seen") or 0, mfe=t.get("mfe"), mae=t.get("mae"),
                version=t.get("version", PT.VERSION),
            )
            stmt = stmt.on_conflict_do_update(
                index_elements=["symbol", "rule", "entry_bar_ts"],
                set_={"engines": stmt.excluded.engines, "adds": stmt.excluded.adds, "tp1_pct": stmt.excluded.tp1_pct,
                      "close_reason": stmt.excluded.close_reason, "closed_at": stmt.excluded.closed_at,
                      "tags": stmt.excluded.tags, "snapshot": stmt.excluded.snapshot,
                      "bars_seen": stmt.excluded.bars_seen, "mfe": stmt.excluded.mfe, "mae": stmt.excluded.mae,
                      "version": stmt.excluded.version},
                where=((PaperTrade.version < PT.VERSION) & (PaperTrade.status == "CLOSED")),   # Fix 366b: 옛 엔진의 CLOSED 행만 갱신 (열린 실시간 행은 관리 루프가)
            )
            result = db.execute(stmt)
            if result.rowcount:
                inserted += 1
            else:
                skipped_dup += 1
        if i % 25 == 0:
            db.commit()
    # Fix 361b: 커서 = 워터마크. 처리한 최대 id 보다 아래에 아직 PENDING(미라벨) 행이 있으면 그 앞으로 물러난다 —
    #   라벨링 잡이 나중에 DONE 으로 바꾼 행을 놓치지 않게 (중복 삽입은 on_conflict 로 무해, 행당 0.04s).
    from sqlalchemy import func as _func
    _min_pending = db.execute(
        select(_func.min(ChartLearningDay.id)).where(ChartLearningDay.outcome_status == "PENDING",
                                                    ChartLearningDay.id <= max_id)).scalar()
    cursor = max_id if _min_pending is None else min(max_id, int(_min_pending) - 1)
    _set_setting(db, CURSOR_KEY, str(cursor))
    if (_setting(db, DONE_KEY) or "") == "1":
        _set_setting(db, DONE_KEY, "0")
    db.commit()
    res = {"rows": len(rows), "inserted": inserted, "skipped_short": skipped_short, "skipped_dup": skipped_dup,
           "failed": failed, "last_id": max_id, "seconds": round(time.time() - t0, 1)}
    logger.info("[%s] 백필: 행 %d · 저장 %d · 짧음 %d · 중복 %d · 실패 %d · cursor=%d · %.0fs",
                FIX, len(rows), inserted, skipped_short, skipped_dup, failed, max_id, res["seconds"])
    return res


# ══════════════════════════════════════════════════════════════════════
# 3) 보고서 / 상태
# ══════════════════════════════════════════════════════════════════════

def build_report_from_db(db: Any, days: int = 60) -> dict[str, Any]:
    from app.models.paper_trade import PaperTrade
    cutoff = datetime.now(timezone.utc) - timedelta(days=days)
    rows = db.execute(
        select(PaperTrade).where(PaperTrade.status == "CLOSED", PaperTrade.opened_at >= cutoff)
    ).scalars().all()
    trades = [{"status": r.status, "engines": r.engines, "adds": r.adds, "rule": r.rule, "side": r.side, "version": r.version,
              "symbol": r.symbol, "tags": r.tags, "source": r.source,
              "opened_at": r.opened_at.isoformat() if r.opened_at else None} for r in rows]
    return PT.build_report(trades)


def build_report_v3_from_db(db: Any, days: int = 30) -> dict[str, Any]:
    """🧪 Fix 370 — 새 보고서(v3): 실시간(source=live)만 · 같은 6시간 창 무작위(baseline) 대비 · 심볼×시간 클러스터 ·
    사전등록(system_settings.paper_prereg_at, 없으면 PREREG_AT_DEFAULT) 이후 표본만 채택 판정. 옛 build_report_from_db()/
    PT.build_report() 는 그대로 둔다(고정 테스트가 있고 참고용 legacy 경로로 계속 노출) — app/services/paper_report_v3.py 담당."""
    from app.services import paper_report_v3 as PR3

    prereg_at = PR3.resolve_prereg_at(db)
    rows = PR3.load_live_rows(db, days=days)
    lots = PR3.load_add_lots(db, days=days)
    context = PR3.sql_context(db, days=days)
    return PR3.build_report_v3(rows, lots, context, prereg_at=prereg_at, now=datetime.now(timezone.utc))


def status(db: Any) -> dict[str, Any]:
    from app.models.paper_trade import PaperTrade
    counts: dict[str, dict[str, int]] = {}
    for src, st, cnt in db.execute(
        select(PaperTrade.source, PaperTrade.status, func.count()).group_by(PaperTrade.source, PaperTrade.status)
    ).all():
        counts.setdefault(src, {})[st] = int(cnt)
    last_cycle = None
    try:
        from app.core.redis_client import get_redis_client
        raw = get_redis_client().get(REDIS_KEY)
        if raw:
            last_cycle = json.loads(raw)
    except Exception as e:  # noqa: BLE001
        logger.debug("[%s] redis 조회 실패 (무시): %s", FIX, e)
    return {"counts": counts, "backfill_last_id": _setting(db, CURSOR_KEY),
            "backfill_done": _setting(db, DONE_KEY) == "1", "last_cycle": last_cycle}


# ══════════════════════════════════════════════════════════════════════
# CLI
# ══════════════════════════════════════════════════════════════════════

def main(argv: list[str] | None = None) -> int:
    import app.core.logging  # noqa: F401
    from app.core.crypto import decrypt_text

    p = argparse.ArgumentParser(description="가상 매매 학습 (Fix 361)")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("once")
    bf = sub.add_parser("backfill")
    bf.add_argument("--limit", type=int, default=300)
    r = sub.add_parser("report")
    r.add_argument("--days", type=int, default=60)
    r.add_argument("--json", action="store_true")
    r.add_argument("--v3", action="store_true", help="Fix 370: 새 보고서(실시간만·사전등록 이후만 채택)")
    sub.add_parser("status")
    a = p.parse_args(argv)
    try:
        os.nice(10)     # 실매매 워커보다 낮은 우선순위
    except (AttributeError, OSError):
        pass

    if a.cmd == "once":
        print(json.dumps(run_paper_trading_once(decrypt_text), ensure_ascii=False))
    elif a.cmd == "backfill":
        with SessionLocal() as db:
            print(json.dumps(backfill_from_journal(db, limit_rows=a.limit), ensure_ascii=False))
    elif a.cmd == "report":
        with SessionLocal() as db:
            if a.v3:
                rep = build_report_v3_from_db(db, a.days)
                from app.services import paper_report_v3 as PR3
                print(json.dumps(rep, ensure_ascii=False) if a.json else PR3.render_markdown_v3(rep))
            else:
                rep = build_report_from_db(db, a.days)
                print(json.dumps(rep, ensure_ascii=False) if a.json else PT.render_markdown(rep))
    elif a.cmd == "status":
        with SessionLocal() as db:
            print(json.dumps(status(db), ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
