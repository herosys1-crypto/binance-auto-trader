"""🧪 Fix 549 급등 정점 손절 뒤 「꼭대기 근처 재진입」 그림자 워커 — 주문 없음 (판정 = app/services/pump_flip_retry.py).

:08 :23 :38 :53 — Fix 543 그림자 행 네 갈래가 손절로 닫힌 것마다 최대 3번의 가상 재진입을 pump_flip_trades 에 남긴다.
  갈래: rt4hg = 1번 지금 방식(cfm4hg2) · rt4h0 = 1번 예전 방식 신호 즉시(cfm4h00) · rt4xg·rt4x0 = 완화 신호(표본 밖) + 시도 번호 1~3 · signal_ts = 부모 것 그대로.
  지금 방식 손절은 2년에 13건뿐이라 연구와 같은 네 표본을 이름을 나눠 함께 모은다. 부모 행은 읽기만 한다.
  창(240시간)이 끝나도록 자리가 없으면 1번 시도 자리에 닫힌 행(미진입·무효·자료없음, roi 없음)을 남긴다.
  한계: 워커가 창+24시간(11일) 넘게 멈춰 있었다면 그 사이 손절은 기록하지 않는다(그림자라 되살리지 않음). 열린 행은 60일에 「기한」으로 닫혀 1시간봉 1,500개 안에 든다.
🚫 실주문·인스턴스 코드를 import 하지 않는다. 실주문 워커는 이 mode 들을 읽지 않는다.
설정: pumpflip_retry_mode (기본 shadow · off = 끔 · on 이어도 그림자) · pumpflip_retry_params {"wait_h":240,"rise":0.2,"vol_mul":4,"vol_cut":0.5,"sl_buf":0.03,"tries":3} · pumpflip_retry_telegram 1|0.
"""
from __future__ import annotations

import json
import logging
from datetime import timedelta
from decimal import Decimal

from app.core.database import SessionLocal
from app.services import pump_flip_confirm as C
from app.services import pump_flip_retry as R
from app.workers import pump_flip_worker as W

logger = logging.getLogger(__name__)
H1, M15 = R.H1, R.M15
SOURCES = {"cfm4hg2": "rt4hg", "cfm4h00": "rt4h0", "cfm4xg2": "rt4xg", "cfm4x00": "rt4x0"}
TRIES = 3
MODES = tuple(f"{f}{n}" for f in SOURCES.values() for n in range(1, TRIES + 1))
LOUD = "rt4hg"                # 알림은 1번 지금 방식만 — 같은 종목 손절이 여러 갈래에 겹친다
GRACE_H = 24                  # 창이 끝난 뒤에도 이만큼 더 본다(워커가 쉬던 사이 따라잡기)
LATE_MS = 2 * H1              # 이보다 늦게 적은 진입은 「지난 기록」이라고 알린다
MISS = {"expired": "미진입", "void": "무효", "nodata": "자료없음"}


def _ms(dt) -> int:
    from datetime import timezone
    return int(round((dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)).timestamp() * 1000))


def _bars(raw, step: int, now: int) -> list[dict]:
    """거래소 행 → 봉(거래량 = 코인 수량, 연구와 같음). 진행 중인 봉은 done=False. 깨진 행이 나오면 거기서 멈춘다."""
    out: list[dict] = []
    for x in raw or []:
        try:
            r = {"t": int(x[0]), **{k: float(x[i]) for i, k in enumerate("ohlcv", 1)}}
        except (TypeError, ValueError, IndexError):
            break
        if r["t"] > now or not all(0 < r[k] < float("inf") for k in "ohlc") or not 0 <= r["v"] < float("inf"):
            break
        r["done"] = r["t"] + step <= now
        out.append(r)
    return out


def _close(row, fetch, now: int) -> bool:
    """열린 행을 진입부터 다시 재생 — 닫혔으면 행을 고치고 True."""
    ts, px = int(row.entry_ts), float(row.entry_price)
    head = R.first_hour(_bars(fetch(row.symbol, "15m", 5, ts), M15, now), px, ts, now)
    if head is None:
        return False
    nxt = head["t"] + H1
    hours = _bars(fetch(row.symbol, "1h", int(min(1500, (now - nxt) // H1 + 2)), nxt), H1, now) if now > nxt else []
    z = R.replay(px, float(row.sl_price), head, hours)
    if z["status"] != "CLOSED":
        return False
    row.status, row.exit_price, row.exit_reason = "CLOSED", Decimal(str(round(z["exit_px"], 10))), z["why"]
    row.roi_pct = None if z["roi"] is None else Decimal(str(round(z["roi"], 4)))
    row.closed_at = W._dt(int(z["closed_ts"]))
    return True


def _new(parent, fam: str, n: int, ts: int, px: float, sl: float, missed: str | None = None, end: int | None = None):
    from app.models.pump_flip_trade import PumpFlipTrade
    return PumpFlipTrade(mode=f"{fam}{n}", symbol=parent.symbol, side="SHORT", signal_ts=parent.signal_ts, entry_ts=ts, entry_price=Decimal(str(px)),
                         sl_price=Decimal(str(round(sl, 10))), tp_price=Decimal(str(round(px * (1 - C.TP_LADDER[0] / 100 / R.LEV), 10))),
                         hi7=parent.hi7, prior_pump=parent.prior_pump, status="CLOSED" if missed else "OPEN", exit_reason=missed,
                         opened_at=W._dt(ts), closed_at=W._dt(end) if missed else None)


def _line_out(row, n: int) -> str:
    if row.roi_pct is None:
        return f"🏁 SHORT {row.symbol} 재진입 {n}번째 — {row.exit_reason}"
    roi = float(row.roi_pct)
    return f"🏁 SHORT {row.symbol} 재진입 {n}번째 — {row.exit_reason} {roi:+.1f}% (체결이 1%씩 밀리면 {R.slipped(roi):+.1f}%)"


def _one_parent(db, parent, fetch, now: int, p: R.Params, taken) -> tuple[list[str], dict]:
    """부모(손절 행) 하나의 시도들. 멈췄다 살아나도 한 번에 끝까지 따라잡는다. taken(mode, ts) = 다른 신호가 이미 쓴 자리인가."""
    from sqlalchemy import select
    from app.models.pump_flip_trade import PumpFlipTrade as Row
    fam, t0, ref = SOURCES[parent.mode], _ms(parent.closed_at), float(parent.exit_price)
    rows = {int(k.mode[-1]): k for k in db.execute(select(Row).where(
        Row.mode.in_(tuple(f"{fam}{n}" for n in range(1, TRIES + 1))), Row.symbol == parent.symbol, Row.side == "SHORT",
        Row.signal_ts == parent.signal_ts)).scalars()}
    lines, stat, bars = [], {"opened": 0, "closed": 0, "waiting": 0, "missed": 0}, None
    for n in range(1, p.tries + 1):
        k = rows.get(n)
        if k is None:
            if now >= t0 + (p.wait_h + GRACE_H) * H1:
                break
            if bars is None:
                bars = _bars(fetch(parent.symbol, "15m", 1500, t0 - R.WARM * M15), M15, now)
            prev = rows.get(n - 1)
            hit = R.find_retry(bars, t0, ref, p, *((int(prev.entry_ts), _ms(prev.closed_at)) if prev else (None, 0)))
            if hit is None:
                stat["waiting"] += 1
                break
            if isinstance(hit, str):
                if n == 1:
                    db.add(_new(parent, fam, 1, t0, ref, ref, MISS[hit], t0 + p.wait_h * H1))
                    stat["missed"] += 1
                break
            ts, px, pk = hit
            if taken(f"{fam}{n}", ts):
                break
            k = rows[n] = _new(parent, fam, n, ts, px, R.stop_price(px, pk, p))
            db.add(k)
            stat["opened"] += 1
            if fam == LOUD:
                late = " · 지난 기록 채움" if now - ts > LATE_MS else ""
                lines.append(f"🔴 SHORT {k.symbol} 재진입 {n}번째 {px:.6g} (손절가 {ref:.6g} · 꼭대기 {pk:.6g} 대비 {px / pk - 1:+.0%} · 새 손절 {float(k.sl_price):.6g}){late}")
        if k.status == "OPEN":
            if not _close(k, fetch, now):
                break
            stat["closed"] += 1
            if fam == LOUD:
                lines.append(_line_out(k, n))
        if k.exit_reason != R.CAUSE:
            break
    db.flush()
    return lines, stat


def run_pump_flip_retry_once() -> dict:
    from sqlalchemy import select
    from app.models.pump_flip_trade import PumpFlipTrade as Row
    stat: dict = {"mode": None, "parents": 0, "opened": 0, "closed": 0, "waiting": 0, "missed": 0, "failed": 0, "skipped": None}
    lines: list[str] = []
    with SessionLocal() as db:
        stat["mode"] = W._setting(db, "pumpflip_retry_mode", "shadow").lower()
        if stat["mode"] in ("off", "0", "false"):
            stat["skipped"] = "off"
            return _save(stat)
        from app.integrations.binance.client import BinanceClient, get_ip_ban_remaining_sec
        if get_ip_ban_remaining_sec() > 0:
            stat["skipped"] = "ip_ban"
            return _save(stat)
        p = R.Params.from_raw(W._setting(db, "pumpflip_retry_params", ""))
        tg = W._setting(db, "pumpflip_retry_telegram", "1").lower() not in ("0", "false", "off")
        bc = BinanceClient(api_key="", api_secret="", is_testnet=False)     # 공개 시세만 — 키 없음
        now = W._now_ms()

        def fetch(sym, interval, limit, start_ms):
            if get_ip_ban_remaining_sec() > 0:
                raise W.Banned()
            return bc.get_klines(symbol=sym, interval=interval, limit=limit, start_time=start_ms) or []

        fams = {v: k for k, v in SOURCES.items()}
        since = W._dt(now) - timedelta(hours=p.wait_h + GRACE_H)
        ids = {r.id for r in db.execute(select(Row).where(Row.mode.in_(tuple(SOURCES)), Row.side == "SHORT", Row.status == "CLOSED",
                                                          Row.exit_reason.startswith(R.CAUSE), Row.closed_at >= since)).scalars()}
        for k in db.execute(select(Row).where(Row.mode.in_(MODES), Row.status == "OPEN")).scalars().all():     # 창을 지난 부모라도 열린 시도는 끝까지
            q = select(Row.id).where(Row.mode == fams[k.mode[:-1]], Row.symbol == k.symbol, Row.side == "SHORT", Row.signal_ts == k.signal_ts)
            ids |= set(db.execute(q).scalars().all()[:1])
        stat["parents"] = len(ids)
        for pid in sorted(ids):
            sym = "?"
            try:
                parent = db.get(Row, pid)
                sym = parent.symbol

                def taken(mode, ts, s=sym):
                    return db.execute(select(Row.id).where(Row.mode == mode, Row.symbol == s, Row.side == "SHORT", Row.entry_ts == ts)).first() is not None
                a, z = _one_parent(db, parent, fetch, now, p, taken)
                db.commit()
                lines += a                                                  # 커밋된 것만 알린다
                for key, v in z.items():
                    stat[key] += v
            except W.Banned:
                db.rollback()
                stat["skipped"] = "ip_ban_mid"
                break
            except Exception as e:                                          # noqa: BLE001 — 한 종목 실패가 다른 종목을 막지 않는다
                db.rollback()
                stat["failed"] += 1
                logger.warning("[pumpflip-retry] %s 건너뜀: %s", sym, type(e).__name__)
        if tg and lines:
            try:
                from app.services.notification_service import NotificationService
                NotificationService(db).send_system_alert(title="🧪 급등 정점 손절 뒤 재진입 (그림자 · 주문 없음)", body="\n".join(lines))
                db.commit()
            except Exception as e:                                          # noqa: BLE001
                logger.warning("[pumpflip-retry] 텔레그램 실패: %s", type(e).__name__)
    return _save(stat)


def _save(stat: dict) -> dict:
    try:
        from app.core.redis_client import get_redis_client
        get_redis_client().setex("pumpflip_retry:last", 3 * 86_400, json.dumps({"at": W._now_ms(), **stat}))
    except Exception:                                                       # noqa: BLE001
        pass
    return stat
