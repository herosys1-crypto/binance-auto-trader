"""👥 Fix 542 (2026-12-13 사장님 「이런 문제가 일어나지 않게 하는 방법도 찾아줘」) — 복제가 빠졌는지 기계가 먼저 알게 한다.

두 가지. 둘 다 **읽기·알림·기록만** — 주문·취소·전략 상태 변경은 하지 않는다(다시 넣기는 사람이 누르는 Fix 541 버튼).

  A. 진입 뒤 대조(verify_entries_once · 1분마다 별도 잡 copy_verify): 주 계정 자동 진입이 체결되고 3분 뒤,
     따라 하기를 켠 서브계정마다 **거래소 포지션**을 직접 읽어 있는지·금액이 맞는지 보고 주 전략당 한 번 텔레그램으로 알린다.
  B. 매일 점검(daily_check · KST 08:30): 서브계정마다 모의 주문(POST /fapi/v1/order/test — 거래소 문서: 매칭 엔진에 보내지 않음)과 잔액을 본다.
     키 만료·IP 제한·권한·수량 단위·양방향 설정 문제를 진입 전에 안다. 문제가 있을 때만 알린다.

불변식:
  V1 주문을 내는 함수를 부르지 않는다(거래소 호출 = 포지션·미체결·잔액 조회와 모의 주문뿐).
  V2 켜 둔 서브계정은 하나도 조용히 빠지지 않는다 — 대상에서 제외된 계정도 이유와 함께 실린다.
  V3 주 전략 하나에 완료된 대조 기록은 하나. 전송 실패는 기존 telegram_retry 잡(5분마다·1시간)이 다시 보낸다. 알림을 남기지도 못했으면 기록하지 않고 다음 분에 다시.
  V4 조회 실패를 「정상」으로 보지 않는다 — WAIT_MAX 까지 다시 해 보고 그래도 안 되면 「확인 못 함」으로 알린다.
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any

from app.services import copy_orders as CO

logger = logging.getLogger(__name__)

# 아래 숫자는 모두 Claude가 정함
MODE_KEY = "copy_verify_mode"      # all(기본: 정상도 알림) · fail(문제만) · off
AFTER = timedelta(minutes=3)       # 진입 뒤 이만큼 지나서 본다(체결·기록이 자리 잡을 시간)
WAIT_MAX = timedelta(minutes=15)   # 조회 실패·지정가 미체결이면 이때까지 다시 본다
WINDOW = timedelta(hours=2)        # 이보다 오래된 진입은 보지 않는다(나중에 켠 계정으로 옛 진입을 알리지 않게)
SIZE_TOL = Decimal("0.10")         # 계획 금액과 10% 넘게 다르면 「금액 다름」
EVENT = "COPY_VERIFIED"

OK, DONE, WAIT, BAD = "ok", "done", "wait", "bad"


def verify_mode(db: Any) -> str:
    try:
        from app.models.system_setting import SystemSetting
        row = db.get(SystemSetting, MODE_KEY)
        v = str(row.value or "").strip().lower() if row is not None else "all"
        return v if v in ("all", "fail", "off") else "all"
    except Exception:  # noqa: BLE001
        return "all"


def _utc(d: datetime) -> datetime:
    return d.replace(tzinfo=timezone.utc) if d.tzinfo is None else d


def _client(db: Any, account_id: int, make_client):
    keys = CO._keys_for(db, account_id)
    if make_client is not None:
        return make_client(keys)
    from app.integrations.binance.client import BinanceClient
    return BinanceClient(**keys)


def _d(v: Any) -> Decimal:
    return Decimal(str(v or 0))


def _f(v: Decimal) -> str:
    return format(v.normalize(), ",f")


def enabled_subs(db: Any) -> list:
    """사장님이 따라 하기를 켜 둔 실계정(주 계정 제외) — 실제 대상인지와 무관하게 전부."""
    from sqlalchemy import select
    from app.models.exchange_account import ExchangeAccount as A
    from app.services.primary_account import primary_account_id
    pid = primary_account_id(db)
    rows = db.execute(select(A).where(A.copy_enabled.is_(True), A.is_testnet.is_(False)).order_by(A.id.asc())).scalars().all()
    return [a for a in rows if a.id != pid]


def excluded_reason(db: Any, a: Any) -> str:
    """대상에서 빠진 계정의 이유(copy_targets 와 같은 조건 순서)."""
    from app.services.account_kill_switch_service import AccountKillSwitchService
    if a.exchange_name != "binance":
        return "바이낸스 계정이 아님"
    if not a.is_active:
        return "계정이 꺼져 있음"
    if not a.hedge_mode_enabled:
        return "양방향(Hedge) 모드가 아님"
    try:
        if AccountKillSwitchService(db).is_enabled(a.id):
            return "Kill-Switch 가 켜져 있음"
    except Exception:  # noqa: BLE001
        return "Kill-Switch 상태를 읽지 못함"
    return "따라 하기 비율이 비었거나 상한을 넘음"


def judge_child(child: Any, orders: list, position: dict | None) -> tuple[str, str]:
    """자식 행 + 그 주문들 + 거래소 포지션(조회 성공, 없으면 None) → (판정, 사람용 문구). 순수 함수."""
    held = abs(_d((position or {}).get("positionAmt")))
    entries = [o for o in orders if o.purpose == "ENTRY"]
    filled = [o for o in entries if _d(o.executed_qty) > 0]
    exited = sum((_d(o.executed_qty) for o in orders if o.purpose != "ENTRY"), Decimal("0"))
    if held == 0:
        if filled and exited >= sum(_d(o.executed_qty) for o in filled) * Decimal("0.99"):   # 들어간 만큼 나간 기록이 있을 때만
            return DONE, "진입했고 이미 정리됨"
        if filled:
            return WAIT, "진입은 체결됐는데 거래소에 포지션이 안 보이고 그만큼의 청산 기록이 없음"
        if any(o.status in ("NEW", "PARTIALLY_FILLED") for o in entries):
            return WAIT, "주문은 접수됐지만 아직 체결 안 됨"
        return BAD, f"포지션 없음 (상태 {child.status})"
    size = f"{_f(held)}개 @ {_f(_d(position.get('entryPrice')))}"
    if child.status in ("FAILED", "STOPPED", "COMPLETED"):
        return BAD, f"{size} 가 있는데 이 프로그램 기록은 {child.status} — 손절·익절이 안 걸릴 수 있음"
    stages = {o.stage_no for o in filled} | {1}                      # 체결된 단계들의 계획 금액 합과 비교
    want = sum((_d(p.planned_capital) for p in child.stage_plans or [] if p.stage_no in stages), Decimal("0")) * _d(child.leverage or 1)
    if want <= 0:
        return BAD, f"{size} — 계획 금액을 읽지 못해 비교 못 함"
    got = (held + exited) * _d(position.get("entryPrice"))           # 이미 청산된 몫은 더해서 비교
    if abs(got - want) > want * SIZE_TOL:
        return BAD, f"{size} — 금액 다름(계획 {_f(want.quantize(Decimal('1')))} · 실제 {_f(got.quantize(Decimal('1')))} USDT, 레버리지 포함)"
    return OK, size + (f" (일부 청산 {_f(exited)}개)" if exited > 0 else "")


def _verify_one(db: Any, parent: Any, a: Any, target_ids: set[int], make_client) -> tuple[str, str]:
    from sqlalchemy import select
    from app.models.order import Order
    from app.models.strategy_instance import StrategyInstance as SI
    child = db.execute(select(SI).where(SI.copy_parent_id == parent.id, SI.exchange_account_id == a.id)).scalars().first()
    if child is None:
        if a.id not in target_ids:
            return BAD, f"따라 하지 않음 — {excluded_reason(db, a)}"
        return BAD, "따라 한 기록이 없음 (진입 뒤에 이 계정을 켰다면 정상)"
    orders = list(db.execute(select(Order).where(Order.strategy_instance_id == child.id)).scalars())
    try:
        pos = _client(db, a.id, make_client).get_position_risk(symbol=parent.symbol)
        pos = [pos] if isinstance(pos, dict) else list(pos)
        mine = next((x for x in pos if x.get("symbol") == parent.symbol and x.get("positionSide") in (parent.side, "BOTH")
                     and _d(x.get("positionAmt")) != 0), None)
    except Exception as e:  # noqa: BLE001 — V4: 모름은 정상이 아니다
        return WAIT, f"거래소 확인 못 함 ({CO._safe_reason(e)})"
    return judge_child(child, orders, mine)


def _verify_safe(db: Any, parent_id: int, a_id: int, target_ids: set[int], make_client) -> tuple[str, str]:
    """한 계정의 오류가 다른 계정 판정을 막지 않게 계정마다 가둔다."""
    from app.models.exchange_account import ExchangeAccount
    from app.models.strategy_instance import StrategyInstance as SI
    try:
        return _verify_one(db, db.get(SI, parent_id), db.get(ExchangeAccount, a_id), target_ids, make_client)
    except Exception as e:  # noqa: BLE001
        logger.warning("[Fix542] 계정 #%s 대조 오류: %s", a_id, type(e).__name__)
        db.rollback()
        return WAIT, f"확인 중 오류 ({type(e).__name__})"


def _send(db: Any, title: str, body: str) -> bool:
    """보냈거나(SENT) 재전송 대기(FAILED — telegram_retry 잡이 다시 보냄)면 True. 알림 행도 못 남겼으면 False."""
    try:
        from app.services.notification_service import NotificationService
        n = NotificationService(db).send_system_alert(title=title, body=body)
        return getattr(n, "send_status", None) in ("SENT", "FAILED")
    except Exception as e:  # noqa: BLE001
        logger.warning("[Fix542] 알림 실패: %s", type(e).__name__)
        db.rollback()
        return False


def verify_entries_once(db: Any, *, now: datetime | None = None, make_client=None) -> dict:
    """A. 방금 체결된 주 계정 자동 진입마다 서브계정을 거래소와 대조하고 한 번 알린다."""
    from sqlalchemy import select
    from app.models.order import Order
    from app.models.risk_event import RiskEvent
    from app.models.strategy_instance import StrategyInstance as SI
    out = {"checked": 0, "bad": 0, "sent": 0}
    mode = verify_mode(db)
    if mode == "off" or not CO.mode_on(db):
        return out
    now = now or datetime.now(timezone.utc)
    seen = select(RiskEvent.strategy_instance_id).where(RiskEvent.event_type == EVENT, RiskEvent.strategy_instance_id.is_not(None))
    rows = db.execute(
        select(SI, Order).join(Order, Order.strategy_instance_id == SI.id)
        .where(SI.copy_parent_id.is_(None), Order.purpose == "ENTRY", Order.stage_no == 1, Order.status == "FILLED",
               Order.updated_at >= now - WINDOW, Order.updated_at <= now - AFTER, SI.id.not_in(seen))   # updated_at = 체결로 바뀐 때(지정가는 만든 때와 다름)
        .order_by(SI.id.asc())).all()
    done: set[int] = set()
    for parent, entry in rows:
        if parent.id in done:
            continue
        done.add(parent.id)
        try:
            if not CO.followed_parent(db, parent):                # Fix 572: 사람이 체크해 복제한 기존 방식 전략도
                continue
            subs = enabled_subs(db)
            if not subs:
                continue
            target_ids = {t.account_id for t in CO.current_targets(db)}
            res = [(a, *_verify_safe(db, parent.id, a.id, target_ids, make_client)) for a in subs]
            if any(k == WAIT for _, k, _ in res) and now - _utc(entry.updated_at) < WAIT_MAX:
                continue                                   # 다음 분에 다시
            out["checked"] += 1
            bad = [r for r in res if r[1] in (BAD, WAIT)]
            out["bad"] += len(bad)
            mark = {OK: "✅", DONE: "✅", WAIT: "⚠️", BAD: "❌"}
            lines = [f"{mark[k]} 계정 #{a.id}{' ' + a.label if a.label else ''}: {why}" for a, k, why in res]
            title = (f"👥 서브계정 따라 하기 {'확인 필요' if bad else '정상'} — 주 계정 #{parent.id} {parent.symbol} {parent.side}")
            body = f"주 계정 진입: {_f(_d(entry.executed_qty))}개 @ {_f(_d(entry.avg_price))}\n" + "\n".join(lines)
            if bad:
                body += "\n자동으로 다시 넣지 않습니다. 바이낸스 앱에서 확인하고, 거절된 건은 전략 목록의 「👥 다시 따라 넣기」로 넣을 수 있습니다."
            if bad or mode == "all":
                if not _send(db, title, body):
                    continue                               # V3: 못 보냈으면 기록하지 않음
                out["sent"] += 1
            db.add(RiskEvent(strategy_instance_id=parent.id, event_type=EVENT, severity="WARN" if bad else "INFO",
                             title=title[:200], message=body,
                             event_payload={"parent_id": parent.id, "results": [{"account_id": a.id, "result": k} for a, k, _ in res]}))
            db.commit()
        except Exception as e:  # noqa: BLE001 — 한 건 실패가 다음 건을 막지 않는다
            logger.warning("[Fix542] 대조 실패 parent=%s: %s", getattr(parent, "id", "?"), type(e).__name__)
            db.rollback()
    return out


def _sample(db: Any) -> tuple[str, str, Decimal, Decimal]:
    """모의 주문에 쓸 (종목, 방향, 레버리지, 주 계정 증거금) — 가장 최근 복제와 같은 모양. 없으면 BTCUSDT SHORT 2배 1,000."""
    from sqlalchemy import select
    from app.models.strategy_instance import StrategyInstance as SI
    from app.models.symbol import Symbol
    from app.models.system_setting import SystemSetting
    last = db.execute(select(SI).join(Symbol, Symbol.symbol == SI.symbol)
                      .where(SI.copy_parent_id.is_not(None), Symbol.status == "TRADING").order_by(SI.id.desc()).limit(1)).scalars().first()
    margin = None
    try:
        row = db.get(SystemSetting, "pumpflip_margin_usdt")
        margin = Decimal(str(row.value)) if row is not None else None
    except Exception:  # noqa: BLE001
        margin = None
    if margin is None or not margin.is_finite() or margin <= 0:
        margin = Decimal("1000")
    if last is None:
        return "BTCUSDT", "SHORT", Decimal("2"), margin
    return last.symbol, last.side, _d(last.leverage or 1), margin


def check_account(db: Any, a: Any, ratio: Decimal, sample, make_client=None) -> list[str]:
    """B. 한 계정 점검 → 문제 문구 목록(빈 목록 = 정상)."""
    from app.services.copy_accounts import copy_capital
    symbol, side, lev, margin = sample
    cap = copy_capital(margin, ratio)
    if cap is None:
        return ["따라 할 금액을 계산하지 못함(비율 확인)"]
    try:
        c = _client(db, a.id, make_client)
        bal = c.get_balance()
        pos = c.get_position_risk(symbol=symbol)
    except Exception as e:  # noqa: BLE001
        return [f"거래소 조회 실패 ({CO._safe_reason(e)}) — API 키·IP 제한 확인"]
    out = []
    avail = next((_d(b.get("availableBalance")) for b in bal or [] if b.get("asset") == "USDT"), Decimal("0"))
    need = cap * Decimal("1.05")                                     # 진입 사전 검증(PREFLIGHT)과 같은 여유
    if avail < need:
        out.append(f"잔액 부족 — 한 번 따라 하려면 약 {_f(need.quantize(Decimal('1')))} USDT 필요, 지금 쓸 수 있는 돈 {_f(avail.quantize(Decimal('0.01')))} USDT")
    pos = [pos] if isinstance(pos, dict) else list(pos or [])
    mark = next((_d(x.get("markPrice")) for x in pos if _d(x.get("markPrice")) > 0), None)
    if mark is None:
        return out + [f"{symbol} 현재가를 읽지 못해 모의 주문을 못 함"]
    qty = CO._floor_step(cap * lev / mark, CO._step_size(db, symbol))
    try:
        c.test_order({"symbol": symbol, "side": "SELL" if side == "SHORT" else "BUY", "positionSide": side,
                      "type": "MARKET", "quantity": str(qty)})   # 실제 주문(_place_stage_entry_order)과 같은 글자 모양
    except Exception as e:  # noqa: BLE001
        out.append(f"모의 주문 거절 — {symbol} {_f(qty)}개 ({CO._safe_reason(e)})")
    return out


def daily_check(db: Any, *, make_client=None) -> dict:
    """B. 매일 아침 서브계정 점검. 문제가 있을 때만 알린다."""
    out = {"accounts": 0, "problems": 0, "sent": False}
    if not CO.mode_on(db):
        return out
    targets = {t.account_id: t.ratio for t in CO.current_targets(db)}
    sample = _sample(db)
    lines = []
    for a in enabled_subs(db):
        out["accounts"] += 1
        try:
            probs = (check_account(db, a, targets[a.id], sample, make_client) if a.id in targets
                     else [f"따라 하기에서 빠져 있음 — {excluded_reason(db, a)}"])
        except Exception as e:  # noqa: BLE001 — 한 계정 오류가 다른 계정 점검을 막지 않는다
            db.rollback()
            probs = [f"점검 실패 ({type(e).__name__})"]
        out["problems"] += len(probs)
        lines += [f"❌ 계정 #{a.id}{' ' + a.label if a.label else ''}: {p}" for p in probs]
    if lines:
        out["sent"] = _send(db, f"👥 서브계정 아침 점검 — 확인 필요 {len(lines)}건",
                            "이대로면 다음 진입을 따라 하지 못할 수 있습니다.\n" + "\n".join(lines) + "\n(모의 주문으로 본 것이며 실제 주문은 내지 않았습니다.)")
        if not out["sent"]:
            raise RuntimeError("아침 점검 알림 전송 실패")       # 하루 1번 잡 표에 실패로 남게
    logger.info("[Fix542] 아침 점검 계정 %s · 문제 %s", out["accounts"], out["problems"])
    return out


def run_verify_once() -> dict:
    from app.core.database import SessionLocal
    db = SessionLocal()
    try:
        return verify_entries_once(db)
    finally:
        db.close()


def run_daily_check_once() -> dict:
    from app.core.database import SessionLocal
    db = SessionLocal()
    try:
        return daily_check(db)
    finally:
        db.close()
