"""🎯 Fix 544 급등 정점 「지표 합의」 실주문 워커 (2026-12-14 사장님 「로직으로 만들어 운영할수 있게」 · 「Fix 544 개발 진행해줘」).

판정하지 않는다 — Fix 543 그림자 워커가 방금 기록한 `cfm4hi4` 열린 행(4H 신호 뒤 −3% + 1h·4h RSI·MACD·OBV·CCI 모두 하락)을 그대로 주문한다.
🪙 Fix 546: 1배로 바뀌어 주문에 쓰는 행 = `cfm4hs6`(손절 60%) 또는 `cfm4hn1`(손절 없음 · pumpflipi4_stop_enabled=0). 진입은 i4 와 같다.
그림자 워커 바로 뒤(매시 :02·:13)에 돈다. 실주문 조건은 전부 pump_flip_live(FAM_I4)가 본다:
  pumpflipi4_mode=on + 증거금 + 손실 한도 · 4H 실주문이 꺼져 있을 것 · 가격 이탈 3% 이내 · 같은 종목 보유 없음 · 동시 상한 · 누적 손실 차단기.
한 신호는 한 번만 시도한다(Redis 표식을 주문 **전에** 남긴다 — 표식 실패 = 주문 안 함). 첫 실행에서 거절된 행은 다시 쫓지 않는다.
실적(끝난 실주문 수·성공률·합)을 같이 적어 「금액 올리기 = 실제 20건 이상 · 90% 이상 · 합 플러스」를 볼 수 있게 한다(자동으로 올리지 않는다).
"""
from __future__ import annotations

import json
import logging
from datetime import timedelta

from app.core.database import SessionLocal
from app.workers import pump_flip_worker as W

logger = logging.getLogger(__name__)
ROW_MODES = {True: "cfm4hs6", False: "cfm4hn1"}      # 손절 켬 / 끔 (Fix 546 · 1배)
FRESH_MS = 30 * 60_000          # Claude가 정함 — 진입 시각(1시간봉 시가)에서 이만큼 지나면 쫓지 않는다
DONE_TTL = 3 * 86_400
LAST_KEY = "pumpflipi4:last"
REVIEW_N, REVIEW_WIN = 20, 90.0  # 사장님 12/14 「성율이 90% 이상이면」 (전에는 88)


def record(db) -> dict:
    """끝난 i4 실주문의 실적 {n, wins, sum}(반올림 전). 복제(서브계정) 행과 체결 없이 끝난 행(1단계 전 · 실현 손익 0)은 뺀다."""
    from sqlalchemy import select
    from app.core.strategy_status import TERMINAL_STATUSES
    from app.models.strategy_instance import StrategyInstance as SI
    from app.services.pump_flip_live import FAM_I4
    v = [float(x or 0) for x in db.execute(select(SI.realized_pnl).where(
        SI.entry_signal == FAM_I4.signal, SI.entry_origin == FAM_I4.origin, SI.copy_parent_id.is_(None), SI.current_stage >= 1, SI.realized_pnl != 0,
        SI.status.in_(tuple(TERMINAL_STATUSES)))).scalars()]
    return {"n": len(v), "wins": sum(x > 0 for x in v), "sum": sum(v)}


def record_text(rec: dict) -> str:
    if not rec.get("n"):
        return "끝난 실주문 0건"
    win = 100 * rec["wins"] / rec["n"]
    ready = rec["n"] >= REVIEW_N and win >= REVIEW_WIN and rec["sum"] > 0                  # 반올림 전 값으로 판정
    return f"끝난 실주문 {rec['n']}건 · 성공 {win:.1f}% · 합 {rec['sum']:+,.0f} USDT" + (" · 금액 재검토 조건 충족" if ready else "")


def board_line(raw) -> str | None:
    """관제실 한 줄."""
    d = json.loads(raw) if raw else None
    if not isinstance(d, dict):
        return None
    stop = "" if d.get("stop") is None else (" · 1배·손절 60%" if d["stop"] else " · 1배·손절 없음(+90% 에서만 닫음)")
    return ("실주문 준비됨" if d.get("ready") else f"실주문 안 함 — {d.get('why') or '?'}") + stop + " · " + record_text(d.get("record") or {})


def _order(db, bc, PL, sym: str, ev: dict, stop: bool = True) -> tuple[bool, str]:
    """잠금 안에서 부른다 — 앞 종목·잠금 대기로 늦어졌을 수 있어 나이와 준비 상태를 주문 직전에 다시 본다."""
    px = W._last_price(bc, sym)                                  # 먼저 받아 둔다 — 시세 응답이 늦어도 아래 나이 판정이 나중이게
    age = W._now_ms() - ev["t"]
    if not 0 <= age <= FRESH_MS:
        return False, f"진입 시각에서 {age / 60_000:.0f}분 지남 — 쫓지 않음"
    p = PL.live_params(db, PL.FAM_I4)
    if p.get("stop", True) != stop:
        return False, "손절 설정이 방금 바뀜 — 이번 신호는 건너뜀"
    return PL.open_live(db, sym, ev, p, price_now=px, fam=PL.FAM_I4)


def run_pump_flip_i4_live_once() -> dict:
    from sqlalchemy import select
    from app.core.redis_client import get_redis_client
    from app.models.pump_flip_trade import PumpFlipTrade as Row
    from app.services import pump_flip_live as PL
    stat: dict = {"ready": False, "why": "", "rows": 0, "opened": 0, "refused": 0, "record": {}}
    lines: list[str] = []
    r = get_redis_client()
    with SessionLocal() as db:
        live = PL.live_params(db, PL.FAM_I4)
        stop = bool(live.get("stop", True))
        stat["ready"], stat["why"], stat["stop"] = bool(live["ok"]), live["why"], stop
        try:
            stat["record"] = record(db)
        except Exception as e:                                              # noqa: BLE001 — 실적 표시는 주문과 무관
            db.rollback()
            logger.warning("[Fix544] 실적 조회 실패: %s", type(e).__name__)
        if live["ok"]:
            from app.integrations.binance.client import BinanceClient, get_ip_ban_remaining_sec
            now = W._now_ms()
            rows = [] if get_ip_ban_remaining_sec() > 0 else db.execute(select(Row).where(
                Row.mode == ROW_MODES[stop], Row.side == "SHORT", Row.status == "OPEN",
                Row.opened_at >= W._dt(now) - timedelta(milliseconds=FRESH_MS)).order_by(Row.entry_ts, Row.id)).scalars().all()
            todo = [(x.symbol, {"type": "open", "side": "SHORT", "price": float(x.entry_price), "sl": float(x.sl_price), "tp": float(x.tp_price),
                                      "t": int(x.entry_ts), "sig_t": int(x.signal_ts)}) for x in rows if 0 <= now - int(x.entry_ts) <= FRESH_MS]
            bc = BinanceClient(api_key="", api_secret="", is_testnet=False) if todo else None      # 현재가만 — 키 없음
            for sym, ev in todo:                                            # 표식 = 종목+신호(행 번호 아님) — 손절 칸을 바꿔도 같은 신호를 두 번 사지 않는다
                try:
                    if not r.set(f"pumpflipi4:done:{sym}:{ev['sig_t']}", "1", nx=True, ex=DONE_TTL):
                        continue
                except Exception as e:                                      # noqa: BLE001 — 표식을 못 남기면 두 번 살 수 있다
                    stat["refused"] += 1
                    lines.append(f"💰 실주문 {sym} SHORT — 안 함: 중복 방지 표식 실패({type(e).__name__})")
                    continue
                stat["rows"] += 1
                try:
                    ok, why = PL.with_open_lock(r, lambda: _order(db, bc, PL, sym, ev, stop))
                except Exception as e:                                      # noqa: BLE001 — 한 종목 실패가 다음 종목을 막지 않게
                    db.rollback()
                    ok, why = False, f"오류 {type(e).__name__} — 사람 확인 필요"
                    logger.error("[Fix544] %s 실주문 오류", sym, exc_info=True)
                stat["opened" if ok else "refused"] += 1
                lines.append(f"💰 실주문 {sym} SHORT — {'진입 ' + why if ok else '안 함: ' + why}")
        if lines:
            try:
                from app.services.notification_service import NotificationService
                NotificationService(db).send_system_alert(title="🎯 급등 정점 지표 합의 (실주문)", body="\n".join(lines + [record_text(stat["record"])]))
                db.commit()
            except Exception as e:                                          # noqa: BLE001
                logger.warning("[Fix544] 텔레그램 실패: %s", type(e).__name__)
    try:
        r.setex(LAST_KEY, DONE_TTL, json.dumps({"at": W._now_ms(), **stat}))
    except Exception:                                                       # noqa: BLE001
        pass
    return stat
