"""🧺 Fix 603 분산 묶음 실주문 — 설정 · 목표 비중 → 주문 · 장부 (2026-12-30 사장님 「8개 로직 묶음 실매매용으로 개발하고 시험해줘」).

이 모듈은 주문을 보내지 않는다(워커가 보낸다). 켜기 = 모드 on + 계정 번호 + 쓸 돈 + 누적 손실 한도 넷이 다 있어야 한다 — 하나라도 없거나 이상하면 주문 0.
지켜야 할 것(tests/properties/test_pbt_bundle_live.py)
  1. 새 진입 뒤 총노출 ≤ 기준 금액 × 2 × 배수   2. 줄이는 주문 ≤ 지금 묶음 몫   3. 목표 0 = 남김없이 닫음   4. 한 종목은 주문 뒤 한 방향만
  5. 기준 금액 ≤ min(계정 평가액, 쓸 돈)   6. 묶음 몫(장부)보다 많은 수량은 절대 닫지 않는다(다른 포지션을 건드리지 않음)
"""
from __future__ import annotations

import math
from decimal import ROUND_DOWN, Decimal

S_MODE, S_ACC, S_CAP, S_LOSS, S_LEV = "bundle_mode", "bundle_account_id", "bundle_capital_usdt", "bundle_loss_limit_usdt", "bundle_multiplier"
SETTINGS: dict[str, tuple[str, str, str]] = {
    S_MODE: ("shadow", "off = 아무것도 안 함 | shadow = 매일 목표만 계산해 가상 성적을 남김(주문 없음) | on = 실주문. on 에서 다른 값으로 바꾸면 묶음 포지션을 모두 시장가로 정리한다", "Claude가 정함"),
    S_ACC: ("0", "묶음 전용 계정 번호 — 주 계정은 안 됨 · 「따라 하기」가 꺼져 있고 다른 포지션이 없어야 함. 0 = 실주문 안 함", "사장님이 정함 — 아직 0"),
    S_CAP: ("0", "묶음에 쓸 돈 USDT — 계정 평가액이 더 작으면 그만큼만 쓴다. 0 = 실주문 안 함", "사장님이 정함 — 아직 0"),
    S_LOSS: ("0", "켠 뒤 누적 손실 한도 USDT(실현+평가+수수료+펀딩비) — 닿으면 모두 정리하고 멈춤 · 다시 켜려면 끄고 켜기. 0 = 실주문 안 함", "사장님이 정함 — 아직 0"),
    S_LEV: ("1", "포지션 크기 배수 1~3 — 과거 시험(2021~23 / 2024~26 월평균 · 최대 낙폭): 1배 +0.9% / +1.7% · 16% · 2배 +1.5% / +3.2% · 30% · 3배 +2.0% / +4.5% · 43%", "Claude가 정함"),
}
MIN_CAP = 300.0              # 이보다 작으면 최소 주문 금액 때문에 묶음이 깨진다 (Claude가 정함)
MIN_TRADE = 0.005            # 기준 금액의 0.5% 보다 작은 조정은 건너뛴다 — 시험과 같음
MAX_GROSS = 2.0              # 배수 1 의 총노출 상한 — 시험과 같음
ZERO = Decimal("0")


def _num(raw, lo, hi):
    try:
        v = float(raw)
    except (TypeError, ValueError):
        return None
    return v if math.isfinite(v) and lo <= v <= hi else None


def params(db) -> dict:
    from app.services.system_settings_service import SystemSettingsService
    s = SystemSettingsService(db)
    raw = {k: s.get(k) for k in SETTINGS}
    get = lambda k: SETTINGS[k][0] if raw[k] is None else str(raw[k]).strip()      # noqa: E731 — 한 번도 저장 안 한 칸만 기본값 · 비워 둔 칸은 「이상함」
    acc = _num(get(S_ACC), 1, 1e9)
    p = {"mode": get(S_MODE).lower(), "account_id": int(acc) if acc and acc == int(acc) else None, "capital": _num(get(S_CAP), MIN_CAP, 1e7), "loss": _num(get(S_LOSS), 1, 1e7),
         "mult": _num(get(S_LEV), 0.1, 3)}
    why = []
    if p["account_id"] is None:
        why.append("계정 번호가 없음")
    if p["capital"] is None:
        why.append(f"쓸 돈이 없음({MIN_CAP:.0f} USDT 이상)")
    if p["loss"] is None:
        why.append("누적 손실 한도가 없음")
    elif p["capital"] is not None and p["loss"] > p["capital"]:
        why.append("손실 한도가 쓸 돈보다 큼")
    if p["mult"] is None:
        why.append("배수가 이상함")
    if p["mode"] not in ("off", "shadow", "on"):
        why.append("모드가 이상함")
    p["mode_saved"] = raw[S_MODE] is not None
    p["ready"], p["why"] = not why, " · ".join(why)
    return p


# ───────────── 거래 규칙 · 수량
def rules_of(info: dict) -> dict:
    """exchangeInfo → {종목: {step, min_qty, max_qty, min_notional}} — 거래 중인 USDT 무기한 코인만."""
    from app.services.prepump_long import is_coin
    out = {}
    for x in info.get("symbols") or []:
        if x.get("status") != "TRADING" or x.get("quoteAsset") != "USDT" or x.get("contractType") != "PERPETUAL" or not is_coin(x):
            continue
        f = {q["filterType"]: q for q in x.get("filters") or []}
        a, b, n = f.get("LOT_SIZE") or {}, f.get("MARKET_LOT_SIZE") or {}, f.get("MIN_NOTIONAL") or {}
        d = lambda q, k, z: Decimal(str(q.get(k) or z))      # noqa: E731
        step = max(d(a, "stepSize", 0), d(b, "stepSize", 0))
        mx = [v for v in (d(a, "maxQty", 0), d(b, "maxQty", 0)) if v > 0]
        if step <= 0 or not mx or floor_step(min(mx), step) <= 0:
            continue
        out[x["symbol"]] = {"step": step, "min_qty": max(d(a, "minQty", 0), d(b, "minQty", 0)), "max_qty": min(mx), "min_notional": d(n, "notional", 5)}
    return out


def floor_step(q: Decimal, step: Decimal) -> Decimal:
    return (q / step).to_integral_value(rounding=ROUND_DOWN) * step


def base_equity(margin_balance, capital) -> float:
    return max(0.0, min(float(margin_balance), float(capital)))


def make_orders(weights: dict[str, float], held: dict[tuple[str, str], Decimal], prices: dict[str, float], rules: dict, base: float, mult: float, phase: str) -> tuple[list[dict], dict[str, str]]:
    """목표 비중과 지금 묶음 몫 → 주문 목록 · 건너뛴 까닭. phase = CLOSE(줄이기만) → 결과를 거래소에서 다시 읽고 → OPEN(늘리기만).

    OPEN 은 아직 줄이지 못한 것까지 센 총노출이 상한을 넘지 않게 자르고, 반대 방향이 남아 있는 종목은 열지 않는다(LONG·SHORT 번갈아 큰 것부터).
    held = {(종목, LONG|SHORT): 수량>0} — 묶음 장부와 거래소 중 작은 쪽."""
    g = sum(abs(w) for w in weights.values())
    k = mult * (MAX_GROSS / g if g > MAX_GROSS else 1.0)
    close, opens, skip = [], [], {}
    for s in sorted(set(weights) | {q[0] for q in held}):
        w, px, ru = float(weights.get(s) or 0.0), prices.get(s), rules.get(s)
        lots = {d: held.get((s, d), ZERO) for d in ("LONG", "SHORT")}
        if ru is None or not px or not math.isfinite(px) or px <= 0:
            if any(lots.values()) or w:
                skip[s] = "거래 규칙이나 가격 없음"
            continue
        P = Decimal(str(px))
        want_side = "LONG" if w > 0 else "SHORT" if w < 0 else None
        for d in ("LONG", "SHORT"):                                 # 반대 방향·목표 없음 = 모두 닫기
            if lots[d] > 0 and d != want_side:
                close += _split(s, d, "CLOSE", lots[d], P, ru, full=True)
        if want_side is None:
            continue
        cur, want = lots[want_side], Decimal(str(abs(w) * k * base)) / P
        diff = want - cur
        usd = abs(diff) * P
        if usd < max(ru["min_notional"], Decimal(str(MIN_TRADE * base * mult))):
            if cur == 0:
                skip[s] = "너무 작아서 안 삼"
            continue
        q = floor_step(abs(diff), ru["step"])
        if q <= 0 or q < ru["min_qty"] or (diff > 0 and q * P < ru["min_notional"]):
            if cur == 0:
                skip[s] = "너무 작아서 안 삼"
            continue
        (opens if diff > 0 else close).extend(_split(s, want_side, "OPEN" if diff > 0 else "CLOSE", q, P, ru))
    if phase == "CLOSE":
        return close, skip
    stuck = {o["symbol"] for o in close if o["side"] != ("LONG" if (weights.get(o["symbol"]) or 0) > 0 else "SHORT")}
    blind = sorted(s for (s, _d), q in held.items() if q > 0 and not (prices.get(s) and math.isfinite(prices[s]) and prices[s] > 0))
    if blind:                                                       # 들고 있는 것의 크기를 모르면 상한을 셀 수 없다 → 아무것도 새로 열지 않는다
        return [], {**skip, **{s: "보유 종목의 가격을 모름 — 새로 열지 않음" for s in blind}}
    room = MAX_GROSS * mult * base - sum(float(q) * prices[s] for (s, _d), q in held.items())
    by = {d: sorted((o for o in opens if o["side"] == d and o["symbol"] not in stuck), key=lambda o: -o["usd"]) for d in ("LONG", "SHORT")}
    mixed, n = [], {"LONG": 0.0, "SHORT": 0.0}
    while by["LONG"] or by["SHORT"]:                                # 도중에 끊겨도 한쪽으로 쏠리지 않게
        d = min((x for x in by if by[x]), key=lambda x: n[x])
        o = by[d].pop(0)
        ru, P = rules[o["symbol"]], Decimal(str(prices[o["symbol"]]))
        if o["usd"] > room:
            q = floor_step(Decimal(str(max(room, 0.0))) / P, ru["step"])
            if q <= 0 or q < ru["min_qty"] or q * P < ru["min_notional"]:
                skip[o["symbol"]] = "총노출 상한"
                continue
            o = {**o, "qty": q, "usd": float(q * P)}
        room -= o["usd"]
        n[d] += o["usd"]
        mixed.append(o)
    return mixed, skip


def _split(s, side, action, q: Decimal, P: Decimal, ru, full=False) -> list[dict]:
    """한 번에 낼 수 있는 최대 수량으로 나눈다. 남김없이 닫을 때는 마지막 조각을 그대로 둔다."""
    out, mx = [], floor_step(ru["max_qty"], ru["step"])
    if mx <= 0:
        return out
    while q > 0 and len(out) < 20:
        x = min(q, mx)
        if not full and (x < ru["min_qty"] or x * P < ru["min_notional"]):
            break
        out.append({"symbol": s, "side": side, "action": action, "qty": x, "usd": float(x * P)})
        q -= x
    return out


# ───────────── 장부
def active_run(db):
    from sqlalchemy import select
    from app.models.bundle_live import BundleRun
    return db.execute(select(BundleRun).where(BundleRun.stopped_at.is_(None)).order_by(BundleRun.id.desc()).limit(1)).scalar_one_or_none()


def ledger(db, account_id: int) -> dict[tuple[str, str], Decimal]:
    """묶음이 가진 것 = 연 체결 − 닫은 체결 (거래소에서 줄어든 것은 ADJ 닫기로 반영돼 있다)."""
    from sqlalchemy import case, func, select
    from app.models.bundle_live import BundleOrder as B
    q = select(B.symbol, B.side, func.sum(case((B.action == "OPEN", B.filled), else_=-B.filled))).where(B.account_id == account_id).group_by(B.symbol, B.side)
    return {(s, d): Decimal(str(v)) for s, d, v in db.execute(q).all() if v is not None and Decimal(str(v)) > Decimal("1e-9")}


def owns(db, account_id: int, symbol: str, side: str, amt) -> bool:
    """거래소의 이 포지션이 묶음 것인가 — 고아 포지션 감시(zombie_guardian)가 부른다. 장부보다 많으면 묶음 것이 아니다.

    방금 보내 아직 결과를 모르는 열기 주문은 그만큼 더 있을 수 있다고 본다."""
    from sqlalchemy import func, select
    from app.models.bundle_live import BundleOrder as B, BundleRun
    if db.execute(select(BundleRun.id).where(BundleRun.account_id == account_id).limit(1)).scalar_one_or_none() is None:
        return False
    have = ledger(db, account_id).get((symbol, side), ZERO)
    fly = db.execute(select(func.sum(B.qty - B.filled)).where(B.account_id == account_id, B.symbol == symbol, B.side == side, B.action == "OPEN", B.status == "SENT")).scalar()
    have += Decimal(str(fly or 0))
    return have > 0 and abs(Decimal(str(amt))) <= have * Decimal("1.001")


def paper_return(w0: dict, o0: dict, w1: dict, o1: dict, funding: dict[str, float]) -> float:
    """어제 시가에 든 비중의 하루 가상 수익(배수 1) = 가격 − 펀딩 − 오늘 바꾸는 비용 0.10%. 시가가 없으면(상장폐지) 가격 변화 0."""
    r = 0.0
    now = {}
    for s, w in w0.items():
        a, b = o0.get(s), o1.get(s)
        x = float(b) / float(a) - 1 if a and b else 0.0
        r += w * x - w * funding.get(s, 0.0003 if w > 0 else 0.0)
        now[s] = w * (1 + x)
    return r - 0.001 * sum(abs(w1.get(s, 0.0) - now.get(s, 0.0)) for s in set(w1) | set(now))


def curve(rets: list[float]) -> dict:
    e = top = 1.0
    dd = 0.0
    for r in rets:
        e *= 1 + r
        top = max(top, e)
        dd = max(dd, 1 - e / top)
    return {"days": len(rets), "ret_pct": round((e - 1) * 100, 2), "dd_pct": round(dd * 100, 2)}
