"""급등 정점 SHORT · 돌파 LONG 그림자 워커 (D-148 · 2026-12-01). 주문 없음 — 가상 기록만.
🥇 Fix 547: 여기서 하던 「신호 즉시 실주문」(Fix 501)은 없앴다 — 1번 실주문은 지표 확인 뒤 pump_flip_i4_live_worker 가 낸다.

15분마다(15분봉 마감 1분 뒤):
  1. 모드 `pumpflip_mode` (off | shadow, 기본 shadow). on 은 없다 — 실주문은 그림자 판정 뒤 사장님 결정으로 따로 만든다.
  2. IP 차단 중이면 나가기 전에 끊는다(외부 API 표준 A6) — 종목마다 요청 전에 다시 본다.
  3. 24h 티커 1회(무게 40) → 24h +30% 이상 또는 고가/저가 1.5배 이상 종목을 3일 무장. 티커가 실패해도 이미 상태가 있는 종목은 계속 판정.
  4. 상태(WATCH·포지션)가 있는 종목은 전부, 무장만 된 IDLE 종목은 돌아가며 IDLE_CAP 개(평소엔 전부).
     새 4H 마감·15분봉을 **시간순으로 섞어** 처리 — 정지 뒤 밀린 봉도 순서대로(15분봉은 최대 15일치).
     🪙 Fix 550: 코인 종목만 — 주식형(주식 병합 = 가짜 급등)은 무장에서 뺀다. 1번·3번 실주문도 같은 신호에서 나온다.
  5. 사건 → pump_flip_trades 행(유니크 = 종목·방향·진입 시각) · 텔레그램 한 줄(`pumpflip_telegram`).
판정은 전부 app/services/pump_flip.py (순수 함수). 상태 = Redis `pumpflip:state:{sym}` (15일).
병렬 실행은 scheduler 의 guarded_job 분산 잠금 + max_instances=1 로 막는다.
"""
from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.core.database import SessionLocal
from app.core.redis_client import get_redis_client
from app.services import pump_flip as PF

logger = logging.getLogger(__name__)
H4 = 4 * 3_600_000
M15 = 15 * 60_000
ARM_TTL = 3 * 86_400
STATE_TTL = 15 * 86_400
IDLE_CAP = 150          # 무장 IDLE 종목은 새 4H 마감 때만 봉을 받는다(종목당 4시간에 무게 2) — 사실상 전부
ARM_CHG_PCT = 30.0
ARM_RANGE = 1.5
BARS_4H = 200            # 연구 자료와 같은 지표 길이
MAX_15M = 1440           # 15일


class Banned(Exception):
    """IP 차단 — 이번 회차 전체를 멈춘다."""


def _k_state(sym: str) -> str: return f"pumpflip:state:{sym}"
def _k_arm(sym: str) -> str: return f"pumpflip:arm:{sym}"


def _now_ms() -> int:
    return int(datetime.now(timezone.utc).timestamp() * 1000)


def _dt(ms: int) -> datetime:
    return datetime.fromtimestamp(ms / 1000, timezone.utc)


def _rows_to_bars(rows: list, iv_ms: int, now_ms: int) -> list[dict]:
    """거래소 kline 행 → 마감된 봉만 (진행 중 봉 제외), 시각 오름차순·중복 제거."""
    out: dict[int, dict] = {}
    for r in rows or []:
        t = int(r[0])
        if t + iv_ms > now_ms:
            continue
        out[t] = {"t": t, "o": float(r[1]), "h": float(r[2]), "l": float(r[3]), "c": float(r[4])}
    return [out[t] for t in sorted(out)]


def _judge_bars(rows: list, iv_ms: int, now_ms: int, name: str) -> list[dict]:
    """마감 봉 판정(4H·1h·일봉)에 쓸 봉. 최신 마감 봉이 확정된 채로 온 응답이 아니면 [] — 이번 회차는 판정하지 않고 커서도 그대로.
    Fix 582: 봉은 그 뒤의 봉이 응답에 있어야 확정이다. 마감 직전에 만들어진 응답(공용 캐시에 4H 3분 보관)은 마지막 봉이
    덜 찬 값인데 시각만 보면 「방금 마감된 봉」과 같아서, 잘못된 종가로 신호·진입을 판정하고 다시 보지 않았다."""
    cur = now_ms // iv_ms * iv_ms
    bars = _rows_to_bars(rows, iv_ms, now_ms)
    if not bars or bars[-1]["t"] != cur - iv_ms:
        return []
    if not any(int(r[0]) >= cur for r in rows):
        logger.info("[pumpflip] %s 마감 직전에 만들어진 응답 — 덜 찬 봉이라 이번 회차 판정 보류", name)
        return []
    return bars


def _contiguous(bars: list[dict], iv_ms: int) -> bool:
    return all(bars[k]["t"] - bars[k - 1]["t"] == iv_ms for k in range(1, len(bars)))


def _setting(db, key: str, default: str) -> str:
    from app.services.system_settings_service import SystemSettingsService
    v = SystemSettingsService(db).get(key)
    return default if v in (None, "") else str(v).strip()


def _params(db) -> PF.Params:
    raw = _setting(db, "pumpflip_params", "")
    try:
        d = json.loads(raw) if raw else None
    except ValueError:
        d = None
    return PF.Params.from_dict(d if isinstance(d, dict) else None)


def _armed_from_tickers(tickers: list) -> list[str]:
    out = []
    for t in tickers or []:
        sym = str(t.get("symbol", ""))
        if not sym.endswith("USDT"):
            continue
        try:
            chg = float(t.get("priceChangePercent") or 0)
            hi, lo = float(t.get("highPrice") or 0), float(t.get("lowPrice") or 0)
        except (TypeError, ValueError):
            continue
        if chg >= ARM_CHG_PCT or (lo > 0 and hi / lo >= ARM_RANGE):
            out.append(sym)
    return out


def _last_price(bc, sym: str) -> float | None:
    """주문 직전 현재가(공개 시세 · 무게 1). 실패면 None → 실주문 안 함."""
    try:
        t = bc.get_24hr_ticker(symbol=sym)
        if isinstance(t, list):
            t = t[0] if t else None
        v = float((t or {}).get("lastPrice") or 0)
        return v if v > 0 else None
    except Exception:  # noqa: BLE001
        return None


def _fetch_15m(fetch, sym: str, start: int, last15: int, now_ms: int) -> tuple[list[dict], int]:
    """15분봉 요청(시작·15일 상한 규칙은 한 곳) → (last15 뒤의 확정된 마감 봉, 어디까지 확인됐나).
    Fix 579: 진행 중 봉까지 왔으면 다 온 것 = now_ms — 사이 빈 곳은 거래소에 봉이 없는 것.
    안 왔으면 오류 없이 묵은 응답이다. 그 마지막 봉은 만들어지던 중의 값일 수 있어(고가·저가·종가가 덜 찬 봉) 쓰지 않고,
    그 봉 시작까지만 확인된 것으로 본다(빈 응답이면 last15 봉의 끝). 남은 봉은 다음 회차가 다시 받는다."""
    start = max(start, now_ms - MAX_15M * M15)
    limit = min(1500, max(2, (now_ms - start) // M15 + 2))
    rows = fetch(sym, "15m", int(limit), int(start))
    bars = [b for b in _rows_to_bars(rows, M15, now_ms) if b["t"] > last15]
    if any(int(r[0]) == now_ms // M15 * M15 for r in rows or []):
        return bars, now_ms
    tail = bars.pop()["t"] if bars else 0
    return bars, max(tail, last15 + M15)


def process_symbol(sym: str, st: dict, fetch, now_ms: int, p: PF.Params, info: dict | None = None) -> tuple[dict, list[dict]]:
    """한 종목 처리 (네트워크는 fetch(sym, interval, limit, start_ms) 만). 4H 마감과 15분봉을 시간순으로 섞어 넣는다.
    info(선택 · Fix 506 감시 표): 4H 지표를 계산한 회차면 near(다음 신호까지 사전 조건)·c(마지막 종가)를 채운다 — 판정과 무관."""
    events: list[dict] = []
    st = dict(st)
    last4 = int(st.pop("last4", 0) or 0)        # 판정 함수는 이 두 키를 모른다 — 워커가 따로 들고 다닌다
    last15 = int(st.pop("last15", 0) or 0)

    def done(s: dict) -> tuple[dict, list[dict]]:
        s = dict(s)
        s["last4"], s["last15"] = last4, last15
        return s, events

    in_pos = st.get("mode") in ("SHORT", "LONG")
    cur4 = now_ms // H4 * H4
    new4 = last4 < cur4 - H4
    b4: list[dict] = []
    todo4: list[int] = []
    if new4:
        bars4 = _judge_bars(fetch(sym, "4h", BARS_4H, None), H4, now_ms, f"{sym} 4h")
        if bars4:                                     # 최신 마감 봉이 확정돼 와야 판정 (과거 빈 봉은 거래소에 없는 것 — 기다려도 안 온다)
            if not _contiguous(bars4, H4):
                logger.info("[pumpflip] %s 4H 봉 사이 빈 곳 — 있는 봉으로 판정", sym)
            b4 = PF.indicators(bars4)
            if info is not None:
                try:
                    info["near"], info["c"] = PF.near_signal(b4, p), b4[-1]["c"]
                except Exception:   # noqa: BLE001 — 표시용 계산이 판정을 막지 않게
                    pass
            if last4 == 0:
                todo4 = [len(b4) - 1]           # 처음 본 종목은 마지막 마감 봉 하나만
            else:
                todo4 = [i for i, b in enumerate(b4) if b["t"] > last4]
        # 묵은·끊긴 응답이면 4H 판정은 다음 회차에(커서 그대로)
    if todo4 and not in_pos:
        # Fix 577: 마감 봉 응답이 묵은 동안 15분봉 커서가 밀린 봉보다 앞서 갔을 수 있다 → 첫 밀린 봉 마감으로 되돌린다.
        # 안 그러면 거기서 진입한 뒤의 15분봉(손절·익절)을 건너뛴다. 정상 회차는 커서가 이미 이 값 이하라 그대로.
        last15 = min(last15, b4[todo4[0]]["t"] + H4 - M15)
    need15 = in_pos or (len(todo4) > 1 and st.get("mode") == "WATCH")
    b15: list[dict] = []
    seen15 = 0                                  # Fix 579: 15분봉이 여기까지 확인됨 (묵은 응답이면 지금보다 앞)
    if need15:
        start = last15 + M15 if last15 else (b4[todo4[0]]["t"] if todo4 else now_ms - 20 * M15)
        b15, seen15 = _fetch_15m(fetch, sym, start, last15, now_ms)
        # start_time 으로 받은 응답의 빈 곳은 거래소에 봉이 없는 것(점검·거래 없음) — 기다려도 안 온다.
        # 커서를 멈추면 청산 판정이 최대 15일 멈추므로(Gemini 심판) 있는 봉으로 진행하고 기록만 남긴다.
        if b15 and (not _contiguous(b15, M15) or (last15 and b15[0]["t"] != last15 + M15)):
            logger.info("[pumpflip] %s 15분봉 빈 곳 — 있는 봉으로 청산 판정", sym)

    got15 = need15
    j = 0
    def run15(until: int | None) -> None:
        nonlocal j, st, last15, last4
        while j < len(b15) and (until is None or b15[j]["t"] + M15 <= until):
            if st.get("mode") in ("SHORT", "LONG"):
                st, ev = PF.on_15m_bar(st, b15[j], p)
                events.extend(ev)
                if ev:
                    # Fix 577: 청산 전에 마감한 봉은 보유 중이라 판정할 것이 없었다 → 본 것으로 친다. 안 그러면 마감 봉 응답이 묵어
                    # 밀린 봉을 나중에 「청산된 상태」로 다시 보며 보유 중이던 시각에 새로 진입한다.
                    last4 = max(last4, (b15[j]["t"] + M15 - 1) // H4 * H4 - H4)
            last15 = b15[j]["t"]
            j += 1

    for i in todo4:
        close_t = b4[i]["t"] + H4
        run15(close_t)                          # 이 4H 봉 마감까지의 15분봉 청산 먼저
        if st.get("mode") in ("SHORT", "LONG") and seen15 < close_t:
            # Fix 579: 이 마감 전에 청산됐는지 아직 모른다(묵은 15분봉) — 「보유 중」으로 넘기면 청산 뒤 재진입을 잃는다.
            # 이 봉부터 다음 회차에 이어 본다. 받은 봉의 청산은 위에서 이미 기록했다.
            break
        st, ev = PF.on_4h_close(st, b4[:i + 1], p)
        events.extend(ev)
        if any(e["type"] == "open" for e in ev):
            last15 = max(last15, int(st["entry_t"]) - M15)
            if not got15 and now_ms >= last15 + 2 * M15:
                # Fix 567: 회차 시작 땐 포지션이 없어 15분봉을 안 받았다 — 진입 뒤 이미 마감된 15분봉을 지금 받아 다음 마감 봉
                # 판정 전에 시간순으로 청산 판정한다(다음 회차로 미루면 같은 자료를 두 번 돌릴 때 결과가 달라지고(I5 멱등) ·
                # 끝났어야 할 그림자 행이 OPEN 으로 남아 실주문 갈래가 쫓을 수 있다 · 여러 봉 따라잡기 중 청산 뒤 재진입도 놓친다).
                # 마감된 15분봉이 없으면(정상 회차) 요청하지 않는다.
                got15 = True
                try:
                    b15, seen15 = _fetch_15m(fetch, sym, last15 + M15, last15, now_ms)
                except Exception as e:              # noqa: BLE001 — Banned 포함 (차단이면 저장 뒤 호출 쪽이 회차를 멈춘다)
                    # Fix 576: 요청이 실패해도 진입은 이번 회차에 기록한다. 이 봉까지만 처리하고 멈춘다 — 다음 회차가 진입 시각부터
                    # 순서대로 이어 본다(더 나아가면 청산 뒤 재진입을 놓친다). 청산을 확인 못 한 진입이라 실주문은 쫓지 않게 표시한다.
                    logger.warning("[pumpflip] %s 진입 뒤 15분봉 실패(%s) — 진입만 기록, 청산 판정은 다음 회차", sym, type(e).__name__)
                    next(x for x in ev if x["type"] == "open")["unchecked15"] = True
                    last4 = b4[i]["t"]
                    break
                j = 0
            if got15 and seen15 < now_ms and now_ms >= int(st["entry_t"]) + M15:
                # Fix 579: 오류는 없지만 최신 15분봉이 안 온 응답 — 이미 끝난 진입인지 모른다(요청 실패와 같은 표시, 실주문 안 함)
                next(x for x in ev if x["type"] == "open")["unchecked15"] = True
            while j < len(b15) and b15[j]["t"] <= last15:
                j += 1
        last4 = b4[i]["t"]
    run15(None)
    return done(st)


def _record(db, sym: str, ev: dict, mode: str) -> str | None:
    """사건 하나를 표에 반영하고 텔레그램 한 줄을 돌려준다(이미 있으면 None)."""
    from app.models.pump_flip_trade import PumpFlipTrade
    if ev["type"] == "open":
        row = PumpFlipTrade(mode=mode, symbol=sym, side=ev["side"], signal_ts=int(ev.get("sig_t") or ev["t"]),
                            entry_ts=int(ev["t"]), entry_price=Decimal(str(ev["price"])), sl_price=Decimal(str(ev["sl"])),
                            tp_price=Decimal(str(ev["tp"])), hi7=Decimal(str(ev["hi7"])) if ev.get("hi7") else None,
                            prior_pump=ev.get("prior"), status="OPEN", opened_at=_dt(int(ev["t"])))
        try:
            with db.begin_nested():
                db.add(row)
        except IntegrityError:
            return None
        return (f"🧪[그림자] {'🔴 SHORT' if ev['side'] == 'SHORT' else '🟢 LONG'} {sym} 진입 {ev['price']:.6g} · "
                f"손절 {ev['sl']:.6g} · 익절 {ev['tp']:.6g}")
    if ev["type"] == "close":
        row = db.execute(select(PumpFlipTrade).where(
            PumpFlipTrade.mode == mode, PumpFlipTrade.symbol == sym, PumpFlipTrade.side == ev["side"], PumpFlipTrade.entry_ts == ev["entry_t"],
            PumpFlipTrade.status == "OPEN")).scalar_one_or_none()
        if row is None:
            return None
        row.status, row.exit_price, row.exit_reason = "CLOSED", Decimal(str(ev["price"])), ev["why"]
        row.roi_pct, row.closed_at = Decimal(str(ev["roi"])), _dt(int(ev["t"]))
        return f"🧪[그림자] {ev['side']} {sym} {ev['why']} {ev['price']:.6g} · 증거금 대비 {ev['roi']:+.1f}%"
    return None


RUN_LOCK = "pumpflip:running"     # Fix 507: 정상 회차·재시도가 같은 종목을 동시에 처리하지 않게(잡 잠금은 TTL 로만 풀려 서로 못 막는다)
RUN_LOCK_TTL = {False: 600, True: 240}
MAIN_LOCK_WAIT_S = 120
RETRY_WINDOW_MS = 15 * 60_000     # 재시도는 4H 마감 15분 안에서만 (실주문 창 30분 안 · :16 정상 회차 전)
NEAR_TTL = 86_400
WATCH_TTL = 3 * 86_400


def pending_4h(st: dict, now_ms: int) -> bool:
    """Fix 507: 최신 마감 4H 를 아직 처리 안 했나(새 종목 포함) — process_symbol 의 new4 와 같은 식."""
    return int((st or {}).get("last4", 0) or 0) < now_ms // H4 * H4 - H4


# ── Fix 580: 감시가 끝난 종목의 밀린 마감 봉 ──
# 상태의 owe = 「감시 중에 마감하는 마지막 봉」의 시작 시각. 마감 봉 응답이 묵거나 회차가 빠진 사이 무장(3일)이 끝나면 종목 고르기에서 빠져
# 그 봉의 새 신호를 놓쳤다(특히 마감 경계에 청산된 종목). 커서가 owe 에 닿을 때까지만 다시 고르고, 그 봉까지만 판정한다.
def _ms(v) -> int:
    """상태에 저장된 시각. 깨진 값은 0 — 종목 고르기는 종목별 예외 처리 밖이라 한 종목이 회차 전체를 멈추지 않게."""
    try:
        return int(v or 0)
    except (TypeError, ValueError, OverflowError):
        return 0


def owed(st: dict, now_ms: int, cur: str, tf_ms: int) -> bool:
    """판정 전인 밀린 봉이 남은 IDLE 종목인가(cur = 커서 이름). 기한 = 그 봉 마감부터 무장과 같은 3일(끝내 안 오는 종목을 영원히 묻지 않게)."""
    t = _ms(st.get("owe"))
    return (st.get("mode", "IDLE") == "IDLE" and _ms(st.get(cur)) < t
            and 0 <= now_ms - (t + tf_ms) <= ARM_TTL * 1000)


def arm_end(r, key: str) -> int:
    """무장이 끝나는 시각(없으면 0). 남은 시간은 읽는 순간 기준이라 그 순간의 시각에 더한다 — 회차 시작 시각에 더하면
    앞 종목들을 처리한 시간만큼 이르게 나와, 마감 1분 남짓 뒤에 끝나는 무장의 마지막 봉을 빠뜨린다."""
    left = r.pttl(key)                      # 밀리초(Fix 583) — 초 단위 ttl 은 반올림이라 마감 앞뒤 0.5초에서 봉 하나가 갈린다
    return _now_ms() + left if isinstance(left, int) and left > 0 else 0


def settle_owed(before: dict, after: dict, watched: bool, arm_end_ms: int, now_ms: int, cur: str, tf_ms: int) -> dict:
    """회차를 마친 상태에 owe 를 적거나 지운다. 감시·보유·대기였던 종목 = 최신 마감 봉과 「무장이 끝나기 전 마지막 마감 봉」 중 뒤쪽,
    밀린 봉 때문에만 고른 종목 = 원래 그 봉(끝난 무장을 되살리지 않는다). 판정에는 쓰지 않는다."""
    st = {k: v for k, v in after.items() if k != "owe"}
    if watched or before.get("mode", "IDLE") != "IDLE":
        due = max(now_ms, arm_end_ms if watched else 0) // tf_ms * tf_ms - tf_ms
        if arm_end_ms <= 0:     # Fix 583·584: 종목을 고르는 도중 무장이 끝남(목록에서 이미 빠졌어도) — 앞 회차가 적어 둔 마지막 봉을 지우지 않는다
            due = max(due, _ms(before.get("owe")))
    else:
        due = _ms(before.get("owe"))
    # Fix 584: 무장 끝을 읽은 회차면 보유·대기 중에도 적는다 — 청산되는 회차에서 무장 끝을 못 읽어도 앞 회차의 값이 남게
    # (고르는 데는 IDLE 일 때만 쓴다 · 무장이 없는 1d 보유 종목은 그대로 안 적는다)
    if (st.get("mode", "IDLE") == "IDLE" or (watched and arm_end_ms > 0)) and _ms(st.get(cur)) < due:
        st["owe"] = due
    return st


def pay_owed(run, st: dict, now_ms: int, tf_ms: int) -> tuple[dict, list[dict]]:
    """밀린 봉 종목의 판정. run(st, now) = process_symbol. 먼저 밀린 봉이 마감한 시각의 눈으로 본다 — 감시가 끝난 뒤의 봉은 판정하지 않고,
    뒤 봉이 아직 안 왔어도 밀린 봉은 판정한다. 거기서 신호·진입이 나면(IDLE 아님) 그 상태에서 지금 시각까지 이어 본다(청산 포함).
    이어 보기가 실패하거나 최신 15분봉까지 못 본 진입은 unchecked15 — 이미 끝났을 수 있어 실주문이 쫓지 않는다(Fix 576 과 같은 표시)."""
    out, evs = run(st, _ms(st.get("owe")) + tf_ms)
    if out.get("mode", "IDLE") == "IDLE":
        return out, evs
    try:
        out, more = run(out, now_ms)
    except Exception as e:                      # noqa: BLE001 — Banned 포함. 밀린 봉 판정은 남기고 다음 회차가 이어 본다
        logger.warning("[pumpflip] 밀린 봉 판정 뒤 이어 보기 실패(%s) — 다음 회차에 이어서", type(e).__name__)
        more = None
    evs = evs + (more or [])
    if more is None or _ms(out.get("last15")) < now_ms // M15 * M15 - M15:
        for e in evs:                           # 이어 보기에서 난 진입도 똑같이(독립 검토 지적)
            if e["type"] == "open":
                e["unchecked15"] = True
    return out, evs


def _acquire(r, token: str, wait_s: float, ttl: int) -> bool:
    import time
    end = time.time() + wait_s
    while True:
        if r.set(RUN_LOCK, token, nx=True, ex=ttl):
            return True
        if time.time() >= end:
            return False
        time.sleep(2)


def _release(r, token: str) -> None:
    """자기 토큰일 때만 푼다(만료 뒤 다른 회차가 잡은 잠금을 지우지 않게)."""
    try:
        cur = r.get(RUN_LOCK)
        if (cur.decode() if isinstance(cur, bytes) else cur) == token:
            r.delete(RUN_LOCK)
    except Exception:  # noqa: BLE001 — TTL 로 풀린다
        pass


def build_board(rows: list[dict], now_ms: int, p: PF.Params) -> dict:
    """Fix 506 감시 후보 표 (순수 함수 · 표시용). rows = [{sym, st, near, c, chg24, arm_left_s}] → 정렬된 표."""
    out = []
    for x in rows:
        st = x.get("st") or {}
        mode = st.get("mode", "IDLE")
        row = {"sym": x["sym"], "mode": mode, "chg24": x.get("chg24"),
               "arm_left_h": round(x["arm_left_s"] / 3600, 1) if (x.get("arm_left_s") or 0) > 0 else None,
               "near": x.get("near"), "c": x.get("c"), "watch": None, "pos": None}
        last_sig = st.get("last_sig_t")
        row["cooldown"] = bool(mode == "IDLE" and last_sig and now_ms - int(last_sig) < p.cooldown_ms)
        if mode == "WATCH":
            hi7, c, bars = st.get("hi7"), x.get("c"), int(st.get("bars") or 0)
            row["watch"] = {"bars": bars, "hi7": hi7, "prior": bool(st.get("prior")), "sig_t": st.get("sig_t"),
                            "short_left": None if st.get("prior") else max(0, p.e3_window - bars),
                            "long_left": max(0, p.watch_bars - bars),
                            "long_gap_pct": round((hi7 / c - 1) * 100, 2) if hi7 and c else None}
        elif mode in ("SHORT", "LONG"):
            row["pos"] = {"side": mode, "entry": st.get("entry"), "sl": st.get("sl"), "tp": st.get("tp"), "entry_t": st.get("entry_t")}
        out.append(row)
    rank = {"SHORT": 0, "LONG": 0, "WATCH": 1}
    out.sort(key=lambda z: (rank.get(z["mode"], 2), -((z.get("near") or {}).get("met") or 0), -(z.get("chg24") or 0), z["sym"]))
    return {"at": now_ms, "next4": now_ms // H4 * H4 + H4, "rows": out}


def run_pump_flip_once(retry: bool = False) -> dict:
    """정상 회차(15분마다) · retry=True 는 Fix 507 4H 마감 직후 재시도(:04·:08 UTC 4시간마다 — 밀린 종목만, 티커 안 받음)."""
    stat = {"mode": None, "armed": 0, "active": 0, "events": 0, "skipped": None}
    if retry:
        stat["retry"] = True
    r = get_redis_client()
    last_key = "pumpflip:last_retry" if retry else "pumpflip:last"
    if retry and _now_ms() % H4 > RETRY_WINDOW_MS:
        stat["skipped"] = "window"
        return stat
    import uuid
    token = uuid.uuid4().hex
    if not _acquire(r, token, 0 if retry else MAIN_LOCK_WAIT_S, RUN_LOCK_TTL[retry]):
        stat["skipped"] = "locked"
        r.setex(last_key, 3 * 86_400, json.dumps({"at": _now_ms(), **stat}))
        return stat
    try:
        wrote = _run(r, stat, retry)
    finally:
        _release(r, token)
    if wrote:
        r.setex(last_key, 3 * 86_400, json.dumps({"at": _now_ms(), **stat}))
    return stat


def _run(r, stat: dict, retry: bool) -> bool:
    with SessionLocal() as db:
        mode = _setting(db, "pumpflip_mode", "shadow").lower()
        stat["mode"] = mode
        if mode not in ("shadow", "on"):
            return False
        from app.integrations.binance.client import BinanceClient, get_ip_ban_remaining_sec
        if get_ip_ban_remaining_sec() > 0:
            stat["skipped"] = "ip_ban"
            return False
        bc = BinanceClient(api_key="", api_secret="", is_testnet=False)   # 공개 시세만 — 키 없음(서명 요청 안 함)
        p = _params(db)
        tg = _setting(db, "pumpflip_telegram", "1").lower() not in ("0", "false", "off")
        chg24: dict[str, float] = {}
        if not retry:                           # 재시도는 티커를 받지 않는다(무게 0) — 이미 무장된 종목만
            try:
                tickers = bc.get_24hr_ticker()
                tickers = tickers if isinstance(tickers, list) else []
                for sym in _armed_from_tickers(tickers):
                    r.setex(_k_arm(sym), ARM_TTL, "1")
                for t in tickers:
                    try:
                        chg24[str(t.get("symbol"))] = float(t.get("priceChangePercent") or 0)
                    except (TypeError, ValueError, AttributeError):
                        pass
            except Exception as e:                  # noqa: BLE001 — 새 무장만 건너뛰고 기존 상태 종목은 계속
                stat["skipped"] = f"ticker:{type(e).__name__}"
        dec = lambda k: k.decode() if isinstance(k, bytes) else k
        # Fix 583: 회차의 시각·무장 종목·무장 끝을 한자리에서 읽는다 — 그 사이(티커)나 종목을 도는 중에 무장이 끝나면 그동안 마감한 봉을 놓쳤다
        now = _now_ms()
        armed = {dec(k).split(":", 2)[2] for k in r.scan_iter("pumpflip:arm:*")}
        ends = {s: arm_end(r, _k_arm(s)) for s in armed}
        stated = {dec(k).split(":", 2)[2] for k in r.scan_iter("pumpflip:state:*")}
        from app.services.pump_flip_live import non_coin_symbols
        drop = non_coin_symbols(db, armed)      # 🪙 Fix 550: 주식형 등은 새로 감시하지 않는다(이미 신호 대기·가상 보유 중인 것은 끝까지 본다)
        armed -= drop
        stat["non_coin"] = len(drop)

        def _load(sym):
            raw = r.get(_k_state(sym))
            try:
                return json.loads(raw) if raw else PF.new_state()
            except ValueError:
                return PF.new_state()
        loaded = {s: _load(s) for s in armed | stated}
        busy = sorted(s for s, v in loaded.items() if v.get("mode", "IDLE") != "IDLE")
        idle = sorted(s for s, v in loaded.items() if v.get("mode", "IDLE") == "IDLE" and s in armed)
        debt = sorted(s for s, v in loaded.items() if s not in armed and owed(v, now, "last4", H4))    # Fix 580
        if debt:                                # 무장 도중 비코인으로 빠진 종목을 되살리지 않는다(Fix 550)
            out = non_coin_symbols(db, set(debt))
            debt = [s for s in debt if s not in out]
        if retry:                               # 최신 마감 4H 를 아직 처리 못 한 종목만 (정상 회차가 끝냈으면 요청 0)
            busy = [s for s in busy if pending_4h(loaded[s], now)]
            idle = [s for s in idle if pending_4h(loaded[s], now)][:IDLE_CAP]
        else:
            rot = int(r.incr("pumpflip:rot") or 0) if idle else 0
            if idle:
                k = (rot * IDLE_CAP) % len(idle)
                idle = (idle[k:] + idle[:k])[:IDLE_CAP]
        order = busy + debt + idle              # 밀린 봉 종목은 무장 종목의 순환·상한을 건드리지 않는다
        stat["armed"], stat["active"] = len(armed), len(order)

        def fetch(sym, interval, limit, start_ms):
            if get_ip_ban_remaining_sec() > 0:
                raise Banned()
            if start_ms:
                return bc.get_klines(symbol=sym, interval=interval, limit=limit, start_time=start_ms) or []
            return bc.get_klines(symbol=sym, interval=interval, limit=limit) or []

        lines = []
        for sym in order:
            st0 = loaded[sym]
            info: dict = {}
            try:
                if sym in debt:
                    st, evs = pay_owed(lambda s, t: process_symbol(sym, s, fetch, t, p), st0, now, H4)
                else:
                    st, evs = process_symbol(sym, st0, fetch, now, p, info)
            except Banned:
                stat["skipped"] = "ip_ban_mid"
                break
            except Exception as e:              # noqa: BLE001 — 한 종목 실패는 상태를 바꾸지 않는다
                logger.warning("[pumpflip] %s 건너뜀: %s", sym, e)
                continue
            st = settle_owed(st0, st, sym in armed, ends.get(sym, 0), now, "last4", H4)
            for ev in evs:
                if ev["type"] == "signal":                  # 신호만 난 것도 남긴다(검증용 · 최근 500개)
                    r.lpush("pumpflip:signals", json.dumps({"sym": sym, **ev}))
                    r.ltrim("pumpflip:signals", 0, 499)
                line = _record(db, sym, ev, "shadow")         # 그림자 기록은 늘 (판정 기준과 같은 숫자)
                if line:
                    lines.append(line)
                stat["events"] += 1
            db.commit()                          # 기록 먼저 — 상태 저장이 실패해도 다음 회차 재처리는 유니크·OPEN 조건으로 무해
            r.setex(_k_state(sym), STATE_TTL, json.dumps(st))
            loaded[sym] = st
            if info.get("near") is not None:
                try:
                    r.setex(f"pumpflip:near:{sym}", NEAR_TTL, json.dumps({**info, "at": now}))
                except Exception:   # noqa: BLE001
                    pass
            if any(e.get("unchecked15") for e in evs) and get_ip_ban_remaining_sec() > 0:
                stat["skipped"] = "ip_ban_mid"           # Fix 576: 진입은 저장했고, 차단 중이니 남은 종목은 다음 회차로
                break
        if tg and lines:
            try:
                from app.services.notification_service import NotificationService
                NotificationService(db).send_system_alert(title="🧪 급등 정점 SHORT·돌파 LONG (그림자)", body="\n".join(lines))
                db.commit()
            except Exception as e:              # noqa: BLE001
                logger.warning("[pumpflip] 텔레그램 실패: %s", e)
        if not retry:
            _write_board(r, loaded, armed, chg24, now, p)
            try:                                # 🚨 Fix 508: 자동 실주문 인스턴스가 만들어졌는데 시작 안 된 채 남으면 알림(#4665 재발 감시)
                from app.services.auto_entry_start import alert_unstarted
                stat["unstarted"] = len(alert_unstarted(db, r))
            except Exception as e:              # noqa: BLE001
                logger.warning("[pumpflip] 시작 안 된 인스턴스 점검 실패: %s", e)
    return True


def _write_board(r, loaded: dict, armed: set, chg24: dict, now: int, p: PF.Params) -> None:
    """Fix 506: 감시 후보 표 스냅숏 `pumpflip:watch` — 이미 가진 값만(새 시세 요청 없음). 실패는 경고만."""
    try:
        rows = []
        for sym in sorted(s for s, v in loaded.items() if s in armed or v.get("mode", "IDLE") != "IDLE"):
            raw = r.get(f"pumpflip:near:{sym}")
            try:
                nr = json.loads(raw) if raw else {}
            except ValueError:
                nr = {}
            ttl = r.ttl(_k_arm(sym)) if sym in armed else None
            rows.append({"sym": sym, "st": loaded[sym], "near": nr.get("near"), "c": nr.get("c"),
                         "chg24": chg24.get(sym), "arm_left_s": ttl if isinstance(ttl, int) and ttl > 0 else None})
        r.setex("pumpflip:watch", WATCH_TTL, json.dumps(build_board(rows, now, p)))
    except Exception as e:  # noqa: BLE001
        logger.warning("[pumpflip] 감시 표 쓰기 실패: %s", e)


def board_summary(board: dict | None) -> str | None:
    """Fix 506: 관제실 ⓪ 줄 한 줄 요약 (순수 함수)."""
    if not board or not isinstance(board.get("rows"), list):
        return None
    rows = board["rows"]
    pos = [r["sym"] for r in rows if r.get("mode") in ("SHORT", "LONG")]
    wat = [r["sym"] for r in rows if r.get("mode") == "WATCH"]
    ready = [r["sym"] for r in rows if r.get("mode") == "IDLE" and ((r.get("near") or {}).get("met") or 0) >= 4]
    nm = lambda xs: f"{len(xs)}" + (f"({', '.join(x.removesuffix('USDT') for x in xs[:3])}{'…' if len(xs) > 3 else ''})" if xs else "")
    nxt = ""
    if board.get("next4"):
        t = datetime.fromtimestamp(int(board["next4"]) / 1000 + 9 * 3600, timezone.utc)
        nxt = f" · 다음 4H 판정 {t:%H:%M} KST"
    return f"👀 감시 {len(rows)}종목 · 보유 {nm(pos)} · 대기 {nm(wat)} · 조건 4/4 {nm(ready)}{nxt}"
