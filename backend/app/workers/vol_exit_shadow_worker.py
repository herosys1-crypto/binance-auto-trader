"""📉 거래량 역방향 봉 청산 그림자 기록 (Fix 527 · 기록·알림 전용 · 주문·청산·DB 쓰기 없음).

사장님 2026-12-08 「포지션 진입후에도 실시간 차트분석으로 … 손실이 방향으로 진행되면 관리가 가능한건지?」 →
「과거 데이터 재생부터」·「빠른 신호로 재생도」·「거래량 신호 그림자 기록으로 진행해줘」.

사전 재생(scripts/entry_condition_study/pump_fast_exit_study_2026_12_08.py, 517종목 180일): 1시간봉 빠른 신호 6종 중
「진입 뒤 TP1 전 · 손실 중 · 거래량 ≥ 직전 20봉 평균 × 3 · 불리 몸통 ≥ 2%」 만 4hx SHORT 4건 모두 손절 회피(+56.6) — 표본 4라 근거 부족(D-177).
→ 실주문은 그대로. 급등 정점 그림자 행(shadow·shadow4x)과 실주문 인스턴스(pumpflip·pumpflip4hx)에서 이 신호가 켜질 때마다 기록하고,
   거래가 끝나면 「그 봉 종가에 끝냈다면 vs 실제」를 알린다.

매시 :04 — ① 대상마다 공개 1시간봉(마감만) 이어 보기 → 첫 신호면 추적 + 알림 ② 끝난 대상은 결과 알림 → volexit:done(300)
설정 volexit_mode on/off(기본 on) · volexit_mult 3 · volexit_body_pct 2 · volexit_loss_roi 0 — 재생 값 그대로, Claude가 정함.
"""
from __future__ import annotations

import json
import logging
import math
from datetime import datetime, timedelta, timezone

from app.core.database import SessionLocal

logger = logging.getLogger(__name__)

H1 = 3_600_000
TRK_TTL = 120 * 86_400
ST_TTL = 130 * 86_400
EXPIRE_MS = 120 * 86_400_000
DONE_KEEP = 300
LOOKBACK = 20
SHADOW_MODES = {"shadow": "4H", "shadow4x": "4hx"}
LIVE_SIGNALS = {"pumpflip": "4H 실주문", "pumpflip4hx": "4hx 실주문"}
SHADOW_LEV = 2
TP1_ROI = 25.0                   # 그림자 행 기준 TP1(pump_flip_live.TP_START_ROI 기본과 같음) · 실주문 인스턴스는 자기 tp1_pct_override 를 쓴다(Fix 538)
KLINE_LIMIT = 1000


# ── 설정 ────────────────────────────────────────────────────────────────
def _num(raw, default: float, lo: float, hi: float) -> float:
    try:
        f = float(raw)
    except (TypeError, ValueError):
        return default
    return f if math.isfinite(f) and lo <= f <= hi else default


def cfg_from(get) -> dict:
    """get(key, default)->str. 범위 밖·이상값 = 기본."""
    return {"mult": _num(get("volexit_mult", "3"), 3.0, 1.5, 10.0),
            "body_pct": _num(get("volexit_body_pct", "2"), 2.0, 0.5, 20.0),
            "loss_roi": _num(get("volexit_loss_roi", "0"), 0.0, 0.0, 50.0)}


# ── 순수 함수 ────────────────────────────────────────────────────────────
def roi(px: float, entry: float, side: str, lev: float) -> float:
    return (px - entry) / entry * (1 if side == "LONG" else -1) * 100 * lev


def vol_signal(bars: list[dict], q: int, side: str, mult: float, body_pct: float) -> dict | None:
    """q 봉 거래량 ≥ mult × 직전 20봉 평균 이고 불리 방향 몸통 ≥ body_pct% → 신호."""
    if q < LOOKBACK or q >= len(bars):
        return None
    avg = sum(b["v"] for b in bars[q - LOOKBACK:q]) / LOOKBACK
    b = bars[q]
    if not avg > 0 or b["o"] <= 0:
        return None
    body = ((b["c"] - b["o"]) if side == "SHORT" else (b["o"] - b["c"])) / b["o"]
    vm = b["v"] / avg
    if vm >= mult and body >= body_pct / 100:
        return {"t": b["t"], "c": b["c"], "vmult": round(vm, 2), "body": round(body * 100, 2)}
    return None


def tp1_price(entry: float, side: str, lev: float, tp1_roi: float = TP1_ROI) -> float:
    m = tp1_roi / lev / 100
    return entry * (1 + m) if side == "LONG" else entry * (1 - m)


def tp1_reached(bars: list[dict], entry: float, side: str, lev: float, tp1_roi: float = TP1_ROI) -> bool:
    tp = tp1_price(entry, side, lev, tp1_roi)
    return any((b["h"] >= tp) if side == "LONG" else (b["l"] <= tp) for b in bars)


def scan(bars: list[dict], entry_ts: int, entry: float, side: str, lev: float, cfg: dict,
         tp1_done: bool = False, after_t: int | None = None, tp1_roi: float = TP1_ROI) -> dict:
    """after_t 뒤 진입 뒤 봉을 시간순으로 → {"sig": 첫 신호|None, "tp1": TP1 닿음, "last_t": 본 마지막 봉}.
    TP1 판정은 진입 봉부터(그 봉 포함, 신호보다 먼저 — 같은 봉이면 신호 없음) · 신호는 진입 뒤 두 번째 봉(t ≥ entry_ts + 1h)부터."""
    tp1 = bool(tp1_done)
    last_t = after_t
    tp = tp1_price(entry, side, lev, tp1_roi)
    for q, b in enumerate(bars):
        if b["t"] < entry_ts or (after_t is not None and b["t"] <= after_t):
            continue
        last_t = b["t"]
        if tp1:
            break
        if (b["h"] >= tp) if side == "LONG" else (b["l"] <= tp):
            tp1 = True
            break
        if b["t"] < entry_ts + H1:
            continue
        if roi(b["c"], entry, side, lev) <= -cfg["loss_roi"]:
            s = vol_signal(bars, q, side, cfg["mult"], cfg["body_pct"])
            if s:
                s["roi"] = round(roi(b["c"], entry, side, lev), 2)
                return {"sig": s, "tp1": False, "last_t": b["t"]}
    return {"sig": None, "tp1": tp1, "last_t": last_t}


def outcome_shadow(trk: dict, exit_price: float) -> dict:
    """신호 종가에 끝냈다면 vs 실제 청산가 — 가격 이동 %(방향 반영)·ROI 차(레버). 차 > 0 = 신호에서 끝낸 쪽이 나음."""
    sg = 1 if trk["side"] == "LONG" else -1
    e = trk["entry"]
    m_sig = (trk["px_sig"] - e) / e * sg * 100
    m_act = (exit_price - e) / e * sg * 100
    lev = trk.get("lev") or SHADOW_LEV
    return {"move_sig": round(m_sig, 2), "move_act": round(m_act, 2), "roi_diff": round((m_sig - m_act) * lev, 2)}


def outcome_live(trk: dict, final_realized: float) -> dict:
    """가정 = 신호 때 실현 + 신호 때 수량 × (신호 종가 − 평단) × 방향 · 실제 = 최종 실현 · 차 > 0 = 신호에서 끝낸 쪽이 나음 (수수료 제외 근사)."""
    sg = 1 if trk["side"] == "LONG" else -1
    hyp = trk["realized_sig"] + abs(trk["qty"]) * (trk["px_sig"] - trk["avg"]) * sg
    return {"hyp": round(hyp, 2), "act": round(final_realized, 2), "diff": round(hyp - final_realized, 2)}


# ── 워커 ─────────────────────────────────────────────────────────────────
def _ms(dt) -> int:
    return int((dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)).timestamp() * 1000)


def _kst(ms: int) -> str:
    return datetime.fromtimestamp(ms / 1000, timezone(timedelta(hours=9))).strftime("%m/%d %H:%M")


def _bars(bc, sym: str, start: int, now: int) -> list[dict]:
    raw = bc.get_klines(symbol=sym, interval="1h", limit=KLINE_LIMIT, start_time=start)
    return [{"t": int(x[0]), "o": float(x[1]), "h": float(x[2]), "l": float(x[3]), "c": float(x[4]), "v": float(x[5])}
            for x in raw or [] if int(x[0]) + H1 <= now and int(x[0]) >= start]


def _send(db, title: str, body: str) -> bool:
    try:
        from app.services.notification_service import NotificationService
        n = NotificationService(db).send_system_alert(title=title, body=body)
        return getattr(n, "send_status", "SENT") == "SENT"
    except Exception as e:  # noqa: BLE001
        logger.warning("[volexit] 텔레그램 실패: %s", type(e).__name__)
        return False


def _sig_body(trk: dict) -> str:
    return (f"{trk['sym']} {trk['side']} · {trk['fam']} #{trk['id']}\n"
            f"   진입 {trk['entry']:.6g} → 신호 봉 종가 {trk['px_sig']:.6g} ({_kst(trk['t_sig'])} KST 봉) · ROI {trk['roi_sig']:+.1f}%\n"
            f"   거래량 직전 20봉 평균 × {trk['vmult']:g} · 불리 몸통 {trk['body']:+.1f}%\n"
            "※ 실주문·그림자 청산은 그대로 — 끝나면 「이 봉 종가에 끝냈다면」과 비교해 알립니다")


def _done_body(trk: dict) -> str:
    o = trk["out"]
    head = f"{trk['sym']} {trk['side']} · {trk['fam']} #{trk['id']} · 신호 {_kst(trk['t_sig'])} KST 종가 {trk['px_sig']:.6g}"
    if trk.get("exp"):
        return head + "\n   120일 지나 비교 없이 닫음"
    if trk["src"] == "s":
        better = "신호에서 끝낸 쪽이 나음" if o["roi_diff"] > 0 else "그대로 둔 쪽이 나음"
        return (head + f"\n   실제 {trk.get('exit_reason') or ''} {trk['exit']:.6g} (가격 {o['move_act']:+.1f}%) vs 신호 종가 (가격 {o['move_sig']:+.1f}%)"
                f"\n   ROI 차 {o['roi_diff']:+.1f}%p → {better}")
    better = "신호에서 끝낸 쪽이 나음" if o["diff"] > 0 else "그대로 둔 쪽이 나음"
    return (head + f"\n   실제 실현 {o['act']:+,.2f} vs 신호 때 끝냈다면 {o['hyp']:+,.2f} USDT → 차 {o['diff']:+,.2f} ({better})"
            "\n   ※ 신호 뒤 추가 진입·수수료는 반영 안 한 근사")


def _targets(db) -> list[dict]:
    from sqlalchemy import select
    from app.core.strategy_status import ACTIVE_LIKE
    from app.models.pump_flip_trade import PumpFlipTrade as PT
    from app.models.strategy_instance import StrategyInstance as SI
    out: list[dict] = []
    for t in db.execute(select(PT).where(PT.status == "OPEN", PT.mode.in_(tuple(SHADOW_MODES)))).scalars():
        if t.side in ("LONG", "SHORT") and t.entry_price and float(t.entry_price) > 0:
            out.append({"src": "s", "id": t.id, "sym": t.symbol, "side": t.side, "fam": f"그림자 {SHADOW_MODES[t.mode]}",
                        "entry": float(t.entry_price), "entry_ts": int(t.entry_ts), "lev": SHADOW_LEV, "tp1_done": False})
    for s in db.execute(select(SI).where(SI.entry_signal.in_(tuple(LIVE_SIGNALS)), SI.status.in_(tuple(ACTIVE_LIKE)))).scalars():
        qty, avg = float(s.current_position_qty or 0), float(s.avg_entry_price or 0)
        ts = s.started_at or s.created_at
        if s.side not in ("LONG", "SHORT") or qty == 0 or avg <= 0 or ts is None:
            continue
        real = float(s.realized_pnl or 0)
        # Fix 538: 「TP1 전」 창은 그 인스턴스의 TP1 로 (관제실에서 pumpflip_tp1_roi 를 바꾸면 새 인스턴스 TP1 이 달라진다)
        try:
            _t1 = float(s.tp1_pct_override) if s.tp1_pct_override is not None else TP1_ROI
        except (TypeError, ValueError):
            _t1 = TP1_ROI
        out.append({"tp1_roi": _t1 if _t1 > 0 and math.isfinite(_t1) else TP1_ROI,"src": "l", "id": s.id, "sym": s.symbol, "side": s.side, "fam": LIVE_SIGNALS[s.entry_signal],
                    "entry": avg, "entry_ts": _ms(ts) // H1 * H1 + H1, "lev": max(1, int(s.leverage or 1)),
                    "tp1_done": real > 0 or s.peak_pnl_pct_after_first_tp is not None, "qty": qty, "avg": avg, "realized": real})
    return out


def run_volexit_once() -> dict:
    from app.workers import pump_flip_worker as W
    stat: dict = {"targets": 0, "new": 0, "open": 0, "done": 0, "skipped": None}
    with SessionLocal() as db:
        if W._setting(db, "volexit_mode", "on").strip().lower() != "on":
            stat["skipped"] = "off"
            return stat
        try:
            from app.core.redis_client import get_redis_client
            r = get_redis_client()
        except Exception:  # noqa: BLE001
            stat["skipped"] = "no_redis"
            return stat
        import app.integrations.binance.client as C
        if C.get_ip_ban_remaining_sec() > 0:
            stat["skipped"] = "ip_ban"
            return stat
        cfg = cfg_from(lambda k, d: W._setting(db, k, d))
        now = W._now_ms()
        bc = C.BinanceClient(api_key="", api_secret="", is_testnet=False)          # 공개 시세만 — 키 없음

        # ① 대상 이어 보기 → 첫 신호면 추적
        try:
            targets = _targets(db)
        except Exception as e:  # noqa: BLE001
            logger.warning("[volexit] 대상 조회 실패: %s", type(e).__name__)
            targets = []
        stat["targets"] = len(targets)
        for tg in targets:
            key = f"{tg['src']}:{tg['id']}"
            if r.get(f"volexit:trk:{key}") is not None:
                continue
            if C.get_ip_ban_remaining_sec() > 0:
                stat["skipped"] = "ip_ban_mid"
                break
            try:
                st = json.loads(r.get(f"volexit:st:{key}") or "null") or {}
                if st.get("tp1"):
                    continue
                last_t = st.get("last_t")
                start = (last_t - LOOKBACK * H1) if last_t else (tg["entry_ts"] - (LOOKBACK + 1) * H1)
                bars = _bars(bc, tg["sym"], start, now)
                res = scan(bars, tg["entry_ts"], tg["entry"], tg["side"], tg["lev"], cfg, tg["tp1_done"], last_t,
                           tg.get("tp1_roi", TP1_ROI))
                r.setex(f"volexit:st:{key}", ST_TTL, json.dumps({"last_t": res["last_t"], "tp1": res["tp1"]}))
                s = res["sig"]
                if not s:
                    continue
                trk = {"src": tg["src"], "id": tg["id"], "sym": tg["sym"], "side": tg["side"], "fam": tg["fam"], "entry": tg["entry"],
                       "lev": tg["lev"], "t_sig": s["t"], "px_sig": s["c"], "roi_sig": s["roi"], "vmult": s["vmult"], "body": s["body"],
                       "at": now, "notified": False}
                if tg["src"] == "l":
                    trk.update(qty=tg["qty"], avg=tg["avg"], realized_sig=tg["realized"])
                r.setex(f"volexit:trk:{key}", TRK_TTL, json.dumps(trk))
                r.sadd("volexit:open", key)
                stat["new"] += 1
            except Exception as e:  # noqa: BLE001 — 한 대상 실패는 다른 대상을 막지 않는다
                logger.warning("[volexit] %s 건너뜀: %s", key, type(e).__name__)

        # ② 열린 추적: 신호 알림(못 보낸 것 재발송) · 끝난 거래 결과
        from app.core.strategy_status import ACTIVE_LIKE
        from app.models.pump_flip_trade import PumpFlipTrade as PT
        from app.models.strategy_instance import StrategyInstance as SI
        for key in sorted(r.smembers("volexit:open") or set()):
            key = key.decode() if isinstance(key, bytes) else str(key)
            raw = r.get(f"volexit:trk:{key}")
            if raw is None:
                r.srem("volexit:open", key)
                continue
            try:
                trk = json.loads(raw)
                if not trk.get("notified"):
                    if _send(db, "📉 거래량 역방향 봉 (그림자 · 주문 없음)", _sig_body(trk)):
                        trk["notified"] = True
                        r.setex(f"volexit:trk:{key}", TRK_TTL, json.dumps(trk))
                stat["open"] += 1
                closed = False
                if trk["src"] == "s":
                    row = db.get(PT, trk["id"])
                    if row is None:
                        r.srem("volexit:open", key)
                        continue
                    if row.status == "CLOSED" and row.exit_price is not None:
                        trk["exit"], trk["exit_reason"] = float(row.exit_price), row.exit_reason
                        trk["out"] = outcome_shadow(trk, trk["exit"])
                        closed = True
                else:
                    s = db.get(SI, trk["id"])
                    if s is None:
                        r.srem("volexit:open", key)
                        continue
                    if s.status not in ACTIVE_LIKE:
                        trk["out"] = outcome_live(trk, float(s.realized_pnl or 0))
                        trk["final_status"] = s.status
                        closed = True
                if not closed and now - trk["t_sig"] >= EXPIRE_MS:
                    trk["exp"], trk["out"], closed = True, {}, True
                if closed and trk.get("notified") and _send(db, "📉 거래량 신호 결과 (그림자 · 주문 없음)", _done_body(trk)):
                    r.lpush("volexit:done", json.dumps({**trk, "done_at": now}))
                    r.ltrim("volexit:done", 0, DONE_KEEP - 1)
                    r.srem("volexit:open", key)
                    r.setex(f"volexit:trk:{key}", TRK_TTL, json.dumps({**trk, "closed": True}))
                    stat["done"] += 1
            except Exception as e:  # noqa: BLE001
                logger.warning("[volexit] 추적 %s 건너뜀: %s", key, type(e).__name__)
        try:
            r.setex("volexit:last", 7 * 86_400, json.dumps({"at": now, **stat}))
        except Exception:  # noqa: BLE001
            pass
    return stat
