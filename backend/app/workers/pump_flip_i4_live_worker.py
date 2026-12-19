"""🎯 급등 정점 1번·3번 실주문 워커 — Fix 544 에서 시작 (2026-12-14 사장님 「로직으로 만들어 운영할수 있게」 · 「Fix 544 개발 진행해줘」).

판정하지 않는다 — Fix 543 그림자 워커가 방금 기록한 열린 행을 그대로 주문한다.
📐 Fix 548 (사장님 「이걸로 개발해서 자동매매를 진행해줘」): 1번(FAM_4H) = `cfm4hg2`(지표 8개 약세 첫 순간) · 3번(FAM_I4) = `cfm4hh2`(신호가 −3% + 지표 8개 약세).
  둘 다 2배 · 25% 사다리 익절 · 손실 −58% 에서 포지션 확장 한 번 · 합친 증거금 −60% 손절. 확장은 여기가 아니라 손절 판정 주기에서 한다(services/pump_flip_extend.py).
그림자 워커 바로 뒤(매시 :02·:13)에 돈다. 실주문 조건은 전부 pump_flip_live 가 본다:
  코인 종목만(Fix 550) · 모드 on + 증거금 + 손실 한도 · 가격 이탈 3% 이내 · 같은 종목 보유 없음 · 동시 상한 · 손실 차단기.
한 신호는 **두 가족을 합쳐 한 번만 산다** — 산 표식(종목+신호)을 주문 **전에** 남기고, 주문 없이 거절된 것이 확실할 때만 지운다(그때는 다른 가족이 살 수 있다).
한 가족은 한 신호를 한 번만 시도한다 — 거절된 행을 다시 쫓지 않는다. 표식을 못 남기면 주문하지 않는다.
실적(끝난 실주문 수·성공률·합)을 같이 적어 「금액 올리기 = 실제 20건 이상 · 90% 이상 · 합 플러스」를 볼 수 있게 한다(자동으로 올리지 않는다).
"""
from __future__ import annotations

import json
import logging
from datetime import timedelta

from app.core.database import SessionLocal
from app.workers import pump_flip_worker as W

logger = logging.getLogger(__name__)
ROW_MODES = {"pumpflip": "cfm4hg2", "pumpflipi4": "cfm4hh2", "pumpflipnow": "shadow"}      # Fix 548 · Fix 565 바로 진입 = 1차 그림자 행
NOW = "pumpflipnow"             # ⚡ Fix 565 1번 바로 진입 갈래 이름(표식·상태 키용 — 가족 키는 pumpflip 그대로)
FRESH_MS = 30 * 60_000          # Claude가 정함 — 진입 시각(1시간봉 시가)에서 이만큼 지나면 쫓지 않는다
DONE_TTL = 11 * 86_400           # 확인을 기다리는 가장 긴 설정(240시간 = 10일)보다 길게
LAST_KEYS = {"pumpflip": "pumpflip:order_last", "pumpflipi4": "pumpflipi4:last", NOW: "pumpflip:now_last"}      # pumpflip:last 는 4H 감시 워커 것
TITLES = {"pumpflip": "🥇 급등 정점 1번 (실주문 · 지표 확인 뒤)", "pumpflipi4": "🎯 급등 정점 3번 (실주문)", NOW: "⚡ 급등 정점 1번 (실주문 · 바로 진입)"}
REVIEW_N, REVIEW_WIN = 20, 90.0  # 사장님 12/14 「성율이 90% 이상이면」 (전에는 88)


def record(db, fam) -> dict:
    """끝난 실주문의 실적 {n, wins, sum}(반올림 전). 복제(서브계정) 행과 체결 없이 끝난 행(1단계 전 · 실현 손익 0)은 뺀다.
    전략 유형(stype)까지 맞춰 1번의 옛 방식(바로 진입·2배) 거래가 새 방식 실적에 섞이지 않게 한다."""
    from sqlalchemy import select
    from app.core.strategy_status import TERMINAL_STATUSES
    from app.models.strategy_instance import StrategyInstance as SI
    from app.models.strategy_template import StrategyTemplate as ST
    v = [float(x or 0) for x in db.execute(select(SI.realized_pnl).join(ST, ST.id == SI.strategy_template_id).where(
        ST.strategy_type == fam.stype, SI.entry_signal == fam.signal, SI.entry_origin == fam.origin, SI.copy_parent_id.is_(None), SI.current_stage >= 1, SI.realized_pnl != 0,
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
    e = d.get("extend") or {}
    how = f" · 2배·−{e['roi']:g}% 에서 {100 * e['part']:g}% 확장" if e.get("part") else ""
    if d.get("wait"):
        how += f" · 신호 뒤 실제 가격 {d['wait']:g}% 더 간 다음 진입"
    return ("실주문 준비됨" if d.get("ready") else f"실주문 안 함 — {d.get('why') or '?'}") + how + " · " + record_text(d.get("record") or {})


def _order(db, bc, PL, sym: str, ev: dict, fam) -> tuple[bool, str]:
    """잠금 안에서 부른다 — 앞 종목·잠금 대기로 늦어졌을 수 있어 나이와 준비 상태를 주문 직전에 다시 본다."""
    coin, why = PL.confirmed_coin(db, sym)                       # 🪙 Fix 550 코인만
    if not coin:
        return False, why
    px = W._last_price(bc, sym)                                  # 먼저 받아 둔다 — 시세 응답이 늦어도 아래 나이 판정이 나중이게
    age = W._now_ms() - ev["t"]
    if not 0 <= age <= FRESH_MS:
        return False, f"진입 시각에서 {age / 60_000:.0f}분 지남 — 쫓지 않음"
    return PL.open_live(db, sym, ev, PL.live_params(db, fam), price_now=px, fam=fam)


def run_pump_flip_i4_live_once() -> dict:
    """1번 바로 진입 → 1번 지표 확인 → 3번 차례로 {갈래: 결과}. 한 갈래의 실패가 다른 갈래를 막지 않는다.
    ⚡ Fix 565: 바로 진입이 먼저 — 같은 신호(종목+신호 시각)는 산 표식(pumpflipi4:done)을 먼저 남긴 쪽만 산다."""
    from app.services import pump_flip_live as PL
    out = {}
    for name, fam in ((NOW, PL.FAM_4HN), (PL.FAM_4H.key, PL.FAM_4H), (PL.FAM_I4.key, PL.FAM_I4)):
        try:
            out[name] = run_family(fam, name)
        except Exception as e:                                              # noqa: BLE001
            logger.error("[%s] 실주문 회차 실패", fam.fix, exc_info=True)
            out[name] = {"error": type(e).__name__}
    return out


def run_family(fam, name: str | None = None) -> dict:
    """name = 갈래 이름(없으면 가족 키) — 그림자 행 종류·시도 표식·상태 키·알림 제목을 가른다(같은 가족 키를 쓰는 바로 진입 갈래 때문)."""
    name = name or fam.key
    from sqlalchemy import select
    from app.core.redis_client import get_redis_client
    from app.models.pump_flip_trade import PumpFlipTrade as Row
    from app.services import pump_flip_live as PL
    stat: dict = {"ready": False, "why": "", "rows": 0, "opened": 0, "refused": 0, "record": {}}
    lines: list[str] = []
    r = get_redis_client()
    with SessionLocal() as db:
        live = PL.live_params(db, fam)
        stat["ready"], stat["why"], stat["extend"] = bool(live["ok"]), live["why"], live.get("extend")
        try:
            stat["record"] = record(db, fam)
        except Exception as e:                                              # noqa: BLE001 — 실적 표시는 주문과 무관
            db.rollback()
            logger.warning("[%s] 실적 조회 실패: %s", fam.fix, type(e).__name__)
        stat["wait"] = PL.wait_params(db)["pct"]                            # ⏳ Fix 573: 0 이 아니면 여기서는 주문하지 않는다 — pump_flip_wait_worker 가 가격을 기다렸다 산다
        if live["ok"] and not stat["wait"]:
            from app.integrations.binance.client import BinanceClient, get_ip_ban_remaining_sec
            now = W._now_ms()
            rows = [] if get_ip_ban_remaining_sec() > 0 else db.execute(select(Row).where(
                Row.mode == ROW_MODES[name], Row.side == "SHORT", Row.status == "OPEN",
                Row.opened_at >= W._dt(now) - timedelta(milliseconds=FRESH_MS)).order_by(Row.entry_ts, Row.id)).scalars().all()
            todo = [(x.symbol, {"type": "open", "side": "SHORT", "price": float(x.entry_price), "sl": float(x.sl_price), "tp": float(x.tp_price),
                                      "t": int(x.entry_ts), "sig_t": int(x.signal_ts)}) for x in rows if 0 <= now - int(x.entry_ts) <= FRESH_MS]
            bc = BinanceClient(api_key="", api_secret="", is_testnet=False) if todo else None      # 현재가만 — 키 없음
            for sym, ev in todo:
                bought = f"pumpflipi4:done:{sym}:{ev['sig_t']}"              # 산 표식 — 두 가족 공용(Fix 544 부터 같은 이름이라 배포 전에 산 신호도 막는다)
                tried, own_try = f"pumpflipi4:try:{name}:{sym}:{ev['sig_t']}", False
                try:
                    if r.get(bought):
                        continue                                            # Fix 565(Gemini): 이미 다른 갈래가 산(또는 사는 중인) 신호 — 시도 표식을 건드리지 않고 넘어간다
                    if not r.set(tried, "1", nx=True, ex=DONE_TTL):
                        continue                                            # 이 갈래는 이 신호를 이미 시도했다
                    own_try = True
                    if not r.set(bought, name, nx=True, ex=DONE_TTL):
                        r.delete(tried)                                     # Fix 565(Codex): 다른 갈래가 쥐고 있어 시도도 못 함 — 그 갈래가 거절해 풀리면 다음 회차에 다시 본다
                        continue
                except Exception as e:                                      # noqa: BLE001 — 표식을 못 남기면 두 번 살 수 있다
                    if own_try:                                             # 산 표식 오류 = 주문 시작 안 함 → 이 갈래 시도 표식도 지워 다음 회차에 다시 본다(산 표식이 실제로 남았으면 그때 NX 가 막는다)
                        try:
                            r.delete(tried)
                        except Exception:                                   # noqa: BLE001
                            pass
                    stat["refused"] += 1
                    lines.append(f"💰 실주문 {sym} SHORT — 안 함: 중복 방지 표식 실패({type(e).__name__})")
                    continue
                stat["rows"] += 1
                try:
                    ok, why = PL.with_open_lock(r, lambda: _order(db, bc, PL, sym, ev, fam))
                    if not ok:                                              # 주문 없이 거절된 것이 확실 → 다른 가족은 살 수 있다
                        r.delete(bought)
                except Exception as e:                                      # noqa: BLE001 — 한 종목 실패가 다음 종목을 막지 않게
                    db.rollback()                                           # 산 표식은 남긴다 — 나갔을 수도 있다
                    ok, why = False, f"오류 {type(e).__name__} — 사람 확인 필요"
                    logger.error("[%s] %s 실주문 오류", fam.fix, sym, exc_info=True)
                stat["opened" if ok else "refused"] += 1
                lines.append(f"💰 실주문 {sym} SHORT — {'진입 ' + why if ok else '안 함: ' + why}")
        if lines:
            try:
                from app.services.notification_service import NotificationService
                NotificationService(db).send_system_alert(title=TITLES[name], body="\n".join(lines + [record_text(stat["record"])]))
                db.commit()
            except Exception as e:                                          # noqa: BLE001
                logger.warning("[%s] 텔레그램 실패: %s", fam.fix, type(e).__name__)
    try:
        r.setex(LAST_KEYS[name], DONE_TTL, json.dumps({"at": W._now_ms(), **stat}))
    except Exception:                                                       # noqa: BLE001
        pass
    return stat
