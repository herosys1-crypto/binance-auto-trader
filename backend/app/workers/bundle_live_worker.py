"""🧺 Fix 603 분산 묶음 실주문 워커 — 5분마다 깨어나고, 하루 한 번(UTC 01:15 = 한국 10:15 뒤) 목표를 계산해 주문한다. 기본 = 가상 성적만.

순서(실주문): 결과 모르는 주문 확인 → 장부를 거래소에 맞춤 → 손익·한도 확인 → (끄기·한도면 모두 정리) → 오늘 목표 계산 → 줄이기 → 잔량 다시 확인 → 늘리기.
안전: ① 주문 행을 먼저 저장하고 SENT 로 바꾼 뒤 보낸다 — SENT 는 절대 다시 보내지 않고 조회로만 확인 ② 묶음 장부에 있는 수량만 닫는다
③ 새로 여는 것은 계정이 묶음 전용(다른 포지션·전략 없음 · 따라 하기 꺼짐 · 차단 스위치 꺼짐)일 때만 ④ 설정을 못 읽거나 이상하면 아무 주문도 안 한다 — 단 모드를 끈 것·손실 한도에 닿은 것·이미 시작한 정리는 다른 칸과 상관없이 끝까지 한다(보호 장치가 먼저)
전면 중단(auto_trading_halt)과 별개다 — 이 묶음은 자기 모드·손실 한도로만 켜지고 꺼진다."""
from __future__ import annotations

import json
import logging
import time
from datetime import datetime, timezone
from decimal import Decimal

from sqlalchemy import select

from app.core.database import SessionLocal
from app.integrations.binance.client import BinanceAPIError, BinanceClient
from app.models.bundle_live import BundleDay, BundleOrder, BundleRun
from app.services import bundle_live as V

logger = logging.getLogger(__name__)
DAY = 86_400_000
START_MS = 75 * 60_000           # 0시 마감 뒤 다른 워커들이 붐비는 시간을 피한다 (Claude가 정함)
LAST_MS = 12 * 3_600_000         # 이 시각(UTC 12시)까지 못 하면 그날은 건너뛴다
WORK_SEC = 150                   # 한 번에 자료를 받는 최대 시간(작업 잠금 290초 안에 끝나게 — 남은 것은 5분 뒤 이어서)
LEV = 10                         # 거래소 레버리지 — 증거금만 덜 묶는다. 실제 크기는 비중 × 배수가 정한다 (Claude가 정함)
LAST_KEY, SAID_KEY = "bundle:last", "bundle:said:"


def _now() -> int:
    return int(time.time() * 1000)


def _redis():
    from app.core.redis_client import get_redis_client
    return get_redis_client()


def _note(text: str) -> None:
    """화면에 보이는 「지금 상태」 한 줄."""
    try:
        _redis().set(LAST_KEY, json.dumps({"at": _now(), "text": text}, ensure_ascii=False))
    except Exception:  # noqa: BLE001
        pass


def _say(db, key: str, title: str, body: str, *, hours: int = 20) -> None:
    """텔레그램 — 같은 내용은 하루 한 번. 실패해도 매매를 막지 않는다. 먼저 저장한다 — 알림 실패의 rollback 이 정지 사유·손익을 지우지 않게."""
    db.commit()
    try:
        if not _redis().set(SAID_KEY + key, "1", nx=True, ex=hours * 3600):
            return
    except Exception:  # noqa: BLE001 — 기록을 못 하면 알리는 쪽
        pass
    try:
        from app.services.notification_service import NotificationService
        NotificationService(db).send_system_alert(title=title, body=body)
        db.commit()
    except Exception as e:  # noqa: BLE001
        db.rollback()
        logger.warning("[Fix603] 알림 실패: %s", type(e).__name__)


def _client(acc) -> BinanceClient:
    from app.core.crypto import decrypt_text
    return BinanceClient(api_key=decrypt_text(acc.api_key_enc), api_secret=decrypt_text(acc.api_secret_enc), is_testnet=acc.is_testnet)


def _public() -> BinanceClient:
    return BinanceClient(api_key="", api_secret="", is_testnet=False)


def _why(e: BaseException) -> str:
    return f"거래소 오류 {e.code}" if isinstance(e, BinanceAPIError) and e.code is not None else type(e).__name__


# ───────────── 계정 상태
def _positions(client) -> dict[tuple[str, str], tuple[Decimal, float, Decimal]]:
    """{(종목, 방향): (수량>0, 표시가, 평가손익)} — 방향 없는(BOTH) 포지션은 그대로 BOTH."""
    rows = client.get_position_risk()
    out = {}
    for p in rows if isinstance(rows, list) else [rows]:
        q = Decimal(str(p.get("positionAmt") or 0))
        if q:
            out[(p["symbol"], str(p.get("positionSide") or "BOTH"))] = (abs(q), float(p.get("markPrice") or 0), Decimal(str(p.get("unRealizedProfit") or 0)))
    return out


def account_problem(db, acc, pos, own) -> str:
    """새로 열면 안 되는 까닭 ("" = 문제 없음). 닫는 주문은 이것과 상관없이 나간다."""
    from app.core.strategy_status import ACTIVE_LIKE
    from app.models.strategy_instance import StrategyInstance as SI
    from app.services.account_kill_switch_service import AccountKillSwitchService
    from app.services.primary_account import primary_account_id
    if acc is None or not acc.is_active or acc.is_testnet or acc.exchange_name != "binance":
        return "묶음 계정이 켜진 실계정이 아님"
    if acc.id == primary_account_id(db):
        return "주 계정은 묶음 계정으로 쓸 수 없음"
    if not acc.hedge_mode_enabled:
        return "묶음 계정이 양방향 모드가 아님"
    if acc.copy_enabled:
        return "묶음 계정의 「따라 하기」가 켜져 있음 — 꺼야 함"
    if AccountKillSwitchService(db).is_enabled(acc.id):
        return "묶음 계정의 차단 스위치가 켜져 있음"
    if db.execute(select(SI.id).where(SI.exchange_account_id == acc.id, SI.is_archived.is_(False), SI.status.in_(tuple(ACTIVE_LIKE))).limit(1)).first():
        return "묶음 계정에 다른 전략이 있음"
    for (s, d), (q, _p, _u) in pos.items():
        if q > own.get((s, d), V.ZERO) * Decimal("1.001"):
            return f"묶음 것이 아닌 포지션이 있음({s} {d})"
    return ""


def _income(db, run, client, now: int) -> None:
    """실현 손익·수수료·펀딩비를 이어서 더한다(이체는 뺀다). 최근 1분은 다음 차례에."""
    end = now - 60_000
    t, seen, total = int(run.income_ts), set(), V.ZERO
    for _ in range(20):
        if t >= end:
            break
        stop = min(end, t + 6 * DAY)
        page = client.get_income(start_time=t, end_time=stop - 1, limit=1000)
        for x in page:
            k = (x.get("tranId"), x.get("incomeType"), x.get("symbol"), x.get("time"), x.get("income"), x.get("tradeId"))
            if k in seen:
                continue
            seen.add(k)
            if x.get("incomeType") in ("REALIZED_PNL", "COMMISSION", "FUNDING_FEE", "INSURANCE_CLEAR", "DELIVERED_SETTELMENT") and x.get("asset") in (None, "", "USDT"):
                total += Decimal(str(x["income"]))
        if len(page) < 1000:
            t = stop
        else:
            last = int(page[-1]["time"])
            if last <= t:
                raise RuntimeError("손익 기록이 한 시각에 너무 많음")
            t = last                                                   # 겹치는 것은 seen 이 거른다
    else:
        if t < end:                                                    # 쪽이 남았으면 같은 시각이 갈라지지 않게 통째로 다음 차례에
            raise RuntimeError("손익 기록이 너무 많음")
    run.realized = Decimal(str(run.realized)) + total
    run.income_ts = max(t, int(run.income_ts))


# ───────────── 주문
def _apply(o, r: dict) -> None:
    st, done = str(r.get("status") or ""), Decimal(str(r.get("executedQty") or 0))
    o.filled = done
    if Decimal(str(r.get("avgPrice") or 0)) > 0:
        o.avg_price = Decimal(str(r["avgPrice"]))
    if st == "FILLED" or (st in ("CANCELED", "EXPIRED", "EXPIRED_IN_MATCH") and done > 0):
        o.status = "DONE"
    elif st in ("CANCELED", "EXPIRED", "EXPIRED_IN_MATCH", "REJECTED"):
        o.status, o.note = "REJECTED", f"거래소 {st}"


def _resolve(db, client, account_id: int, now: int) -> set[str]:
    """SENT 주문의 결과를 조회한다. 아직 모르는 종목들을 돌려준다 — 그 종목은 건드리지 않고, 새로 여는 것은 모두 미룬다."""
    unsure: set[str] = set()
    for o in db.execute(select(BundleOrder).where(BundleOrder.account_id == account_id, BundleOrder.status == "SENT").order_by(BundleOrder.id)).scalars().all():
        try:
            _apply(o, client.get_order(symbol=o.symbol, orig_client_order_id=o.client_order_id))
        except Exception as e:  # noqa: BLE001 — 못 읽으면 「모름」으로 두고 다른 주문·끄기를 계속한다
            if getattr(e, "code", None) == -2013 and now - int(o.sent_at or 0) > 120_000:   # 거래소에 그런 주문이 없다
                o.status, o.note = "LOST", "거래소에 주문이 없음"
                if db.get(BundleRun, o.run_id).stop_reason is None:     # 정리 중의 주문은 다시 맞추지 않는다(정리가 스스로 다시 닫는다)
                    _redo(db, o.run_id, o.day)
            else:
                logger.warning("[Fix603] 주문 결과 조회 실패 %s: %s", o.symbol, _why(e))
        db.commit()
        if o.status == "SENT":
            unsure.add(o.symbol)
    return unsure


def _redo(db, run_id: int, day: int) -> None:
    """그날 목표를 지금 잔량·가격으로 줄이기부터 다시 맞추게 한다."""
    row = db.execute(select(BundleDay).where(BundleDay.day == day, BundleDay.run_id == run_id)).scalar_one_or_none()
    if row is not None:
        row.status = "SHADOW"


def _reconcile(db, run, pos, unsure: set[str]) -> None:
    """거래소 수량이 장부보다 적으면(사람이 닫음·강제청산·자동 감소) 장부를 줄인다. 결과를 모르는 주문이 있는 종목은 건너뛴다."""
    for (s, d), q in V.ledger(db, run.account_id).items():
        have = pos.get((s, d), (V.ZERO,))[0]
        if have < q and s not in unsure:
            db.add(BundleOrder(run_id=run.id, account_id=run.account_id, day=_now() // DAY, symbol=s, side=d, action="CLOSE", qty=q - have, filled=q - have, status="ADJ", note="거래소에서 줄어 있음"))
    db.commit()


def _transient(e: BinanceAPIError) -> bool:
    """잠깐의 장애·차단 — 거절로 확정하지 않고 멈췄다가 다음 차례에 다시 본다."""
    return e.status_code is None or e.status_code >= 500 or e.status_code in (418, 429) or e.code in (None, -1000, -1001, -1003, -1006, -1007, -1008, -1015)


def _setup(client, symbol: str) -> None:
    try:
        client.change_margin_type(symbol=symbol, margin_type="CROSSED")
    except BinanceAPIError as e:
        if e.code != -4046:                                             # 이미 교차
            raise
    try:
        client.change_leverage(symbol=symbol, leverage=LEV)
    except BinanceAPIError as e:
        if e.locally_suppressed or _transient(e):
            raise
        client.change_leverage(symbol=symbol, leverage=5)


def _send(db, client, run) -> bool:
    """방금 만든 PENDING 을 차례로 보낸다. 네트워크가 끊기거나 차단이면 멈추고 False — 남은 것은 다음 차례에 버리고 다시 계산한다.

    받아들였지만 체결을 아직 모르는 주문이 하나라도 있으면 False(다음 단계로 가지 않는다) · 그 종목의 남은 조각은 보내지 않는다."""
    ready: set[str] = set()
    unsure: set[str] = set()
    for o in db.execute(select(BundleOrder).where(BundleOrder.run_id == run.id, BundleOrder.status == "PENDING").order_by(BundleOrder.id)).scalars().all():
        if o.symbol in unsure:
            continue
        if o.action == "OPEN" and o.symbol not in ready:
            try:
                _setup(client, o.symbol)
            except BinanceAPIError as e:
                if e.locally_suppressed or _transient(e):
                    return False
                o.status, o.note = "REJECTED", f"레버리지 설정 실패 {_why(e)}"
                db.commit()
                continue
            ready.add(o.symbol)
        o.client_order_id, o.status, o.sent_at = f"bnd{run.id}-{o.id}", "SENT", _now()
        db.commit()
        buy = (o.side == "LONG") == (o.action == "OPEN")
        try:
            _apply(o, client.place_order({"symbol": o.symbol, "side": "BUY" if buy else "SELL", "positionSide": o.side, "type": "MARKET", "quantity": format(o.qty.normalize(), "f"),
                                          "newClientOrderId": o.client_order_id, "newOrderRespType": "RESULT"}))
        except BinanceAPIError as e:
            if e.locally_suppressed:                                    # 거래소로 나가지 않았다
                o.status, o.sent_at, o.client_order_id = "PENDING", None, None
                db.commit()
                return False
            if _transient(e):
                db.commit()                                             # 닿았는지 모른다 → SENT 로 두고 다음 차례에 조회
                return False
            o.status, o.note = "REJECTED", _why(e)
        db.commit()
        if o.status == "SENT":
            unsure.add(o.symbol)
    return not unsure


def _plan(db, run, orders: list[dict], day: int) -> None:
    for o in orders:
        db.add(BundleOrder(run_id=run.id, account_id=run.account_id, day=day, symbol=o["symbol"], side=o["side"], action=o["action"], qty=o["qty"], status="PENDING", filled=0))
        db.flush()


def _drop_pending(db, run, note: str) -> int:
    """아직 안 보낸 주문을 버린다 — 옛 수량·옛 가격으로 보내지 않는다."""
    rows = db.execute(select(BundleOrder).where(BundleOrder.run_id == run.id, BundleOrder.status == "PENDING")).scalars().all()
    for o in rows:
        o.status, o.note = "EXPIRED", note
    return len(rows)


# ───────────── 오늘 목표
def _compute(today: int, held: set[str]) -> dict:
    """자료를 받아 오늘 목표를 낸다(DB 를 잡고 있지 않는다). 아직이면 NotReady."""
    from app.services import bundle_data as DT
    from app.services import bundle_logics as BL
    c, stop = _public(), time.time() + WORK_SEC
    rules = V.rules_of(c.get_exchange_info())
    syms = sorted(rules)
    if len(syms) < 100 or "BTCUSDT" not in rules:
        raise RuntimeError(f"거래 종목이 {len(syms)}개뿐")
    fund = DT.update_funding(c, syms, today, stop)
    bars = DT.fetch_bars(c, syms, today, stop)
    lost = sorted(s for s in held if s in rules and s not in bars)
    if lost:
        raise RuntimeError("보유 종목의 일봉이 없음 " + ",".join(lost[:3]))
    P = BL.panel(bars, fund, today)
    w, info = BL.targets(P)
    last = {}
    d = today // DAY
    for s in syms:                                                      # 어제 하루 펀딩비(0시 것 포함) — 가상 성적용
        h, r = fund[s]
        m = (h > (d - 1) * 24) & (h <= d * 24)
        if m.any():
            last[s] = float(r[m].sum())
    return {"weights": {s: round(v, 6) for s, v in w.items()}, "all_opens": {s: b[-1][1] for s, b in bars.items()}, "info": {**info, "symbols": len(bars)}, "funding": last}


def _today(db, day: int, held: set[str]):
    """오늘 줄(없으면 계산해 만든다). None = 아직 때가 아니거나 자료를 받는 중."""
    row = db.execute(select(BundleDay).where(BundleDay.day == day)).scalar_one_or_none()
    at = _now() - day * DAY
    if row is not None:
        return row if at <= LAST_MS else None
    if not START_MS <= at <= LAST_MS:
        return None
    db.commit()                                                         # 자료를 받는 몇 분 동안 DB 연결을 놓는다
    from app.services.bundle_data import NotReady
    try:
        x = _compute(day * DAY, held)
    except NotReady as e:
        _note(f"자료 받는 중 — {e}")
        return None
    prev = db.execute(select(BundleDay).where(BundleDay.day == day - 1)).scalar_one_or_none()
    if prev is not None and prev.paper_ret is None:
        prev.paper_ret = Decimal(str(round(V.paper_return(prev.weights, prev.opens, x["weights"], x["all_opens"], x["funding"]), 8)))
    row = BundleDay(day=day, status="SHADOW", weights=x["weights"], opens={s: x["all_opens"][s] for s in x["weights"]}, info=x["info"])
    db.add(row)
    db.commit()
    return row


# ───────────── 한 차례
def _start(db, p, acc, now: int):
    own = V.ledger(db, acc.id) if acc is not None else {}
    bad = account_problem(db, acc, {}, {})                             # 계정 종류·상태부터 — 거래소를 부르기 전에
    if not bad:
        client = _client(acc)
        bad = account_problem(db, acc, _positions(client), own)
    eq = float(client.get_account()["totalMarginBalance"]) if not bad else 0.0
    if not bad and eq < V.MIN_CAP:
        bad = f"묶음 계정 평가액이 {eq:,.0f} USDT — {V.MIN_CAP:.0f} 이상 필요"
    if bad:
        _note(f"실주문 시작 못 함 — {bad}")
        _say(db, "start", "🧺 분산 묶음을 시작하지 못했습니다", bad)
        return None
    run = BundleRun(account_id=acc.id, start_equity=Decimal(str(eq)), income_ts=now, realized=0, unrealized=0)
    db.add(run)
    db.commit()
    _say(db, f"run{run.id}", "🧺 분산 묶음 실주문 시작", f"계정 #{acc.id} · 쓸 돈 {p['capital']:,.0f} · 배수 {p['mult']:g} · 누적 손실 한도 {p['loss']:,.0f} USDT")
    return run


def run_bundle_live_once() -> None:
    with SessionLocal() as db:
        try:
            _tick(db)
        except Exception as e:  # noqa: BLE001
            db.rollback()
            logger.exception("[Fix603] 분산 묶음 실패")
            _note(f"오류 — {_why(e)}")
            _say(db, f"err{type(e).__name__}", "🧺 분산 묶음 오류", f"{_why(e)} — 5분 뒤 다시 합니다. 새 주문은 이 오류가 풀려야 나갑니다.")


def _tick(db) -> None:
    from app.models.exchange_account import ExchangeAccount
    p, now = V.params(db), _now()                                       # 설정을 못 읽으면 여기서 예외 → 아무 주문도 안 함
    day, run = now // DAY, V.active_run(db)
    if run is None:
        halted = db.execute(select(BundleRun).order_by(BundleRun.id.desc()).limit(1)).scalar_one_or_none()
        if halted is not None and halted.stop_reason == "손실 한도" and p["mode_saved"] and p["mode"] in ("off", "shadow"):
            halted.stop_reason = "손실 한도 · 끈 것 확인"                  # 꺼진 것을 이 워커가 직접 봐야 다시 켤 수 있다(같은 값을 다시 저장한 것으로는 안 풀린다)
            db.commit()
        if p["mode"] == "shadow":
            row = _today(db, day, set())
            if row is not None:
                _note("가상 성적만 기록 중(실주문 없음)")
            return
        if p["mode"] != "on":
            _note("꺼짐")
            return
        if not p["ready"]:
            _note(f"실주문 안 함 — {p['why']}")
            return
        if halted is not None and halted.stop_reason == "손실 한도":
            _note("손실 한도로 멈춤 — 다시 켜려면 모드를 꺼 저장하고, 여기 「꺼짐」이 보이면(약 5분) 다시 켜 주세요")
            return
        run = _start(db, p, db.get(ExchangeAccount, p["account_id"]), now)
        if run is None:
            return
    if not p["mode_saved"]:                                             # 켠 적이 있는데 모드 칸이 사라짐 = 알 수 없음(기본값 shadow 로 읽어 정리하지 않는다)
        p.update(mode="", ready=False, why="모드 칸이 없어짐")
    acc = db.get(ExchangeAccount, run.account_id)
    client = _client(acc)
    unsure = _resolve(db, client, run.account_id, now)
    pos = _positions(client)
    _reconcile(db, run, pos, unsure)
    own = V.ledger(db, run.account_id)
    hold = "보낸 주문의 결과를 확인하는 중" if unsure else ""              # 새로 여는 것만 미룬다 — 끄기·한도 정리는 계속
    try:
        _income(db, run, client, now)
    except Exception as e:  # noqa: BLE001 — 손익 기록을 못 읽어도 끄기·평가손실 판단은 해야 한다
        logger.warning("[Fix603] 손익 기록 실패: %s", type(e).__name__)
        hold = hold or f"손익 기록을 못 읽음({_why(e)})"
    run.unrealized = sum((pos[k][2] for k in own if k in pos), V.ZERO)
    run.checked_at = now
    pnl = float(run.realized) + float(run.unrealized)
    if run.stop_reason is None:
        if p["mode"] in ("off", "shadow"):                               # 끄기는 다른 칸이 이상해도 듣는다
            run.stop_reason = "사람이 끔"
        elif p["mode"] == "on" and p["loss"] is not None and pnl <= -p["loss"]:
            run.stop_reason = "손실 한도"
        if run.stop_reason:
            _drop_pending(db, run, run.stop_reason)
            _say(db, f"stop{run.id}", "🧺 분산 묶음을 정리합니다", f"{run.stop_reason} · 켠 뒤 손익 {pnl:+,.2f} USDT · 묶음 포지션 {len(own)}개를 시장가로 닫습니다")
    db.commit()
    if run.stop_reason:
        return _flatten(db, run, client, pos, {k: q for k, q in own.items() if k[0] not in unsure}, day, bool(unsure))
    if not p["ready"] or p["account_id"] != run.account_id:              # 설정이 이상하면 기다리던 주문도 보내지 않는다
        why = p["why"] or "켠 뒤 계정 번호가 바뀜 — 먼저 끄고 정리한 다음 바꿔 주세요"
        _note(f"주문 멈춤 — {why}")
        return _say(db, "cfg", "🧺 분산 묶음 — 설정이 이상해 주문을 멈췄습니다", f"{why}. 들고 있는 포지션은 그대로입니다. 고치거나 모드를 끄면 이어집니다.")
    bad = account_problem(db, acc, pos, own)
    if bad:
        _say(db, "bad", "🧺 분산 묶음 — 새로 사지 않습니다", f"{bad}. 들고 있는 것은 그대로 두고 줄이는 주문만 합니다.")
    if hold:
        return _note(hold)
    if _drop_pending(db, run, "못 보내 다시 계산"):
        _redo(db, run.id, day)
        db.commit()
    had = db.execute(select(BundleDay.id).where(BundleDay.day == day)).first() is not None
    row = _today(db, day, {k[0] for k in own})
    if row is None:
        return
    if row.run_id not in (None, run.id):                                # 같은 날 껐다 켜도 하루에 두 번 사지 않는다
        return _note("오늘은 앞서 켰을 때 이미 주문함 — 내일부터 주문합니다")
    if not had:                                                         # 방금 몇 분 동안 계산했다 → 설정·손익·계정을 처음부터 다시 본다
        return _tick(db)
    for phase, before, after in (("CLOSE", "SHADOW", "CLOSING"), ("OPEN", "CLOSING", "ORDERED")):
        if row.status != before:
            continue
        db.expire_all()
        if V.params(db) != p:
            return _note("설정이 바뀜 — 다음 차례에 새 설정으로 합니다")
        db.refresh(acc)                                                 # 계산·주문에 몇 분 걸렸다 → 계정·수량·가격·평가액을 다시 본다
        pos = _positions(client)
        _reconcile(db, run, pos, set())
        own = V.ledger(db, run.account_id)
        bad = account_problem(db, acc, pos, own)
        rules = V.rules_of(client.get_exchange_info())
        prices = {**{k[0]: float(v[1]) for k, v in pos.items()}, **{x["symbol"]: float(x["price"]) for x in client.get_ticker_prices() if float(x["price"]) > 0}}
        base = V.base_equity(client.get_account()["totalMarginBalance"], p["capital"])
        orders, skip = V.make_orders(row.weights, own, prices, rules, base, p["mult"], phase)
        if phase == "OPEN" and bad:
            orders = []
        _plan(db, run, orders, day)
        row.status, row.run_id, row.base = after, run.id, Decimal(str(round(base, 6)))
        row.info = {**row.info, "mult": p["mult"], phase.lower(): len(orders), "skipped": len(skip)}
        db.commit()
        if not _send(db, client, run):
            return _note("주문을 보내는 중 — 이어서 합니다")
    _note(f"새로 사지 않는 중 — {bad}" if bad else f"실주문 중 · 켠 뒤 {pnl:+,.2f} USDT")


def _flatten(db, run, client, pos, own, day: int, unsure: bool) -> None:
    """묶음 몫을 모두 닫는다. 다 닫히면 이 실행을 끝낸다."""
    if not own and unsure:
        return _note(f"정리하는 중 — {run.stop_reason} · 보낸 주문의 결과를 확인하는 중")
    if not own:
        run.stopped_at = datetime.now(timezone.utc)
        db.commit()
        _say(db, f"end{run.id}", "🧺 분산 묶음 정리 끝", f"{run.stop_reason} · 켠 뒤 손익 {float(run.realized):+,.2f} USDT (마지막 수수료는 몇 분 뒤 반영될 수 있음)")
        _note(f"정리 끝 — {run.stop_reason}")
        return
    rules = V.rules_of(client.get_exchange_info())
    _drop_pending(db, run, "못 보내 다시 계산")
    orders, skip = V.make_orders({}, own, {k[0]: v[1] for k, v in pos.items()}, rules, 0.0, 1.0, "CLOSE")
    _plan(db, run, orders, day)
    db.commit()
    if skip:
        _say(db, "stuck", "🧺 분산 묶음 — 못 닫는 포지션", "거래소에서 직접 닫아 주세요: " + ", ".join(sorted(skip))[:300])
    _send(db, client, run)
    _note(f"정리하는 중 — {run.stop_reason}")
