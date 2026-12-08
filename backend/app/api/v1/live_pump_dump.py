"""🚀 Live Pump/Dump API — 급등락 실시간 진입 (v133d → **v147 실측 로직 전환**)

사장님 요구 (2026-08-13): "급등 급락 중 진입 별도 메뉴!"
사장님 결정 (2026-08-14): "급등락 실시간 진입은 **15분봉 20% 전후** 급등락으로 해줘"
사장님 결정 (2026-08-14 v147d): 상한 확대 — "**27.5**로 해줘"

🚨 v147 이전(v133c)의 문제 — 실측과 정면으로 어긋났습니다:
    · 5분 ±1.5% / 1시간 ±3% 만 보고 **무조건 추격** (급등=LONG, 급락=SHORT)
    · 실제로 이런 화면이 나왔습니다:
        AKEUSDT → 1시간 **-7.01%** 인데 5분 +3.45% 라고 **LONG 추천**
        = 하락 추세 속 5분 반등을 추격 = 칼날 잡기
    · 실측 근거 (scripts/study_pump_dump_20pct.py, 181심볼 5m 7,200봉):
        - 급락은 양방향 모두 기대값 없음 (역추세 6셀 vs 추격 5셀 = 동전던지기)
        - 작은 임계(1.5~3%)는 노이즈 — 수수료(왕복 0.08%)도 못 넘김

✅ v147 = PumpDumpLiveAnalyzer 단일 경로로 통일:
    · **15m 17.5~27.5% 밴드** 에서만 신호 (5m 신호는 OFF)
      단, 하위 밴드별로 TP/SL 이 다릅니다 (v147d 재측정 — 합치면 기대값이 나빠져서):
        17.5~22.5% → +5%/-5% 짧게 / 22.5~27.5% → +15%/-7% 길게
    · **급등 → 추격 LONG** (실측 양의 기대값 54셀 중 37셀이 여기)
    · **급락 → 진입 비권장** (side=None, 화면에 이유 표시)
    · TP/SL·기대값·표본 수를 신호와 함께 반환 = 사장님이 근거를 보고 판단

spec: docs/PUMP_DUMP_LIVE_STRATEGY_SPEC.md
"""
from __future__ import annotations

import logging
from typing import Any

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import get_current_user_id, get_db
from app.core.crypto import decrypt_text
from app.integrations.binance.client import BinanceClient
from app.models.exchange_account import ExchangeAccount
from app.services.pump_dump_live_analyzer import PumpDumpLiveAnalyzer

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/live-pump-dump", tags=["live-pump-dump"])

# ⚡ Fix 399 (2026-09-24): 화면 공유 캐시 TTL. 폴링 60초보다 짧게 둬서 한 화면의 신선도는
#   그대로 두고, 화면이 여러 개일 때만 거래소 호출을 하나로 묶는다. 「Claude가 정함」.
LIVE_SCAN_CACHE_TTL_SEC = 45
# ⚖️ Fix 422 (2026-10-05) 사장님 「서버에서 30으로 강제」: 새로고침 안 한 옛 화면 탭이 max_symbols=60 을 계속 보내
#   분당 ~125 weight 를 썼다(nginx 로그: Windows PC Chrome 한 대). 요청 값과 무관하게 상한을 서버에서 건다.
LIVE_SCAN_MAX_SYMBOLS = 30        # 사장님이 정한 값 (verbatim, 10/04 「3번 진행」 · 10/05 「서버에서 30으로 강제」)


@router.get("/scan")
def scan_live_pump_dump(
    max_symbols: int = Query(default=30, ge=10, le=150),   # ⚖️ Fix 421 사장님 결정(10/04): 60 → 30 (24h 변동 큰 순 상위)
    include_dump: bool = Query(
        default=False,  # 🌟 v153 사장님 (2026-08-16): 기본 False! 85%+ 만 표시!
        description="급락도 목록에 표시할지",
    ),
    min_confidence: float = Query(
        default=0.85,  # 🌟 v153 사장님: 「85% 이상만 노출!」
        ge=0.0, le=1.0,
        description="이 신뢰도 미만 = 목록에서 제외 (백엔드에서 학습 자료로 별도 저장!)",
    ),
    db: Session = Depends(get_db),
    user_id: int = Depends(get_current_user_id),
) -> dict[str, Any]:
    """🚀 15분봉 17.5~27.5% 급등락 실시간 스캔 (v147d 실측 로직).

    반환 alert 는 **근거를 함께** 실어 보냅니다:
      side / tp_pct / sl_pct / expected_value_pct / tp_first_rate / sample_n
    급락은 side=None + 「진입 비권장」 사유가 담깁니다.
    """
    # ⚡ Fix 399 (2026-09-24): 화면 여러 개가 같은 스캔을 각각 돌리지 않게 **공유 캐시**를 둔다.
    #
    #   실측(Fix 393/394 계측): 이 경로가 분당 weight 111~163 (한도 2400 의 5~7%) 를 쓴다.
    #   한 번 스캔 = 60종목 × (15m + 5m) = **호출 120건**, 화면 폴링은 60초.
    #   즉 데스크탑+모바일을 같이 열면 그대로 2배가 된다 (사장님이 그렇게 쓰신다).
    #   TTL 45초 = 폴링 주기(60초)보다 짧아 **한 화면의 신선도는 그대로**이고,
    #   화면이 여러 개여도 거래소 호출은 한 번으로 묶인다. (45 = 「Claude가 정함」)
    max_symbols = min(int(max_symbols), LIVE_SCAN_MAX_SYMBOLS)   # Fix 422: 캐시 키도 30 으로 모여 화면끼리 공유
    _cache_key = f"live_pump_dump:scan:{max_symbols}:{int(include_dump)}:{min_confidence}"
    _redis = None
    try:
        from app.core.redis_client import get_redis_client
        _redis = get_redis_client()
        _hit = _redis.get(_cache_key)
        if _hit:
            import json as _json
            _data = _json.loads(_hit.decode() if isinstance(_hit, bytes) else _hit)
            _data["cached"] = True
            return _data
    except Exception:          # 캐시 문제로 화면이 죽으면 안 된다
        _redis = None

    from app.services.primary_account import primary_account  # Fix 529 주 계정 (실계정 여러 개여도 멈추지 않게)
    account = primary_account(db)
    if not account:
        return {"alerts": [], "error": "no mainnet account"}

    bc = BinanceClient(
        api_key=decrypt_text(account.api_key_enc),
        api_secret=decrypt_text(account.api_secret_enc),
        is_testnet=False,
    )

    try:
        tickers = bc.get_24hr_ticker()
        if not isinstance(tickers, list):
            return {"alerts": [], "error": "invalid ticker response"}
    except Exception as e:
        logger.warning("[live_pump_dump] ticker 실패: %s", e)
        return {"alerts": [], "error": str(e)}

    # 1차 후보 = 24h 변동이 큰 순 (15m 20% 급등은 대개 24h 도 크게 움직임)
    usdt = [t for t in tickers if str(t.get("symbol", "")).endswith("USDT")]
    try:
        usdt.sort(key=lambda x: abs(float(x.get("priceChangePercent", 0) or 0)), reverse=True)
    except Exception:
        pass
    candidates = usdt[:max_symbols]

    analyzer = PumpDumpLiveAnalyzer(bc)
    alerts: list[dict[str, Any]] = []
    band_lo, band_hi = PumpDumpLiveAnalyzer.BAND_15M

    for t in candidates:
        symbol = str(t.get("symbol", ""))
        if not symbol.endswith("USDT"):
            continue
        try:
            k15 = bc.get_klines(
                symbol=symbol, interval="15m",
                limit=PumpDumpLiveAnalyzer.KLINE_LIMIT,
            )
            # 🌟 v148 사장님 (2026-08-14): 5m도 진입 신호로 활용!
            k5 = bc.get_klines(
                symbol=symbol, interval="5m",
                limit=PumpDumpLiveAnalyzer.KLINE_LIMIT,
            )
            if not isinstance(k15, list) or not isinstance(k5, list):
                continue
            res = analyzer.analyze(symbol, klines_5m=k5, klines_15m=k15)

            # 🐻 v148a 사장님 (2026-08-14): 급등 후 하락 전환 = SHORT!
            # 5m + 15m 모두 검사 → 감지 시 = 우선순위 SHORT 신호!
            rev_15m = PumpDumpLiveAnalyzer.pump_reversal_signal(k15, "15m")
            rev_5m = PumpDumpLiveAnalyzer.pump_reversal_signal(k5, "5m")
            rev_best = None
            if rev_15m.get("detected") and rev_5m.get("detected"):
                # 둘 다 감지 = confidence 높은 것!
                rev_best = rev_15m if rev_15m.get("confidence", 0) >= rev_5m.get("confidence", 0) else rev_5m
            elif rev_15m.get("detected"):
                rev_best = rev_15m
            elif rev_5m.get("detected"):
                rev_best = rev_5m

            if rev_best:
                # 급등 후 하락 전환 = SHORT alert 별도 추가!
                alerts.append({
                    "symbol": symbol,
                    "side": "SHORT",
                    "type": "pump_reversal",
                    "grade": "A" if rev_best["confidence"] >= 0.75 else "B",
                    "window": None,
                    "change_pct": rev_best["from_high_pct"],
                    "confidence": rev_best["confidence"],
                    "verdict": (
                        f"🐻 {rev_best['tf']} 급등 후 하락 전환! "
                        f"(정점 +{rev_best['pump_pct']}% → 현재 {rev_best['from_high_pct']}%)"
                    ),
                    "reason": rev_best["reason"],
                    "signals": [rev_best["reason"]],
                    "tp_pct": rev_best["tp_pct"],
                    "sl_pct": rev_best["sl_pct"],
                    "expected_value_pct": None,
                    "expected_value_after_fee_pct": None,
                    "tp_first_rate": None,
                    "sample_n": None,
                    "price": float(t.get("lastPrice", 0) or 0),
                    "volume_24h": float(t.get("quoteVolume", 0) or 0),
                    "change_24h": float(t.get("priceChangePercent", 0) or 0),
                    "pump_pct": rev_best["pump_pct"],
                    "recent_high": rev_best["recent_high"],
                    "bars_since_peak": rev_best["bars_since_peak"],
                })
                continue  # pump_reversal 우선! 일반 감지 안 함!
        except Exception as e:
            logger.debug("[live_pump_dump] %s 분석 실패: %s", symbol, e)
            continue

        ev = res.get("event") or {}
        if not ev:
            # 🌟 v147i 사장님 지시: "결정은 내가 해"
            #   밴드 밖이라고 **목록에서 빼지 않습니다.** 10%+ 움직임이면 보여드리고,
            #   실측 근거가 없다는 사실만 함께 적어 사장님이 판단하시게 합니다.
            oob = PumpDumpLiveAnalyzer.out_of_band_15m(res.get("m15") or {})
            if oob is None:
                continue                  # 10% 미만 = 표시할 움직임 자체가 없음
            if oob < 0 and not include_dump:
                continue
            alerts.append({
                "symbol": symbol,
                "side": None,             # 추천 방향 없음 = 사장님이 고르십니다
                "type": "out_of_band_15m",
                "grade": "D",
                "window": (res.get("m15") or {}).get("window_of_biggest"),
                "change_pct": round(oob, 2),
                "confidence": 0.0,
                "verdict": f"15m {oob:+.1f}% — 실측 밴드({band_lo:g}~{band_hi:g}%) 밖",
                "reason": (
                    f"실측 플레이북이 다루는 구간이 아닙니다 "
                    f"(밴드 {band_lo:g}~{band_hi:g}%). 기대값·표본 근거가 없으니 "
                    f"진입하실 경우 사장님 판단으로만 하세요."
                ),
                "signals": res.get("signals") or [],
                "tp_pct": None, "sl_pct": None,
                "expected_value_pct": None, "expected_value_after_fee_pct": None,
                "tp_first_rate": None, "sample_n": None,
                "price": float(t.get("lastPrice", 0) or 0),
                "volume_24h": float(t.get("quoteVolume", 0) or 0),
                "change_24h": float(t.get("priceChangePercent", 0) or 0),
            })
            continue

        is_dump = ev.get("kind") == "DUMP"
        if is_dump and not include_dump:
            continue

        lv = res.get("levels") or {}
        alerts.append({
            "symbol": symbol,
            "side": res.get("side"),                    # 급락이면 None!
            "type": "pump_15m" if not is_dump else "dump_15m_avoid",
            "grade": res.get("grade"),
            "window": ev.get("window"),
            "change_pct": ev.get("change_pct"),
            "confidence": round(min(0.55 + (res.get("score") or 0) / 200, 0.9), 3),
            "verdict": res.get("verdict"),
            "reason": " | ".join((res.get("signals") or [])[:2]),
            "signals": res.get("signals") or [],
            "tp_pct": lv.get("tp_pct"),
            "sl_pct": lv.get("sl_pct"),
            "expected_value_pct": lv.get("expected_value_pct"),
            "expected_value_after_fee_pct": lv.get("expected_value_after_fee_pct"),
            "tp_first_rate": lv.get("tp_first_rate"),
            "sample_n": lv.get("sample_n"),
            "price": float(t.get("lastPrice", 0) or 0),
            "volume_24h": float(t.get("quoteVolume", 0) or 0),
            "change_24h": float(t.get("priceChangePercent", 0) or 0),
        })

    # 🌟 v153 사장님 (2026-08-16): 「85% 이상만 노출!」 필터!
    # 미달 심볼 = 학습용으로 로그만 기록 (chart_pattern_worker가 매 6시간 별도 학습!)
    total_before_filter = len(alerts)
    excluded_alerts = [a for a in alerts if (a.get("confidence") or 0) < min_confidence]
    alerts = [a for a in alerts if (a.get("confidence") or 0) >= min_confidence]

    if excluded_alerts:
        logger.info(
            "[live_pump_dump] %d건 filter (min_conf=%.2f) - 학습 자료 (chart_pattern_learning_team 매 6시간!)",
            len(excluded_alerts), min_confidence,
        )

    # 진입 가능(급등) 먼저, 그 다음 신뢰도 순
    alerts.sort(key=lambda a: (a["side"] is None, -(a.get("confidence") or 0)))

    result = {
        "alerts": alerts,
        "total": len(alerts),
        "excluded_low_confidence": len(excluded_alerts),
        "min_confidence": min_confidence,
        "band": {"low": band_lo, "high": band_hi},
        "scanned": len(candidates),
        "policy": (
            f"v153 — 5분·15분 두 시간대 모두 {band_lo:g}~{band_hi:g}% 급등락 감지! "
            f"**신뢰도 {min_confidence*100:.0f}%+ 만 표시!** (사장님 지시 2026-08-16) "
            f"미달 심볼 = 학습 자료로 매 6시간 자동 분석 (chart_pattern_learning_team!). "
            f"급등(추격 LONG) = 「추천」, 🐻 급등 후 하락 전환 = SHORT!"
        ),
    }
    # ⚡ Fix 399: 45초 공유 캐시에 담는다 (여러 화면이 같은 스캔을 중복으로 돌리지 않게).
    if _redis is not None:
        try:
            import json as _json
            _redis.setex(_cache_key, LIVE_SCAN_CACHE_TTL_SEC, _json.dumps(result, default=str))
        except Exception:
            pass
    return result
