"""📨 전략 인스턴스 줄 아래 「최근 텔레그램 · 진행」 + 그림자 가족 진행 (Fix 517 · 읽기 전용 · 주문 없음).

사장님 2026-12-07 「Fix 515 (급등 초입 LONG) 과 Fix 516 (진입 뒤 관리) 등 모든 전략이 진행되면 전략 인스턴스에
텔레그램에 전달할 내용과 진행되는 내용을 표시해줘 개별 인스턴스의 줄간을 늘려서라도 … 간략하게」.

  GET /strategy-activity?ids=1,2,3
    → notes: {인스턴스 id: [{at, title, line, ok}] 최근 3건(7일)} — notifications 표(텔레그램 보낸 기록) 그대로
      mgr:   급등 정점 관리 현황판(pumpmgr:board) 줄 — 화면이 실주문 인스턴스(가족 pumpflip)와 종목·방향으로 맞춘다
      shadow: 인스턴스가 없는 그림자 가족의 열린 가상 포지션 + 그 종목이 들어간 최근 그림자 알림 한 줄
      risk:  📊 Fix 518 포지션 위험 막대 — 유리 목표 vs 불리 한계 먼저 닿을 확률(거리 공식·장세 범위) + 추가·청산 가격 칸 + 차트 표시
"""
from __future__ import annotations

import json
import logging
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.deps import get_current_user_id, get_db

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/strategy-activity", tags=["strategy-activity"])

MAX_IDS = 300
NOTES_PER_ID = 2
NOTE_DAYS = 7
SHADOW_NOTE_HOURS = 72
LINE_MAX = 120

# 그림자 가족 이름 (pump_flip_trades.mode → 화면 이름). 추가 행(add/pyr/cut)은 1차 줄에 붙여 보여준다.
SHADOW_MODES = {
    "shadow": "급등 정점 4H", "shadow4x": "급등 정점 4H 완화", "shadow1h": "급등 정점 1H", "shadow1d": "급등 정점 일봉",
    "prepump": "급등 초입 LONG",
    "brk20": "일봉 돌파·추적손절 20일", "brk55": "일봉 돌파·추적손절 55일",      # Fix 596 · 익절선 없음(tp 0 → 화면 「없음」)
    "surge15": "극단 급등 따라가기 LONG 15분",      # Fix 606 · 비교용 칸(srg_*)은 건수가 많아 화면에 안 올린다
    "tf_s1": "LONG 뒤집기 · 일반 SHORT", "tf_l1": "LONG 뒤집기 · 뒤집은 LONG", "tf_s2": "LONG 뒤집기 · 극단 SHORT", "tf_s3": "LONG 뒤집기 · 초극단 SHORT",      # Fix 607
    "cs_sup": "차트 모양 LONG · 4시간 지지선에서 튐", "cs_tri": "차트 모양 LONG · 1시간 상승 삼각형 위로 깸",      # Fix 609 · 손절·익절 없음(0)
    "fc_s": "3·4번째 LONG · 실패 세기용 SHORT(돈 안 넣음)", "fc_l3": "3·4번째 LONG · SHORT 두 번 실패 뒤", "fc_l4": "3·4번째 LONG · SHORT 세 번 실패 뒤",      # Fix 610
    "ss_l1x": "1배·손절 없음 LONG · 급등 초입", "fc_l3n": "1배·손절 없음 LONG · 3번째", "fc_l4n": "1배·손절 없음 LONG · 4번째",      # Fix 611
    "ss_l1l": "1배 LONG 사다리 1,000~4,000 · 급등 초입", "fc_l3l": "1배 LONG 사다리 1,000~4,000 · 3번째", "fc_l4l": "1배 LONG 사다리 1,000~4,000 · 4번째",
    **{f"npk{k}": f"새 최고점 사다리 {k}단계 ({n:,} USDT)" for k, n in ((3, 1200), (4, 2400))},      # Fix 598 · 1·2단계는 백 개가 넘을 수 있어 화면에 안 올린다
    # Fix 543 확인 진입 (「바로」 비교용 00 갈래는 1차 줄과 겹쳐 화면에 안 올린다)
    "cfm4h03": "급등 정점 4H · 3% 확인", "cfm4h10": "급등 정점 4H · 10% 확인",
    "cfm4x03": "급등 정점 4H 완화 · 3% 확인", "cfm4x10": "급등 정점 4H 완화 · 10% 확인",
    "cfm4hi4": "급등 정점 4H · 지표 합의", "cfm4xi4": "급등 정점 4H 완화 · 지표 합의",
    "cfm4hs6": "급등 정점 4H · 지표 합의 1배·손절 60%", "cfm4xs6": "급등 정점 4H 완화 · 지표 합의 1배·손절 60%",
    "cfm4hn1": "급등 정점 4H · 지표 합의 1배·손절 없음", "cfm4xn1": "급등 정점 4H 완화 · 지표 합의 1배·손절 없음",
    "cfm4hg1": "급등 정점 4H · 지표 8개 약세 1배·10% 전량", "cfm4xg1": "급등 정점 4H 완화 · 지표 8개 약세 1배",
    "cfm4hg2": "급등 정점 4H · 1번 방식 2배·확장 (실주문 신호)", "cfm4xg2": "급등 정점 4H 완화 · 1번 방식 2배·확장",
    "cfm4hg3": "급등 정점 4H · 1번 방식 1배·확장", "cfm4xg3": "급등 정점 4H 완화 · 1번 방식 1배·확장",
    "cfm4hh2": "급등 정점 4H · 3번 방식 2배·확장 (실주문 신호)", "cfm4xh2": "급등 정점 4H 완화 · 3번 방식 2배·확장",
    "cfm4hh3": "급등 정점 4H · 3번 방식 1배·확장", "cfm4xh3": "급등 정점 4H 완화 · 3번 방식 1배·확장",
    # Fix 549 손절 뒤 재진입 (부모 갈래 4 × 시도 1~3)
    **{f"{m}{n}": f"급등 정점 {t} 손절 뒤 재진입 {n}번째" for m, t in (("rt4hg", "1번"), ("rt4h0", "1번 예전 방식"), ("rt4xg", "완화 1번"), ("rt4x0", "완화 예전 방식"))
       for n in (1, 2, 3)},
}
# Fix 521: 가족마다 자기 알림 제목만 붙인다 (예전엔 종목만 맞으면 다른 가족 알림 — 급등 정점 SHORT 줄에 급등 초입 LONG 알림이 붙었다)
NOTE_KEYS = {
    "shadow": ("급등 정점 SHORT", "급등 정점 포지션 관리"), "shadow4x": ("급등 정점 4hx", "급등 정점 포지션 관리"),
    "shadow1h": ("급등 정점 1h",), "shadow1d": ("급등 정점 1d",), "prepump": ("급등 초입",),
    "brk20": ("일봉 돌파",), "brk55": ("일봉 돌파",),
    "surge15": ("극단 급등 따라가기",),
    **{m: ("LONG 뒤집기",) for m in ("tf_s1", "tf_l1", "tf_s2", "tf_s3")},
    "cs_sup": ("차트 모양 LONG",), "cs_tri": ("차트 모양 LONG",),
    **{m: ("3·4번째 LONG",) for m in ("fc_s", "fc_l3", "fc_l4")},
    **{m: ("손절 없음 LONG",) for m in ("ss_l1x", "fc_l3n", "fc_l4n", "ss_l1l", "fc_l3l", "fc_l4l")},
    **{f"npk{k}": ("새 최고점 사다리",) for k in (3, 4)},
    **{m: ("급등 정점 확인 진입",) for m in ("cfm4h03", "cfm4h10", "cfm4x03", "cfm4x10", "cfm4hi4", "cfm4xi4", "cfm4hs6", "cfm4xs6", "cfm4hn1", "cfm4xn1", "cfm4hg1", "cfm4xg1",
                                             "cfm4hg2", "cfm4xg2", "cfm4hg3", "cfm4xg3", "cfm4hh2", "cfm4xh2", "cfm4hh3", "cfm4xh3")},
    **{f"{m}{n}": ("급등 정점 손절 뒤 재진입",) for m in ("rt4hg", "rt4h0", "rt4xg", "rt4x0") for n in (1, 2, 3)},
}
CHILD_MODES = {"add4h": ("shadow", "불리 추가"), "add4x": ("shadow4x", "불리 추가"),
               "pyr4h": ("shadow", "유리 추가"), "pyr4x": ("shadow4x", "유리 추가")}


def parse_ids(raw: str | None) -> list[int]:
    """"1,2,x,3" → [1, 2, 3] (숫자 아님·음수 버림 · 중복 제거 · 최대 MAX_IDS)."""
    out: list[int] = []
    for p in str(raw or "").split(","):
        p = p.strip()
        if p.isdigit() and int(p) > 0 and int(p) not in out:
            out.append(int(p))
        if len(out) >= MAX_IDS:
            break
    return out


def note_line(body: str | None, limit: int = LINE_MAX) -> str:
    """알림 본문 → 화면용 한 줄 (빈 줄·발송 오류 꼬리 빼고 첫 두 줄을 « · » 로 이음, 길면 자름)."""
    text = str(body or "").split("[send_error", 1)[0]
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    s = " · ".join(lines[:2])
    return s if len(s) <= limit else s[: limit - 1] + "…"


def symbol_line(body: str | None, symbol: str, limit: int = LINE_MAX) -> str | None:
    """그림자 알림(여러 종목 묶음)에서 그 종목이 들어간 첫 줄만."""
    for ln in str(body or "").split("[send_error", 1)[0].splitlines():
        if symbol and symbol in ln:
            s = ln.strip()
            return s if len(s) <= limit else s[: limit - 1] + "…"
    return None


def _iso(dt) -> str | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.isoformat()


def _f(x):
    return None if x is None else float(x)


def group_notes(rows, per_id: int = NOTES_PER_ID) -> dict[int, list[dict]]:
    """(id, title, body, created_at, status) 최신순 → id 별 최근 per_id 건."""
    out: dict[int, list[dict]] = {}
    for sid, title, body, at, status in rows:
        lst = out.setdefault(int(sid), [])
        if len(lst) < per_id:
            lst.append({"at": _iso(at), "title": note_line(title, 80), "line": note_line(body), "ok": status == "SENT"})
    return out


def _redis_json(r, key):
    try:
        v = r.get(key)
        return json.loads(v) if v else None
    except Exception:  # noqa: BLE001 — 화면이 죽지 않게
        return None


@router.get("")
def strategy_activity(ids: str | None = Query(None), db: Session = Depends(get_db),
                      user_id: int = Depends(get_current_user_id)) -> dict:
    from app.models.notification import Notification
    from app.models.pump_flip_trade import PumpFlipTrade
    from app.models.strategy_instance import StrategyInstance

    res: dict = {"notes": {}, "mgr": [], "shadow": [], "risk": {}, "at": datetime.now(timezone.utc).isoformat()}
    want = parse_ids(ids)
    if want:
        own = [i for (i,) in db.execute(select(StrategyInstance.id).where(
            StrategyInstance.id.in_(want), StrategyInstance.user_id == user_id)).all()]
        if own:
            since = datetime.now(timezone.utc) - timedelta(days=NOTE_DAYS)
            # 인스턴스마다 최근 NOTES_PER_ID 건 (한 인스턴스 알림이 많아도 다른 인스턴스 줄이 비지 않게 · pair 검토)
            rn = func.row_number().over(partition_by=Notification.strategy_instance_id,
                                        order_by=(Notification.created_at.desc(), Notification.id.desc())).label("rn")
            sub = (select(Notification.strategy_instance_id.label("sid"), Notification.title, Notification.body,
                          Notification.created_at, Notification.send_status, rn)
                   .where(Notification.strategy_instance_id.in_(own), Notification.created_at >= since).subquery())
            rows = db.execute(select(sub.c.sid, sub.c.title, sub.c.body, sub.c.created_at, sub.c.send_status)
                              .where(sub.c.rn <= NOTES_PER_ID).order_by(sub.c.created_at.desc())).all()
            res["notes"] = {str(k): v for k, v in group_notes(rows).items()}
            try:
                res["risk"] = position_risks(db, own)
            except Exception as e:  # noqa: BLE001 — 막대가 실패해도 알림 줄은 보인다
                logger.warning("[strategy-activity] 위험 막대 실패: %s", type(e).__name__)

    r = None
    try:
        from app.core.redis_client import get_redis_client
        r = get_redis_client()
    except Exception:  # noqa: BLE001
        r = None
    board = _redis_json(r, "pumpmgr:board") if r is not None else None
    board = board if isinstance(board, dict) else {}                         # 깨진 값이면 빈 현황판 (pair 검토)
    rows_raw = board.get("rows")
    mgr_rows = [x for x in rows_raw if isinstance(x, dict)] if isinstance(rows_raw, list) else []
    res["mgr"] = [x for x in mgr_rows if x.get("mode") == "shadow"]          # 실주문과 같은 4H 판정 줄만 인스턴스에 붙인다

    # 그림자 가족 — 열린 가상 포지션 (인스턴스 없음)
    opens = db.execute(select(PumpFlipTrade).where(PumpFlipTrade.status == "OPEN",
                                                   PumpFlipTrade.mode.in_(list(SHADOW_MODES) + list(CHILD_MODES)))
                       .order_by(PumpFlipTrade.opened_at.desc())).scalars().all()   # 열린 가상 포지션 전부(수십 건) — 잘라서 빠지지 않게
    kids: dict[tuple, list[str]] = {}
    for t in opens:
        if t.mode in CHILD_MODES:
            base_mode, name = CHILD_MODES[t.mode]
            kids.setdefault((base_mode, t.symbol, t.side, int(t.signal_ts)), []).append(f"{name} {float(t.entry_price):.6g}")
    mgr_by = {(x.get("mode"), x.get("sym"), x.get("side")): x for x in mgr_rows}
    since = datetime.now(timezone.utc) - timedelta(hours=SHADOW_NOTE_HOURS)
    sys_notes = db.execute(select(Notification.title, Notification.body, Notification.created_at)
                           .where(Notification.strategy_instance_id.is_(None), Notification.created_at >= since,
                                  Notification.title.like("%그림자%"))
                           .order_by(Notification.created_at.desc()).limit(300)).all()
    for t in opens:
        if t.mode not in SHADOW_MODES:
            continue
        item = {"fam": SHADOW_MODES[t.mode], "mode": t.mode, "symbol": t.symbol, "side": t.side,
                "entry": _f(t.entry_price), "sl": _f(t.sl_price) or None, "tp": _f(t.tp_price) or None, "opened_at": _iso(t.opened_at),
                "kids": kids.get((t.mode, t.symbol, t.side, int(t.signal_ts)), []),
                "mgr": mgr_by.get((t.mode, t.symbol, t.side)), "note": None}
        keys = NOTE_KEYS.get(t.mode, ())
        for title, body, at in sys_notes:
            if not any(k in (title or "") for k in keys):
                continue
            ln = symbol_line(body, t.symbol)
            if ln:
                item["note"] = {"at": _iso(at), "title": note_line(title, 80), "line": ln}
                break
        res["shadow"].append(item)
    return res


CHART_TTL = 900            # 차트 표시 캐시 15분 (1H 봉 마감보다 촘촘할 필요 없음)
CHART_MAX_FETCH = 12       # 한 번 조회에 새로 받는 종목 수 상한 (IP 무게 보호)


def _chart(r, sym: str, budget: list[int]) -> dict | None:
    """종목 차트 표시 — Redis 15분 캐시, 없으면 공개 1H klines 720개(무게 5) · IP 차단 중이면 안 받음."""
    from app.services import position_risk as PR
    key = f"posrisk:chart2:{sym}"                               # Fix 524: 추세 칸이 든 새 캐시 (옛 키는 15분 뒤 사라짐)
    if r is not None:
        v = _redis_json(r, key)
        if isinstance(v, dict):
            return v
    if budget[0] <= 0:
        return None
    try:
        import app.integrations.binance.client as C
        if C.get_ip_ban_remaining_sec() > 0:
            return None
        budget[0] -= 1
        now = int(datetime.now(timezone.utc).timestamp() * 1000)
        raw = C.BinanceClient(api_key="", api_secret="", is_testnet=False).get_klines(symbol=sym, interval="1h", limit=721)
        rows = []
        for x in raw or []:
            t = int(x[0])
            if t + PR.H1 <= now:
                rows.append({"t": t, "o": float(x[1]), "h": float(x[2]), "l": float(x[3]), "c": float(x[4]), "qv": float(x[7])})
        out = PR.chart_flags(rows)
        if out is None and rows:                                  # 봉이 모자라 지표는 못 내도 현재가 대체값은 남긴다 (pair 검토)
            out = {"bull": [], "bear": [], "chg24": None, "chg7d": None, "t": rows[-1]["t"] + PR.H1, "c": rows[-1]["c"]}
        if out is not None:
            out["trend"] = _trend_bits(C, sym, rows, now)       # 📈 Fix 524 추세 5칸(LONG 기준) — 실패해도 차트는 그대로
        if out is not None and r is not None:
            r.setex(key, CHART_TTL, json.dumps(out))
        return out
    except Exception:  # noqa: BLE001 — 표시용
        return None


def _trend_bits(C, sym: str, rows: list[dict], now: int) -> list[int] | None:
    """📈 Fix 524 — 1H 봉(30일)으로 UTC 4H 마감 종가 · 공개 일봉 100개(무게 2)로 일봉 마감 종가 → trend_odds.state_bits (LONG 기준)."""
    from app.services import position_risk as PR
    from app.services import trend_odds as TO
    try:
        if len(rows) < 169:
            return None
        g4: dict[int, list[dict]] = {}
        for x in rows:
            g4.setdefault(x["t"] // PR.H4, []).append(x)
        c4 = [v[-1]["c"] for k, v in sorted(g4.items()) if len(v) == 4]
        raw = C.BinanceClient(api_key="", api_secret="", is_testnet=False).get_klines(symbol=sym, interval="1d", limit=100)
        cd = [float(x[4]) for x in raw or [] if int(x[0]) + PR.D1 <= now]
        st = TO.state_bits(rows[-1]["c"], c4, cd, rows[-169]["c"], "LONG")
        return list(st) if st else None
    except Exception:  # noqa: BLE001 — 표시용
        return None


def trend_view(side: str, chart: dict | None, v: dict) -> dict | None:
    """📈 Fix 524 — 위험 막대(가장 가까운 유리 목표 vs 불리 한계)와 추가 계산 줄마다(본전 vs 청산) 30일 안 결과 (표시 전용)."""
    from app.services import trend_odds as TO
    bits = (chart or {}).get("trend")
    if not isinstance(bits, list) or len(bits) != 5:
        return None
    side = (side or "").upper()
    st = tuple(int(b) for b in bits) if side == "LONG" else tuple(1 - int(b) for b in bits)
    R = v.get("risk") or {}
    bar = TO.odds(side, st, R["fav"]["dist"], R["adv"]["dist"]) if R.get("fav") and R.get("adv") else None
    for x in v.get("scen") or []:
        x["t30"] = scen_odds(side, st, x)
    return {"state": TO.describe(side, st), "bar": bar}


def scen_odds(side: str, st: tuple, x: dict) -> dict | None:
    from app.services import trend_odds as TO
    be, liq = x.get("be_pct"), x.get("liq_pct")
    if be is None or liq is None:
        return None
    sgn = 1 if side == "LONG" else -1
    if be * sgn <= 0:                                   # 이미 본전 위(유리 쪽) — 먼저 닿을 거리가 없다
        return None
    o = TO.odds(side, st, abs(be), abs(liq))
    if o is None:
        return None
    o["win"] = _win(o)
    tp = x.get("tp1_pct")                               # 📈 Fix 525 — TP1(수익 실현)까지 vs 청산, 같은 추세 30일
    t = TO.odds(side, st, abs(tp), abs(liq)) if tp is not None and tp * sgn > 0 else None
    o["tp1"] = None if t is None else {"fav": t["fav"], "adv": t["adv"], "und": t["und"], "win": _win(t), "clamped": t["clamped"]}
    return o


def _win(o: dict) -> float | None:
    """결판 난 것 중 유리 쪽 비율 (둘 다 안 닿은 30일 미정은 빼고)."""
    d = (o.get("fav") or 0) + (o.get("adv") or 0)
    return round(o["fav"] / d * 100, 1) if d > 0 else None


def position_risks(db: Session, ids: list[int]) -> dict:
    """보유 중인 인스턴스마다 위험 막대 자료 (읽기 전용 · 계산은 services.position_view 와 알림 워커가 공유)."""
    from app.services import position_risk as PR
    from app.services import position_view as PV
    from app.services.mark_price_cache import get_mark_prices_bulk
    r = None
    try:
        from app.core.redis_client import get_redis_client
        r = get_redis_client()
    except Exception:  # noqa: BLE001
        r = None
    items = PV.held(db, ids, r)
    if not items:
        return {}
    try:
        marks = {k.upper(): float(v) for k, v in get_mark_prices_bulk([it["s"].symbol for it in items]).items()}
    except Exception:  # noqa: BLE001
        marks = {}
    budget = [CHART_MAX_FETCH]
    amounts = PR.parse_amounts(_setting_str(db, "posrisk_add_amounts"))
    out: dict = {}
    for it in items:
        s = it["s"]
        chart = _chart(r, s.symbol, budget)
        px = marks.get(s.symbol.upper()) or (chart or {}).get("c")          # 표시가 없으면 마지막 1H 종가
        v = PV.view(it, px, amounts) if px else None
        if v is None:
            continue
        v.update({"chart": chart, "px_src": "mark" if marks.get(s.symbol.upper()) else "1h",
                  "force_sl_off": s.force_sl_enabled_override is False})
        try:
            v["trend"] = trend_view(s.side, chart, v)
        except Exception:  # noqa: BLE001 — 표시용
            v["trend"] = None
        out[str(s.id)] = v
    return out


def _setting_str(db: Session, key: str) -> str | None:
    try:
        from app.services.system_settings_service import SystemSettingsService
        v = SystemSettingsService(db).get(key)
        return None if v in (None, "") else str(v)
    except Exception:  # noqa: BLE001
        return None


@router.get("/scenario")
def add_scenario_api(id: int = Query(..., gt=0), add: float = Query(..., ge=0, le=1_000_000), db: Session = Depends(get_db),
                     user_id: int = Depends(get_current_user_id)) -> dict:
    """➕ Fix 519 추가 계산기 — 사장님이 넣은 금액으로 계산 (읽기 전용 · 주문 없음)."""
    from app.services import position_risk as PR
    from app.models.strategy_instance import StrategyInstance
    s = db.execute(select(StrategyInstance).where(StrategyInstance.id == id, StrategyInstance.user_id == user_id)).scalars().first()
    if s is None or not s.current_position_qty or not s.avg_entry_price:
        return {"ok": False, "why": "보유 중인 본인 인스턴스가 아님"}
    px = None
    try:
        from app.services.mark_price_cache import get_mark_prices_bulk
        px = float(get_mark_prices_bulk([s.symbol]).get(s.symbol.upper()) or 0) or None
    except Exception:  # noqa: BLE001
        px = None
    if px is None:
        r = None
        try:
            from app.core.redis_client import get_redis_client
            r = get_redis_client()
        except Exception:  # noqa: BLE001
            r = None
        px = ((_chart(r, s.symbol, [1]) or {}).get("c")) if r is not None else None
    if not px:
        return {"ok": False, "why": "현재가 없음"}
    sc = PR.add_scenario(s.side, px, float(s.avg_entry_price), abs(float(s.current_position_qty)),
                         float(s.liquidation_price) if s.liquidation_price else None, s.leverage, float(add),
                         float(s.tp1_pct_override) if s.tp1_pct_override is not None else None)
    if sc is not None:                                  # 📈 Fix 524 — 직접 입력 줄도 추세 반영 30일
        try:
            r2 = None
            from app.core.redis_client import get_redis_client
            r2 = get_redis_client()
            bits = ((_chart(r2, s.symbol, [1]) or {}).get("trend"))
            if isinstance(bits, list) and len(bits) == 5:
                st = tuple(int(b) for b in bits) if s.side == "LONG" else tuple(1 - int(b) for b in bits)
                sc["t30"] = scen_odds(s.side, st, sc)
        except Exception:  # noqa: BLE001
            pass
    return {"ok": sc is not None, "px": px, "scen": sc, "why": None if sc else "청산가·증거금 정보 부족"}
