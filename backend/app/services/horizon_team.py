"""🧭 Fix 608 기간별 팀 가상 계좌 (2027-01-01 사장님 「단기 중기 장기 초장기 전략으로 …」 · 「가상 계좌 하나로 묶어서 개발하고 시험해줘」).

🚫 주문 없음 · DB 쓰기 없음. 이미 쌓이는 가상 기록을 시간 순서로 매번 처음부터 다시 계산해 계좌 하나로 보여 준다(따로 저장한 잔액이 없어 어긋날 것이 없다).
  단기 = Fix 606 극단 급등 LONG(최대 48시간) · 중기 = Fix 607 SHORT + LONG 뒤집기(최대 7일) · 장기·초장기 = Fix 603 8개 로직 묶음(하루 한 번 · 1배).
  단기·중기는 거래 하나에 확정 잔액의 2%, 각각 최대 10개. 묶음은 그 날 0시 확정 잔액 전체에 하루 수익률을 곱한다.
  근거: scripts/entry_condition_study/horizon_team_study_2027_01_01.py · horizon_team_stress (D-291). 2024~26 연 +46% · 낙폭 11.5%(2% 크기는 결과를 본 뒤 고른 것).
숫자는 Claude가 정함. 칸을 바꾸면 처음부터 다시 계산된다 — 아래 판정은 기본값으로만 본다.

사전등록 (2027-01-01 고정): 시작 = 2027-01-02 00:00 UTC 뒤에 들어간 거래와 날부터. 중간 점검 2027-03-31(판정 아님) · 판정 2027-12-31.
  통과 = 확정+평가 잔액이 이익 · 최대 낙폭(시간마다) ≤ 20% · 단기·중기·장기 중 둘 이상 이익 · 가장 번 종목 5개의 이익을 빼도 이익. 통과해도 실주문은 사장님 결정.

불변식 (tests/properties/test_pbt_horizon_team.py):
  H1 확정 잔액 = 시작 금액 + 부분별 손익의 합.   H2 기록의 순서를 섞어도 같다.   H3 앞 시각까지의 곡선은 뒤에 다시 계산해도 같다(미래를 보지 않음).
  H4 그룹마다 동시에 든 거래 ≤ 자리 수, 멈춘 뒤 새 진입 0.   H5 시작 금액을 k배 하면 모든 금액이 k배.
  H6 평가 손익 = 금액 × (방향 × 가격 변화 − 비용) 의 합 · 방향을 뒤집으면 비용만 두 번 남음 · 시세를 모르는 종목은 모두 드러냄.
"""
from __future__ import annotations

import json
import logging
from math import isfinite

logger = logging.getLogger(__name__)

D1 = 86_400_000
START = 1_798_848_000_000                    # 2027-01-02 00:00 UTC
COST = 0.2                                   # 왕복 비용 % — 열린 거래 평가에 미리 뺀다
SHORT, MID, LONG = "short", "mid", "long"
NAMES = {SHORT: "단기 · 극단 급등 LONG", MID: "중기 · 일반·극단·초극단 SHORT + LONG 뒤집기", LONG: "장기·초장기 · 8개 로직 묶음"}
GROUP = {"surge15": SHORT, "tf_s1": MID, "tf_l1": MID, "tf_s2": MID, "tf_s3": MID}
S_ON, S_CAP, S_PCT, S_SLOTS, S_LOSS = "team_enabled", "team_capital_usdt", "team_trade_pct", "team_slots", "team_loss_pct"
SETTINGS: dict[str, tuple[str, str, str]] = {
    S_ON: ("1", "1 = 시간마다 가상 잔액을 기록 | 0 = 기록 안 함. 어느 쪽이든 주문은 없음", "Claude가 정함"),
    S_CAP: ("10000", "가상 계좌의 시작 금액 USDT — 실제 돈이 아님", "Claude가 정함"),
    S_PCT: ("2", "단기·중기 거래 하나의 크기 — 그때 확정 잔액의 %(1배)", "Claude가 정함 — 시험한 값 1·2·4·6 가운데"),
    S_SLOTS: ("10", "단기·중기 각각 동시에 드는 최대 거래 수", "Claude가 정함 — 시험과 같음"),
    S_LOSS: ("20", "총 손실 한도 % — 닿으면 새 진입과 묶음을 멈춤", "Claude가 정함"),
}
LIMITS = {S_CAP: (100.0, 1e8), S_PCT: (0.1, 20.0), S_SLOTS: (1.0, 50.0), S_LOSS: (1.0, 90.0)}
SNAP, PRICE_KEY = "team:snap:", "team:prices"


def num(v) -> float | None:
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return x if isfinite(x) else None


def config(raw: dict) -> dict:
    """저장된 칸 → 계산에 쓸 값. 이상한 값은 기본값으로 바꾸고 why 에 적는다."""
    out, why = {}, []
    for key, (lo, hi) in LIMITS.items():
        x = num(SETTINGS[key][0] if raw.get(key) is None else raw[key])
        if x is None or not lo <= x <= hi or key == S_SLOTS and x != int(x):
            why.append(f"{key} 값이 이상해 기본값 사용")
            x = float(SETTINGS[key][0])
        out[key] = x
    on = str(SETTINGS[S_ON][0] if raw.get(S_ON) is None else raw[S_ON]).strip().lower()
    return {"on": on not in ("0", "off", "false", ""), "capital": out[S_CAP], "pct": out[S_PCT], "slots": int(out[S_SLOTS]), "loss_pct": out[S_LOSS], "why": " · ".join(why)}


def snap_key(cfg: dict) -> str:
    """시간별 기록은 설정마다 따로 — 칸을 바꾸면 옛 낙폭과 섞이지 않는다."""
    return f"{SNAP}{cfg['capital']:g}:{cfg['pct']:g}:{cfg['slots']}:{cfg['loss_pct']:g}"


def replay(trades: list[dict], days: dict[int, float | None], cfg: dict, start: int, now: int, halt_at: int | None = None) -> dict:
    """가상 기록 → 계좌. trades = {id, group, symbol, side, entry_t, entry, end, roi}. 같은 시각 = 청산 → 날 수익 → 새 날 기준 → 진입.

    halt_at = 평가 잔액이 한도에 닿은 것을 본 시각. 그 시각까지 들어간 거래는 그대로 두고 그 뒤부터 멈춘다(소급 취소 없음)."""
    cap = float(cfg["capital"])
    floor = cap * (1 - cfg["loss_pct"] / 100)
    ev: list[tuple] = []
    n = {g: {"closed": 0, "win": 0, "full": 0, "halted": 0, "unknown": 0, "bad": 0} for g in (SHORT, MID)}
    for x in trades:
        if x["group"] not in (SHORT, MID) or not start <= x["entry_t"] <= now:
            continue
        e = num(x["entry"])
        if e is None or e <= 0 or x["end"] is not None and x["end"] < x["entry_t"]:      # 깨진 기록은 계산에 넣지 않고 세어서 드러낸다
            n[x["group"]]["bad"] += 1
            continue
        ev.append((x["entry_t"], 3, str(x["group"]), x["id"], "open", x))
        if x["end"] is not None and x["end"] <= now:
            ev.append((x["end"], 1 if x["end"] > x["entry_t"] else 4, str(x["group"]), x["id"], "close", x))
    first, last = -(-start // D1), now // D1
    for d in range(first, last + 1):
        ev.append((d * D1, 2, "", d, "begin", None))
        if d < last:
            ev.append(((d + 1) * D1, 1, "~", d, "day", None))
    ev.sort(key=lambda e: e[:4])
    cash, parts = cap, {SHORT: 0.0, MID: 0.0, LONG: 0.0}
    held: dict = {}
    base: dict[int, float] = {}
    coins: dict[str, float] = {}
    missing: list[int] = []
    curve: list[tuple[int, float]] = []
    halted: int | None = None
    prev = start
    for t, _, _, key, kind, x in ev:
        if halted is None and cash <= floor and (t != prev or kind in ("begin", "open")):      # 같은 시각의 청산·날 수익을 모두 더한 뒤에 본다
            halted = prev
        prev = t
        if halted is None and halt_at is not None and t > halt_at:
            halted = halt_at
        if kind == "begin":
            curve.append((key, cash))
            if halted is None:
                base[key] = max(cash, 0.0)
        elif kind == "day":
            if key in base:
                r = num(days.get(key))
                if r is None or not isfinite(cash + base[key] * r):
                    missing.append(key)
                else:
                    cash += base[key] * r
                    parts[LONG] += base[key] * r
        elif kind == "open":
            g = x["group"]
            if halted is not None:
                n[g]["halted"] += 1
            elif sum(h["group"] == g for h in held.values()) >= cfg["slots"]:
                n[g]["full"] += 1
            else:
                held[key] = {**x, "usdt": max(cash, 0.0) * cfg["pct"] / 100}
        elif (h := held.pop(key, None)) is not None:
            g, r = h["group"], num(x["roi"])
            n[g]["closed"] += 1
            if r is None or not isfinite(cash + h["usdt"] * r):
                n[g]["unknown"] += 1
            else:
                p = h["usdt"] * r / 100
                cash += p
                parts[g] += p
                n[g]["win"] += p > 0
                coins[h["symbol"]] = coins.get(h["symbol"], 0.0) + p
    if halted is None and cash <= floor:
        halted = prev
    if halted is None and halt_at is not None and halt_at <= now:
        halted = halt_at
    return {"cash": cash, "parts": parts, "open": sorted(held.values(), key=lambda h: (h["entry_t"], h["id"])), "count": n, "missing": missing, "halted_at": halted, "curve": curve,
            "top": sorted(coins.items(), key=lambda c: (-c[1], c[0]))[:5]}


def unrealized(rows: list[dict], marks: dict) -> tuple[float, list[str]]:
    """(열린 거래 평가 손익 USDT — 왕복 비용을 미리 뺌, 시세를 모르는 종목). 펀딩비는 청산 때 반영된다."""
    total, miss = 0.0, []
    for h in rows:
        m, e = num(marks.get(h["symbol"])), num(h["entry"])
        if m is None or e is None or m <= 0 or e <= 0 or not isfinite(total + 2 * h["usdt"] * (m / e)):
            miss.append(h["symbol"])
            h["pnl"] = None
            continue
        h["pnl"] = h["usdt"] * (h["side"] * (m / e - 1) - COST / 100)
        total += h["pnl"]
    return total, sorted(set(miss))


def drawdown(snaps: list[dict], capital: float) -> float:
    """시간별 기록의 최대 낙폭 %. 시세가 빠진 시각은 쓰지 않는다."""
    top, dd = capital, 0.0
    for s in snaps:
        if s["miss"]:
            continue
        top = max(top, s["eq"])
        dd = max(dd, 1 - s["eq"] / top)
    return dd * 100


# ───────────── 읽기 (DB · Redis)
def load_config(db) -> dict:
    from app.services.system_settings_service import SystemSettingsService
    s = SystemSettingsService(db)
    return config({k: s.get(k) for k in SETTINGS})


def load_records(db) -> tuple[list[dict], dict[int, float | None]]:
    from datetime import timezone
    from sqlalchemy import select
    from app.models.bundle_live import BundleDay
    from app.models.pump_flip_trade import PumpFlipTrade as R
    ms = lambda v: None if v is None else int(round((v if v.tzinfo else v.replace(tzinfo=timezone.utc)).timestamp() * 1000))   # noqa: E731
    q = select(R.id, R.mode, R.symbol, R.side, R.entry_ts, R.entry_price, R.closed_at, R.roi_pct, R.status).where(R.mode.in_(list(GROUP)), R.entry_ts >= START)
    trades = [{"id": int(x[0]), "group": GROUP[x[1]], "mode": x[1], "symbol": x[2], "side": 1 if x[3] == "LONG" else -1, "entry_t": int(x[4]), "entry": float(x[5]),
               "end": ms(x[6]) if x[8] == "CLOSED" else None, "roi": num(x[7])} for x in db.execute(q)]
    days = {int(d): num(r) for d, r in db.execute(select(BundleDay.day, BundleDay.paper_ret).where(BundleDay.day >= START // D1))}
    return trades, days


def load_snaps(r, cfg: dict) -> list[dict]:
    """[{t, eq, miss}] 시간 순서. 읽지 못하면 예외 — 「기록 없음」으로 보지 않는다."""
    out = []
    for k, v in (r.hgetall(snap_key(cfg)) or {}).items():
        try:
            x = json.loads(v)
            t, eq = int(x.get("at") or k), num(x["eq"])                     # at = 실제로 잰 시각(칸 이름은 정시)
        except (TypeError, ValueError, KeyError):
            continue
        if eq is not None:
            out.append({"t": t, "eq": eq, "miss": bool(x.get("miss"))})
    return sorted(out, key=lambda s: s["t"])


def fetch_prices() -> dict[str, float]:
    """전 종목 표시가 한 번(무게 10 · 키 없음). 서버의 실시간 시세는 실제 전략이 있는 종목만 담고 있어 쓸 수 없다."""
    from app.integrations.binance.client import BinanceClient, get_ip_ban_remaining_sec
    if get_ip_ban_remaining_sec() > 0:
        return {}
    raw = BinanceClient(api_key="", api_secret="", is_testnet=False)._request("GET", "/fapi/v1/premiumIndex", signed=False, params={})
    return {x["symbol"]: p for x in raw or [] if (p := num(x.get("markPrice"))) is not None and p > 0}


def prices(r, symbols: set[str], now: int) -> dict[str, float]:
    """5분 안에 받은 시세를 화면과 기록이 나눠 쓴다. 새로 못 받으면 15분 안의 것까지만 쓰고, 그보다 오래되면 「모름」."""
    if not symbols:
        return {}
    try:
        old = json.loads(r.get(PRICE_KEY) or "{}")
        at, px = int(old.get("at") or 0), dict(old.get("px") or {})
    except (TypeError, ValueError, AttributeError):
        at, px = 0, {}
    if not 0 <= now - at <= 300_000:
        try:
            new = fetch_prices()
        except Exception as e:                                              # noqa: BLE001 — 시세를 못 받아도 확정 잔액은 보여 준다
            logger.warning("[Fix608] 시세 조회 실패: %s", type(e).__name__)
            new = {}
        if new:
            at, px = now, new
            r.setex(PRICE_KEY, 900, json.dumps({"at": at, "px": px}))
    return {s: px[s] for s in symbols if s in px} if 0 <= now - at <= 900_000 else {}


def board(db, r, now: int) -> dict:
    """화면과 시간별 기록이 함께 쓰는 지금 상태."""
    cfg = load_config(db)
    trades, days = load_records(db)
    db.rollback()                                                           # 시세를 받는 동안 DB 연결을 붙들지 않는다
    snaps = [s for s in load_snaps(r, cfg) if s["t"] <= now]
    floor = cfg["capital"] * (1 - cfg["loss_pct"] / 100)
    hit = next((s["t"] for s in snaps if not s["miss"] and s["eq"] <= floor), None)
    a = replay(trades, days, cfg, START, now, halt_at=hit)
    up, miss = unrealized(a["open"], prices(r, {h["symbol"] for h in a["open"]}, now))
    return {"cfg": cfg, "now": now, **a, "unrealized": up, "no_price": miss, "equity": a["cash"] + up, "drawdown_pct": drawdown(snaps + [{"t": now, "eq": a["cash"] + up, "miss": bool(miss)}], cfg["capital"]), "snaps": snaps}
