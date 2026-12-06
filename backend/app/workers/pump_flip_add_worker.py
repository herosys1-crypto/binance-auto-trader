"""🧪 Fix 514 급등 정점 SHORT 한 번 추가(2~3배) — 그림자 기록 (2026-12-07 사장님 「둘 다 그림자로 만들어줘고 로직을 만들어 준비해줘」).

근거: scripts/entry_condition_study/pump_add_study_2026_12_07.py (4시간봉 522종목 180일 재생)
  SHORT 가 1시간봉 종가 기준 진입가보다 10% 불리할 때 한 번 추가(손절가·익절가는 1차 그대로):
  지금 SHORT 54건 +756 → 2배 +1,168 · 3배 +1,373 / 완화 SHORT +886 → +1,818 · +2,284 — 두 반기 모두 +, 방아쇠 5·8·10% 모두 +.
  LONG 추가는 손해 → SHORT 만. 손실 뒤 2~3배 재진입은 규칙마다 부호가 바뀌어 만들지 않았다.
  최악 건·최대 낙폭도 2~3배로 커진다(지금 SHORT 최악 −50 → −124) — 그래서 실주문 전에 그림자로 본다.

🚫 주문 없음 — pump_flip_trades 에 가상 행(mode add4h = 4H 1차 · add4x = 완화 가족 1차)과 텔레그램 한 줄만.
   실주문·인스턴스 코드를 import 하지 않는다. 1차 기록·판정(pump_flip_worker / pump_flip_tf_worker)은 건드리지 않고 읽기만.
추가 행 = 1차와 같은 symbol·side·signal_ts·손절가·익절가 · 진입 = 방아쇠 1시간봉 종가 · 청산 = 1차 청산과 같은 가격·사유·시각.
roi_pct 는 증거금 대비 % 라 2배·3배는 보고할 때 증거금 200·300 을 곱한다(행 하나로 둘 다).

설정: pumpflip_add_mode (기본 shadow · off = 끔 · on 이어도 그림자) · pumpflip_add_params {"trigger": 0.10} (0.02~0.24, 값은 Claude가 정함 —
   연구의 주 방아쇠 10%. 1차 SHORT 손절이 최대 25% 라 그 안쪽).
15분마다 :11 :26 :41 :56 (4H :01·재시도 :04·:08 · 봉 감시 :06·:21… 과 겹치지 않게).

🧭 Fix 516 (2026-12-07 사장님 「진입한 포지션에 대해서 실시간 차트분석으로 관리… 추가 포지션 진입가능 구간과 청산해야 할 구간…
   사람이 관리하듯이 시스템적으로」 · 「수익이 확실하면 추가 포지션 진입도 고려한 관리로직이야」) — 같은 워커가 관리자 역할도 한다(그림자):
  · 유리 추가(피라미딩): SHORT·LONG 모두 1H 종가 유리 5% & 익절 전 → 0.5배 1회 (mode pyr4h / pyr4x).
  · 심각도 점수(app/services/pump_flip_manage.py, 0~6): 불리 상태에서 처음 점수 ≥3 → 그 1H 종가 가상 청산 기록 (mode cut4h / cut4x,
    청산 사유 「점수청산」) — 「그때 끊었으면」 과 실제 결과를 4~6주 비교(점수 ≥3 20건 · 손절 예고율 70% 이상이면 재판정).
  · 관리 현황판 Redis pumpmgr:board — 열린 1차마다 불리 %·점수·구간(불리 추가·유리 추가·손절·익절·정점/돌파선).
    점수가 경고(2)·청산(3) 단계에 처음 오르면 텔레그램 한 줄.
  설정 pumpflip_mgr_params (MgrParams 키) — 값은 Claude가 정함(연구). 실주문 경로는 그대로(고정 손절·익절이 재생에서 가장 좋았다).
"""
from __future__ import annotations

import json
import logging
from datetime import timedelta
from decimal import Decimal

from app.core.database import SessionLocal
from app.services import pump_flip as PF
from app.services import pump_flip_manage as G
from app.workers import pump_flip_worker as W

logger = logging.getLogger(__name__)
H1 = 3_600_000
BASE_TO_ADD = {"shadow": "add4h", "shadow4x": "add4x"}
BASE_TO_PYR = {"shadow": "pyr4h", "shadow4x": "pyr4x"}     # Fix 516 유리 추가
BASE_TO_CUT = {"shadow": "cut4h", "shadow4x": "cut4x"}     # Fix 516 점수 청산(가상)
WARMUP_MS = 240 * H1     # 지표 예열(1H MACD·볼밴 · 4H 거래대금 20봉 · 일봉 전날)
TRIGGER_DEFAULT = 0.10
TRIGGER_BOUNDS = (0.02, 0.24)
LOOK_OPEN_DAYS = 12      # 1차 보유 기한 10일 + 여유
LOOK_CLOSED_DAYS = 2     # 막 닫힌 1차도 한 번 더 본다(워커가 쉬던 사이 추가·청산 따라잡기)
MAX_1H = 1500            # klines 한 번 최대 (10일 = 240봉)


def trigger_of(raw: str | None) -> float:
    try:
        d = json.loads(raw) if raw else {}
        t = float(d.get("trigger", TRIGGER_DEFAULT)) if isinstance(d, dict) else TRIGGER_DEFAULT
    except (TypeError, ValueError):
        return TRIGGER_DEFAULT
    return t if t == t and TRIGGER_BOUNDS[0] <= t <= TRIGGER_BOUNDS[1] else TRIGGER_DEFAULT


def find_add(entry: float, sl: float, closes: list[tuple[int, float]], entry_ts: int, until_ms: int,
             trigger: float) -> tuple[int, float] | None:
    """SHORT 1차 뒤 처음으로 1시간봉 종가가 진입가 × (1+trigger) 이상이고 아직 손절가 아래인 봉 (마감 시각, 종가)."""
    level = entry * (1 + trigger) * (1 - 1e-12)   # 110/100 = 1.1000000000000001 이라 정확히 +10% 가 빠지지 않게 (Fix 512 와 같은 교훈)
    for t, c in closes:
        if t <= entry_ts or t > until_ms:
            continue
        if c >= level and c < sl:
            return t, c
    return None


def _closes_1h(fetch, sym: str, start_ms: int, until_ms: int, now_ms: int) -> list[tuple[int, float]]:
    """[start, until] 안에 **마감된** 1시간봉 (마감 시각, 종가)."""
    start = start_ms // H1 * H1
    limit = int(min(MAX_1H, max(2, (min(until_ms, now_ms) - start) // H1 + 2)))
    rows = fetch(sym, "1h", limit, start) or []
    out = []
    for x in rows:
        try:
            t_open, c = int(x[0]), float(x[4])
        except (TypeError, ValueError, IndexError):
            continue
        t_close = t_open + H1
        if t_close <= now_ms and t_close <= until_ms:
            out.append((t_close, c))
    out.sort()
    return out


def _aware(dt):
    from datetime import timezone
    return dt if dt is None or dt.tzinfo else dt.replace(tzinfo=timezone.utc)   # DB 는 timestamptz — 시험용 sqlite 대비


def _ms(dt) -> int | None:
    return int(_aware(dt).timestamp() * 1000) if dt else None


def _rows_1h(fetch, sym: str, start_ms: int, until_ms: int, now_ms: int) -> list[dict]:
    """[start, until] 안에 **마감된** 1시간봉 (open t · o h l c · 거래대금). 깨진 행은 건너뜀."""
    start = start_ms // H1 * H1
    limit = int(min(MAX_1H, max(2, (min(until_ms, now_ms) - start) // H1 + 2)))
    out = []
    for x in fetch(sym, "1h", limit, start) or []:
        try:
            t = int(x[0])
            r = {"t": t, "o": float(x[1]), "h": float(x[2]), "l": float(x[3]), "c": float(x[4]),
                 "qv": float(x[7]) if len(x) > 7 else 0.0}
        except (TypeError, ValueError, IndexError):
            continue
        if t + H1 <= now_ms and t + H1 <= until_ms:
            out.append(r)
    out.sort(key=lambda r: r["t"])
    return out


def _peak(rows: list[dict], signal_ts: int, entry_ts: int) -> float | None:
    """신호 4H 봉 ~ 진입 직전 4H 봉의 최고가 (연구 entries_x 의 peak)."""
    hs = [r["h"] for r in rows if signal_ts <= r["t"] < entry_ts]
    return max(hs) if hs else None


def _virtual(b, mode: str, t: int, px: float, **kw):
    from app.models.pump_flip_trade import PumpFlipTrade
    return PumpFlipTrade(mode=mode, symbol=b.symbol, side=b.side, signal_ts=b.signal_ts, entry_ts=t,
                         entry_price=Decimal(str(px)), sl_price=b.sl_price, tp_price=b.tp_price, hi7=b.hi7,
                         prior_pump=b.prior_pump, status="OPEN", opened_at=W._dt(t), **kw)


def _try_add(db, row) -> bool:
    """SAVEPOINT 안에서 한 행 추가 — 유니크 충돌이면 그 행만 건너뛴다(같은 1차의 다른 행은 계속 · /duel 감사)."""
    from sqlalchemy.exc import IntegrityError
    try:
        with db.begin_nested():
            db.add(row)
            db.flush()                                   # 충돌을 여기서 바로 드러낸다(커밋 때 전체 롤백 방지 · Gemini 심판)
        return True
    except IntegrityError:
        return False


def _close_like_base(row, b) -> float:
    """추가 행을 1차 청산과 같은 가격·사유·시각으로 닫는다 → roi."""
    roi = PF.roi_pct(b.side, float(row.entry_price), float(b.exit_price), 2)
    row.status, row.exit_price, row.exit_reason = "CLOSED", b.exit_price, b.exit_reason
    row.roi_pct, row.closed_at = Decimal(str(roi)), b.closed_at
    return roi


def _alert_up(r, b, score: int) -> bool:
    """점수가 이 1차에서 처음 이 단계 이상으로 올랐나 (Redis 실패면 알리지 않음)."""
    try:
        k = f"pumpmgr:alert:{b.mode}:{b.symbol}:{b.signal_ts}"
        prev = int(r.get(k) or 0)
        if score <= prev:
            return False
        r.setex(k, 12 * 86_400, str(score))
        return True
    except Exception:                                    # noqa: BLE001
        return False


def run_pump_flip_add_once() -> dict:
    from sqlalchemy import select
    from app.models.pump_flip_trade import PumpFlipTrade
    stat: dict = {"mode": None, "bases": 0, "added": 0, "closed": 0, "pyr": 0, "cut": 0, "skipped": None}
    board: list[dict] = []
    with SessionLocal() as db:
        mode = W._setting(db, "pumpflip_add_mode", "shadow").lower()
        stat["mode"] = mode
        if mode in ("off", "0", "false"):
            stat["skipped"] = "off"
            return stat
        from app.integrations.binance.client import BinanceClient, get_ip_ban_remaining_sec
        if get_ip_ban_remaining_sec() > 0:
            stat["skipped"] = "ip_ban"
            return stat
        trig = trigger_of(W._setting(db, "pumpflip_add_params", ""))
        try:
            mp = G.MgrParams.from_dict(json.loads(W._setting(db, "pumpflip_mgr_params", "") or "null"))
        except ValueError:
            mp = G.MgrParams()
        tg = W._setting(db, "pumpflip_tf_telegram", "1").lower() not in ("0", "false", "off")
        bc = BinanceClient(api_key="", api_secret="", is_testnet=False)     # 공개 시세만 — 키 없음
        now = W._now_ms()
        now_dt = W._dt(now)

        def fetch(sym, interval, limit, start_ms):
            if get_ip_ban_remaining_sec() > 0:
                raise W.Banned()
            return bc.get_klines(symbol=sym, interval=interval, limit=limit, start_time=start_ms) or []

        bases = db.execute(select(PumpFlipTrade).where(
            PumpFlipTrade.mode.in_(tuple(BASE_TO_ADD)),
            PumpFlipTrade.opened_at >= now_dt - timedelta(days=LOOK_OPEN_DAYS),
        )).scalars().all()
        bases = [b for b in bases if b.status == "OPEN" or (b.closed_at and _aware(b.closed_at) >= now_dt - timedelta(days=LOOK_CLOSED_DAYS))]
        # 조회 창 밖으로 나간 1차라도 추가 행이 OPEN 이면 닫으러 간다 (/duel 감사 — 영구 OPEN 방지)
        seen = {(b.mode, b.symbol, b.side, b.signal_ts) for b in bases}
        child_to_base = {v: k for m in (BASE_TO_ADD, BASE_TO_PYR) for k, v in m.items()}
        for a in db.execute(select(PumpFlipTrade).where(PumpFlipTrade.mode.in_(tuple(child_to_base)),
                                                        PumpFlipTrade.status == "OPEN")).scalars().all():
            key = (child_to_base[a.mode], a.symbol, a.side, a.signal_ts)
            if key in seen:
                continue
            b = db.execute(select(PumpFlipTrade).where(
                PumpFlipTrade.mode == key[0], PumpFlipTrade.symbol == a.symbol, PumpFlipTrade.side == a.side,
                PumpFlipTrade.signal_ts == a.signal_ts)).scalars().first()
            if b is not None:
                bases.append(b)
                seen.add(key)
        stat["bases"] = len(bases)
        lines: list[str] = []
        banned = False                                   # 차단 중엔 새 조회만 멈추고, 네트워크가 필요 없는 청산은 계속
        alert_r = None
        try:
            from app.core.redis_client import get_redis_client
            alert_r = get_redis_client()
        except Exception:                                # noqa: BLE001
            alert_r = None

        def child(b, m):
            """이 1차의 추가·청산 행. 점수 청산은 1차 진입 시각 그대로, 추가는 같은 신호 봉 + 1차 진입 뒤 (Gemini 심판)."""
            q = select(PumpFlipTrade).where(
                PumpFlipTrade.mode == m, PumpFlipTrade.symbol == b.symbol, PumpFlipTrade.side == b.side,
                PumpFlipTrade.signal_ts == b.signal_ts)
            if m in BASE_TO_CUT.values():
                q = q.where(PumpFlipTrade.entry_ts == b.entry_ts)
            else:
                q = q.where(PumpFlipTrade.entry_ts > b.entry_ts)
            return db.execute(q.order_by(PumpFlipTrade.entry_ts)).scalars().first()

        for b in bases:
            row_lines: list[str] = []                    # 커밋이 성공한 뒤에만 알림·집계에 넣는다 (Gemini 심판: 롤백된 건 허위 알림 방지)
            row_stat = {"added": 0, "closed": 0, "voided": 0, "pyr": 0, "cut": 0}
            try:
                until = _ms(b.closed_at) if b.status == "CLOSED" else now
                kids = {"add": child(b, BASE_TO_ADD[b.mode]) if b.side == "SHORT" else None,
                        "pyr": child(b, BASE_TO_PYR[b.mode]), "cut": child(b, BASE_TO_CUT[b.mode])}
                need_fetch = not banned and (b.status == "OPEN" or (b.side == "SHORT" and kids["add"] is None)
                                             or kids["pyr"] is None or kids["cut"] is None)
                rows: list[dict] | None = None
                if need_fetch:
                    start = min(int(b.signal_ts), int(b.entry_ts)) - WARMUP_MS
                    try:
                        rows = _rows_1h(fetch, b.symbol, start, until, now)
                    except W.Banned:                     # 차단 = 새 조회만 멈춤 · 아래 청산(네트워크 불필요)은 계속
                        banned = True
                        stat["skipped"] = "ip_ban_mid"
                closes = [(r["t"] + H1, r["c"]) for r in rows or [] if r["t"] + H1 > int(b.entry_ts)]
                entry, sl, tp = float(b.entry_price), float(b.sl_price), float(b.tp_price)
                # ① 불리 추가 (SHORT 만 · Fix 514)
                if b.side == "SHORT" and kids["add"] is None and rows is not None:
                    hit = find_add(entry, sl, closes, int(b.entry_ts), until, trig)
                    if hit is not None:
                        t, c = hit
                        kids["add"] = _virtual(b, BASE_TO_ADD[b.mode], t, c)
                        with db.begin_nested():
                            db.add(kids["add"])
                        row_stat["added"] += 1
                        row_lines.append(f"🧪[그림자·추가] 🔴 SHORT {b.symbol} 추가 진입 {c:.6g} (1차 {entry:.6g} 대비 "
                                         f"+{(c / entry - 1) * 100:.1f}%) · 2배 200 / 3배 300 가정")
                # ② 유리 추가 (Fix 516)
                if kids["pyr"] is None and rows is not None:
                    hit = G.find_fav_add(b.side, entry, tp, closes, int(b.entry_ts), until, mp.fav_add)
                    if hit is not None:
                        t, c = hit
                        kids["pyr"] = _virtual(b, BASE_TO_PYR[b.mode], t, c)
                        if not _try_add(db, kids["pyr"]):
                            kids["pyr"] = None
                        else:
                            row_stat["pyr"] += 1
                            row_lines.append(f"🧪[관리·유리 추가] {b.side} {b.symbol} {c:.6g} (1차 대비 유리 "
                                             f"{-G.adverse_pct(b.side, entry, c):.1f}%) · {mp.fav_mult:g}배 가정")
                # ③ 심각도 점수 · 가상 점수 청산 · 현황판 (Fix 516)
                series: list[dict] = []
                if rows is not None:
                    peak = _peak(rows, int(b.signal_ts), int(b.entry_ts)) or float(b.hi7 or entry)
                    brk = float(b.hi7 or entry)
                    series = G.score_series(rows, int(b.entry_ts), b.side, peak, brk)
                    if kids["cut"] is None:
                        x = G.first_cut(series, b.side, entry, until, mp.cut_score)
                        if x is not None:
                            cut = _virtual(b, BASE_TO_CUT[b.mode], int(b.entry_ts), entry)
                            roi = PF.roi_pct(b.side, entry, x["c"], 2)
                            cut.status, cut.exit_price, cut.exit_reason = "CLOSED", Decimal(str(x["c"])), "점수청산"
                            cut.roi_pct, cut.closed_at = Decimal(str(roi)), W._dt(x["t"])
                            if _try_add(db, cut):
                                kids["cut"] = cut
                                row_stat["cut"] += 1
                                row_lines.append(f"🧭[관리·청산 경고] {b.side} {b.symbol} 반대 방향 점수 {x['s']}/6 · 종가 {x['c']:.6g} "
                                                 f"(불리 {G.adverse_pct(b.side, entry, x['c']):+.1f}%) — 여기서 끊었다면 {roi:+.1f}% (가상 기록)")
                    if b.status == "OPEN" and series:
                        last = series[-1]
                        z = G.zones(b.side, entry, sl, tp, peak, brk, mp)
                        board.append({"mode": b.mode, "sym": b.symbol, "side": b.side, "entry": entry, "px": last["c"], "t": last["t"],
                                      "adv": round(G.adverse_pct(b.side, entry, last["c"]), 2), "score": last["s"],
                                      "parts": last["parts"], "zones": z,
                                      "added": kids["add"] is not None, "pyr": kids["pyr"] is not None})
                        if alert_r is not None and last["s"] >= mp.warn_score and _alert_up(alert_r, b, last["s"]):
                            lvl = "청산 경고" if last["s"] >= mp.cut_score else "주의"
                            row_lines.append(f"🧭[관리·{lvl}] {b.side} {b.symbol} 반대 방향 점수 {last['s']}/6 · 현재 {last['c']:.6g} "
                                             f"(불리 {G.adverse_pct(b.side, entry, last['c']):+.1f}%) · {z['line_name']} {z['line']:.6g} · 손절 {sl:.6g}")
                # ④ 1차가 닫혔으면 추가 행(불리·유리)도 닫는다
                if b.status == "CLOSED" and b.exit_price is not None:
                    c_ = kids["cut"]
                    if c_ is not None and c_.id is not None and b.closed_at is not None and c_.closed_at is not None                             and _ms(c_.closed_at) > _ms(b.closed_at):
                        # 1차가 이미 끝난 뒤의 점수 청산 = 무효 (1차 청산 기록이 늦게 들어온 경우 · /duel 감사)
                        db.delete(c_)
                        row_stat["voided"] += 1
                    for kind in ("add", "pyr"):
                        a = kids[kind]
                        if a is None or a.status != "OPEN":
                            continue
                        if b.closed_at is not None and int(a.entry_ts) > _ms(b.closed_at):
                            # 1차 청산 기록이 늦게 들어와 이미 끝난 1차에 붙은 추가 = 무효 (/duel 감사)
                            db.delete(a)
                            row_stat["voided"] += 1
                            continue
                        roi = _close_like_base(a, b)
                        row_stat["closed"] += 1
                        tag = "추가" if kind == "add" else "유리 추가"
                        extra = f"(2배 {roi * 2:+.0f} / 3배 {roi * 3:+.0f} USDT)" if kind == "add" else f"({mp.fav_mult:g}배 {roi * mp.fav_mult:+.0f} USDT)"
                        row_lines.append(f"🧪[그림자·{tag}] {b.side} {b.symbol} {b.exit_reason} {float(b.exit_price):.6g} · "
                                         f"{tag}분 증거금 대비 {roi:+.1f}% {extra}")
                db.commit()
                for k_, v_ in row_stat.items():
                    if v_:
                        stat[k_] = stat.get(k_, 0) + v_
                lines.extend(row_lines)
            except W.Banned:
                db.rollback()
                banned = True
                stat["skipped"] = "ip_ban_mid"
            except Exception as e:                       # noqa: BLE001 — 한 종목 실패는 다음 종목을 막지 않는다
                db.rollback()
                logger.warning("[pumpflip-add] %s 건너뜀: %s", b.symbol, type(e).__name__)
        if tg and lines:
            try:
                from app.services.notification_service import NotificationService
                NotificationService(db).send_system_alert(title="🧭 급등 정점 포지션 관리 (그림자 · 주문 없음)",
                                                          body="\n".join(lines))
                db.commit()
            except Exception as e:                       # noqa: BLE001
                logger.warning("[pumpflip-add] 텔레그램 실패: %s", type(e).__name__)
    try:
        from app.core.redis_client import get_redis_client
        r = get_redis_client()
        r.setex("pumpflip_add:last", 3 * 86_400, json.dumps({"at": W._now_ms(), **stat}))
        r.setex("pumpmgr:board", 3 * 86_400, json.dumps({"at": W._now_ms(), "rows": board}))
    except Exception:                                    # noqa: BLE001
        pass
    return stat
