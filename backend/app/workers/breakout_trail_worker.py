"""🧪 Fix 596 일봉 돌파 + 따라가는 손절 — 그림자 워커 (2026-12-27 사장님). 판정 = services/breakout_trail.py(순수 함수).

🚫 주문 없음 — pump_flip_trades 가상 행(mode brk20 · brk55)과 텔레그램 요약만. 실주문·인스턴스 코드를 부르지 않는다. 설정이 "on" 이어도 그림자.
15분마다(:13 :28 :43 :58) 깨어나 하루 한 번만 일한다. UTC 00시대는 쉰다(일봉 마감 직후 IP 무게).
  ① 24시간 거래대금 상위 PRE_N + 열린 종목의 일봉을 받는다(무게 ≈ 40 + 2×종목). 하나라도 IP 차단이면 전부 버리고 다음 회차.
  ② 마지막으로 처리한 날 다음 날부터 어제까지 하루씩: 열린 벌 손절 판정 → 새 신호 → 다음 날 시가 진입(가상). 하루가 한 커밋.
칸: sl_price = 지금 손절선(화면용 — 판정은 늘 봉에서 다시 계산) · hi7 = 첫 손절 · tp_price = 0(익절선 없음) · roi_pct = 1배 순수익 %(펀딩 제외).
설정: breakout_trail_mode(기본 shadow · off = 새 벌도 청산 기록도 멈춤) · breakout_trail_telegram(기본 1).
"""
from __future__ import annotations

import json
import logging
from decimal import Decimal

from app.core.database import SessionLocal
from app.core.redis_client import get_redis_client
from app.services import breakout_trail as B
from app.services.prepump_long import bars_from_klines, is_coin
from app.workers import pump_flip_worker as W

logger = logging.getLogger(__name__)
S_MODE, S_TG = "breakout_trail_mode", "breakout_trail_telegram"
DAY_KEY, LAST_KEY = "brk:day", "brk:last"
PRE_N = 200                 # 30일 중앙값 상위 30 을 고르려고 먼저 추리는 수 (Claude가 정함 — 과거 2024~26: 120 이면 상위 30 칸의 0.15~0.6%, 200 이면 0.05~0.15% 를 놓친다)
BARS = 499                  # 무게 2 로 받을 수 있는 최대
BARS_LONG, LONG_DAYS = 1500, 450      # 오래 든 벌은 진입일 앞 21봉까지 보이게 더 받는다(무게 10) — 창 밖으로 나가면 손절을 못 한다
MAX_CATCHUP = 5             # 멈췄던 날을 거슬러 처리하는 최대 일수
FAIL_MAX = 0.05             # 이보다 많이 못 받으면 순위가 틀어지므로 그날 판정을 미룬다
QUIET_H = 1                 # UTC 0시대는 쉰다
GIVE_UP_H = 6               # 한 종목이라도 못 받으면 이 시각(UTC)까지 미루고 다시 받는다. 그 뒤에는 빼고 처리하고 기록한다


def _f(x) -> float:
    return float(x)


def pre_universe(info: dict, tickers: list) -> tuple[list[str], set[str]]:
    """(24시간 거래대금 순 코인 PRE_N, 거래 중인 코인 전부)."""
    live = {s["symbol"] for s in (info or {}).get("symbols", [])
            if s.get("quoteAsset") == "USDT" and s.get("contractType") == "PERPETUAL" and s.get("status") == "TRADING" and is_coin(s)}
    live -= B.STABLES
    q = []
    for t in tickers or []:
        try:
            if t.get("symbol") in live:
                v = float(t.get("quoteVolume") or 0)
                if 0 <= v < float("inf"):
                    q.append((-v, t["symbol"]))
        except (TypeError, ValueError):
            continue
    return [s for _, s in sorted(q)[:PRE_N]], live


def day_open(raw: list, day: int) -> float | None:
    """마감 안 된 오늘 봉까지 든 원자료에서 day 봉의 시가."""
    for x in reversed(raw or []):
        try:
            if int(x[0]) == day:
                v = float(x[1])
                return v if 0 < v < 1e15 else None
        except (TypeError, ValueError, IndexError):
            continue
    return None


def _fresh(bars: list | None, latest: int) -> bool:
    return bool(bars) and bars[-1]["t"] >= latest


def _open_rows(db) -> list:
    from sqlalchemy import select
    from app.models.pump_flip_trade import PumpFlipTrade as Row
    return db.execute(select(Row).where(Row.mode.in_(B.MODES), Row.status == "OPEN").order_by(Row.id)).scalars().all()


def _close(row, px: float, t: int, why: str) -> str:
    pct = B.net_pct(row.side, _f(row.entry_price), px)
    row.status, row.exit_price, row.exit_reason = "CLOSED", Decimal(str(px)), why
    row.roi_pct, row.closed_at = Decimal(str(pct)), W._dt(t + B.D1)
    r = B.r_of(pct, _f(row.entry_price), _f(row.hi7))
    return f"{'✅' if pct > 0 else '❌'} {row.symbol} {row.side} {row.mode[3:]}일 {why} {px:.6g} · {pct:+.1f}% ({r:+.1f}R)"


def process_day(db, day: int, data: dict, opens: dict, live: set[str]) -> dict:
    """day 봉 마감 뒤 처리 한 번 (커밋은 호출자). opens = {종목: 다음 날 시가}."""
    from sqlalchemy import select
    from app.models.pump_flip_trade import PumpFlipTrade as Row
    out = {"opened": 0, "closed": 0, "held": 0, "gap": 0, "dropped": 0, "lines": []}
    keys, cnt = set(), {"LONG": 0, "SHORT": 0}
    for row in _open_rows(db):
        if int(row.entry_ts) <= day:
            bars = data.get(row.symbol) or []
            r = B.replay(row.side, _f(row.entry_price), _f(row.hi7), int(row.entry_ts), bars, day)
            if r["closed"]:
                row.sl_price = Decimal(str(r["stop"]))
                out["lines"].append(_close(row, r["price"], r["t"], "추적손절"))
                out["closed"] += 1
                continue
            if r["gap"]:
                out["gap"] += 1
                hole = r["t"] is not None and any(r["t"] + B.D1 < b["t"] <= day for b in bars)      # 뒤 봉은 있는데 중간이 빠짐 = 다시 안 온다
                if r["t"] is not None and (hole or row.symbol not in live):
                    row.sl_price = Decimal(str(r["stop"]))                                            # 연구와 같게 마지막으로 본 종가로 닫는다
                    out["lines"].append(_close(row, r["price"], r["t"], "봉빠짐" if hole else "거래종료"))
                    out["closed"] += 1
                    continue
                hole = r["t"] is None and any(int(row.entry_ts) + B.D1 < b["t"] <= day for b in bars) and bars[0]["t"] < int(row.entry_ts) and all(b["t"] != int(row.entry_ts) for b in bars)
                if r["t"] is None and (hole or row.symbol not in live):      # 진입일 봉 자체가 없고 다시 안 온다(폐지·이름 변경·영구 결측) — 칸을 영영 차지하지 않게 닫는다(진입 뒤 봉이 있으면 그 종가, 없으면 지금 손절선)
                    seen = [b["c"] for b in bars if int(row.entry_ts) <= b["t"] <= day]
                    out["lines"].append(_close(row, seen[-1] if seen else _f(row.sl_price), day, "봉빠짐" if hole else "폐지추정"))
                    out["closed"] += 1
                    continue
                logger.warning("[Fix596] %s %s 봉이 모자라 판정 보류", row.symbol, row.mode)
            else:
                row.sl_price = Decimal(str(r["stop"]))
        out["held"] += 1
        keys.add((row.symbol, int(row.mode[3:])))
        cnt[row.side] += 1
    entry_t = day + B.D1
    for s in B.signals(data, day, keys, cnt):
        px = opens.get(s["symbol"])
        if px is None:                                                      # 다음 날 시가가 없음 = 신호를 버린다(기록은 남긴다)
            out["dropped"] += 1
            logger.warning("[Fix596] %s %s %s일 신호 버림 — 다음 날 시가 없음", s["symbol"], s["side"], s["n"])
            continue
        mode = B.mode_of(s["n"])
        if db.execute(select(Row.id).where(Row.mode == mode, Row.symbol == s["symbol"], Row.side == s["side"], Row.entry_ts == entry_t)).scalar() is not None:
            continue
        sl = Decimal(str(B.first_stop(s["side"], px, s["dist"])))
        db.add(Row(mode=mode, symbol=s["symbol"], side=s["side"], signal_ts=day, entry_ts=entry_t, entry_price=Decimal(str(px)),
                   sl_price=sl, tp_price=Decimal("0"), hi7=sl, status="OPEN", opened_at=W._dt(entry_t)))
        out["opened"] += 1
        out["lines"].append(f"🟢 {s['symbol']} {s['side']} {s['n']}일 돌파 진입 {px:.6g} · 손절 {_f(sl):.6g} ({s['dist'] * 100:.0f}%)")
    db.flush()
    return out


def run_breakout_trail_once() -> dict:
    stat: dict = {"mode": None, "day": None, "days": 0, "symbols": 0, "failed": 0, "opened": 0, "closed": 0, "held": 0, "gap": 0, "dropped": 0, "missing": [], "lost_days": 0, "skipped": None}
    r, now = get_redis_client(), W._now_ms()

    def done(why=None):
        stat["skipped"] = why
        try:
            r.setex(LAST_KEY, 7 * 86_400, json.dumps({"at": now, **stat}))
        except Exception:                                                   # noqa: BLE001 — 표시용
            pass
        return stat
    latest = now // B.D1 * B.D1 - B.D1
    with SessionLocal() as db:
        mode = W._setting(db, S_MODE, "shadow").lower()
        stat["mode"] = mode
        if mode in ("off", "0", "false"):
            return done("off")
        if (now % B.D1) // 3_600_000 < QUIET_H:
            stat["skipped"] = "quiet"
            return stat
        try:
            last = int(r.get(DAY_KEY) or 0)
        except (TypeError, ValueError):
            last = 0
        if last >= latest:
            stat["skipped"] = "done"
            return stat
        from app.integrations.binance.client import BinanceClient, get_ip_ban_remaining_sec
        if get_ip_ban_remaining_sec() > 0:
            return done("ip_ban")
        bc = BinanceClient(api_key="", api_secret="", is_testnet=False)     # 공개 시세만 — 키 없음
        held: dict[str, int] = {}
        for x in _open_rows(db):
            held[x.symbol] = min(held.get(x.symbol, now), int(x.entry_ts))
        try:
            pre, live = pre_universe(bc.get_exchange_info() or {}, bc.get_24hr_ticker() or [])
        except Exception as e:                                              # noqa: BLE001
            return done(f"universe:{type(e).__name__}")
        if len(pre) < B.TOP_N:
            return done("universe_small")
        raw: dict = {}
        want = sorted(set(pre) | set(held))
        db.rollback()                                                       # 조회하는 동안 DB 연결을 붙들지 않는다
        data: dict = {}
        errs: set[str] = set()
        for turn in range(2):                                               # 못 받았거나 어제 봉이 없는 종목만 한 번 더
            for sym in [s for s in want if turn == 0 or s in errs or (s in live and not _fresh(data.get(s), latest))]:
                if get_ip_ban_remaining_sec() > 0:
                    return done("ip_ban_mid")
                try:
                    raw[sym] = bc.get_klines(symbol=sym, interval="1d", limit=BARS_LONG if now - held.get(sym, now) > LONG_DAYS * B.D1 else BARS) or []
                    data[sym] = bars_from_klines(raw[sym], now)
                    errs.discard(sym)
                except Exception as e:                                      # noqa: BLE001 — 한 종목 실패
                    errs.add(sym)
                    logger.warning("[Fix596] %s 일봉 실패: %s", sym, type(e).__name__)
        missing = [s for s in want if s in live and not _fresh(data.get(s), latest)]      # 거래가 끝난 종목은 세지 않는다(영영 실패로 남는다)
        stat["symbols"], stat["failed"], stat["missing"] = len(data), len(missing), missing[:10]
        if len(missing) > FAIL_MAX * len(want):
            return done("too_many_missing")
        if (missing or errs) and (now % B.D1) // 3_600_000 < GIVE_UP_H:      # errs = 끝난 종목의 일시 조회 실패도 바로 닫지 않는다
            return done("wait_missing")
        first = latest if last <= 0 else max(last + B.D1, latest - (MAX_CATCHUP - 1) * B.D1)
        lines: list[str] = []
        stat["lost_days"] = max(0, (first - last) // B.D1 - 1) if last > 0 else 0
        if stat["lost_days"]:
            lines.append(f"⚠️ 멈춘 동안의 {stat['lost_days']}일은 신호를 보지 못했습니다(최근 {MAX_CATCHUP}일만 거슬러 처리)")
        elif last <= 0 and held:
            lines.append("⚠️ 처리 기록이 없어 어제 하루만 처리했습니다 — 그 앞 날의 신호는 빠졌을 수 있습니다")
        if missing:
            lines.append(f"⚠️ 일봉을 못 받아 뺀 종목: {', '.join(missing[:10])}")
        for day in range(first, latest + 1, B.D1):
            opens = {s: day_open(x, day + B.D1) for s, x in raw.items()}
            out = process_day(db, day, data, opens, live)
            db.commit()
            r.set(DAY_KEY, str(day))
            stat["day"], stat["days"] = day, stat["days"] + 1
            for k in ("opened", "closed", "dropped"):
                stat[k] += out[k]
            stat["held"], stat["gap"] = out["held"], out["gap"]
            lines += out["lines"]
        if lines and W._setting(db, S_TG, "1").lower() not in ("0", "false", "off"):
            try:
                from app.services.notification_service import NotificationService
                more = f"\n… 외 {len(lines) - 20}건" if len(lines) > 20 else ""
                NotificationService(db).send_system_alert(title="🧪 일봉 돌파·추적손절 (그림자 · 주문 없음)", body="\n".join(lines[:20]) + more)
                db.commit()
            except Exception as e:                                          # noqa: BLE001
                db.rollback()
                logger.warning("[Fix596] 텔레그램 실패: %s", type(e).__name__)
    return done()
