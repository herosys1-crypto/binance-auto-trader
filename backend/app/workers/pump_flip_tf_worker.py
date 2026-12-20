"""🧪 Fix 509 급등 정점 — 1시간봉·일봉 그림자 감시 가족 (2026-12-03 사장님 「그림자로 1시간봉 일봉 감시 개발해줘」).

근거: 판정·측정 「급등 정점 여러 봉 감시 연구 2026-12-03」 — 같은 정점 규칙을 1시간봉(48봉 상승 ×1.5)·일봉(×2.0)에 적용하면
180일 재생에서 4H 와 겹치지 않는 진입이 1시간봉 35번 +210 · 일봉 59번 +168. 실주문 전에 2주 그림자로 본다.

🚫 주문 없음 — 가상 기록(pump_flip_trades · mode = shadow1h / shadow1d)과 텔레그램 한 줄만.
   설정이 "on" 이어도 그림자로만 돈다(실주문은 그림자 판정 뒤 사장님 결정으로 따로 만든다).
💰 예외 = 4hx 가족(Fix 526): `live` 표식이 있는 가족만 pump_flip_live.open_live 로 — pumpflip4hx_mode on + 증거금 + 손실 한도가 모두 있을 때만
   (하나라도 없으면 그림자 그대로 · fail-closed). 1h·1d 는 그대로 주문 없음.
판정은 4H 가족과 같은 순수 함수(app/services/pump_flip.py) — 봉 길이만 tf_ms 로 넘긴다(봉 수 기준은 봉 수 그대로 = 연구와 같음).
4H 워커(pump_flip_worker)의 실주문 경로는 건드리지 않고, 공용 도우미(봉 변환·설정 읽기·무장·기록)만 가져다 쓴다.

15분마다(:06 :21 :36 :51 — 4H 워커 :01·재시도 :04·:08 과 겹치지 않게) 두 가족을 차례로:
  · 1h — 감시 종목 = 24h 티커 무장(24h +30% 또는 고가/저가 1.5배, 3일 · 12시간 ×1.5 상승은 24h 범위에 반드시 걸린다) + 상태 있는 종목.
  · 1d — 감시 종목 = 거래 중인 USDT 무기한 전 종목(exchangeInfo, 하루 캐시) — 12일 ×2 상승은 24h 티커로 못 잡는다.
         일봉 마감 직후(UTC 00:00~01:00)는 IDLE 종목 봉 조회를 하지 않는다(그 시간 서버 IP 무게가 튄다) — 포지션·WATCH 는 계속.
  · IDLE 종목은 「최신 마감 봉을 아직 처리 안 한 종목」만, 한 회차 최대 idle_cap 개(일봉 전 종목은 몇 회차에 나눠).
상태 = Redis `<접두>:state:{sym}` (15일, 회차마다 다시 씀) · 마지막 회차 `<접두>:last`.
"""
from __future__ import annotations

import json
import logging
from dataclasses import dataclass

from app.core.database import SessionLocal
from app.core.redis_client import get_redis_client
from app.services import pump_flip as PF
from app.workers import pump_flip_worker as W

logger = logging.getLogger(__name__)
H1 = 3_600_000
D1 = 86_400_000
M15 = W.M15
BARS = 200               # 4H 와 같은 지표 길이(Claude가 정함 — 1시간봉 200 = 8일, 일봉 200 = 연구 180일과 비슷)
MAX_15M = W.MAX_15M
STATE_TTL = W.STATE_TTL
ARM_TTL = W.ARM_TTL
UNIVERSE_TTL = 86_400


@dataclass(frozen=True)
class Fam:
    name: str
    interval: str
    tf_ms: int
    prefix: str
    db_mode: str             # pump_flip_trades.mode (varchar 8)
    defaults: tuple          # 파라미터 기본 덮어쓰기 ((키, 값), ...)
    universe: str            # "armed" = 24h 티커 무장 · "all" = 전 종목
    idle_cap: int            # 한 회차 IDLE 종목 최대 (Claude가 정함)
    quiet_utc: tuple | None  # IDLE 조회 쉬는 UTC 시각 [시작, 끝)
    live: str | None = None  # Fix 526: pump_flip_live.LIVE_FAMS 키 — 있으면 「on + 준비됨」 일 때 실주문

    @property
    def mode_key(self) -> str: return f"{self.prefix}_mode"
    @property
    def params_key(self) -> str: return f"{self.prefix}_params"


FAMS: dict[str, Fam] = {
    # 상승 배수 1.5 = 연구 「tf1h ×1.5」 (×1.3 과 결과 같음 — 묶는 조건은 밴드 폭·RSI)
    "1h": Fam("1h", "1h", H1, "pumpflip1h", "shadow1h", (("rise48", 1.5), ("long_max_dip", 0.30), ("short_min_drop", 0.12)), "armed", 150, None),
    # Fix 512: 일봉 LONG 은 dip 대신 brk(돌파 봉이 hi7 위 8% 초과 마감이면 안 함) — 일봉에선 dip 30% 가 좋은 LONG 을 더 버린다
    "1d": Fam("1d", "1d", D1, "pumpflip1d", "shadow1d", (("long_max_dip", 0.0), ("long_max_brk", 0.08)), "all", 130, (0, 1)),
    # 🧪 Fix 514 (2026-12-07 사장님 「둘 다 그림자로 만들어줘고 로직을 만들어 준비해줘」): 4시간봉 조건 완화 그림자.
    #   180일 재생 scripts/entry_condition_study/pump_add_study_2026_12_07.py — 상승 ×1.5 · RSI 75 · 밴드 폭 0.8 = 진입 67 → 136,
    #   합계 +921 → +1,155 (두 반기 +). LONG dip 30% 는 실주문 4H 와 같게. 값은 Claude가 정함. 감시 종목 = 4H 실주문 가족 무장 그대로.
    "4hx": Fam("4hx", "4h", W.H4, "pumpflip4hx", "shadow4x",
               (("rise48", 1.5), ("rsi", 75.0), ("width", 0.8), ("long_max_dip", 0.30)), "armed4h", 150, None, live="pumpflip4hx"),
}
LIVE_MODES_IGNORED = ("on",)   # 표시용 — live 없는 가족(1h·1d)은 "on" 도 그림자


def _k(fam: Fam, kind: str, sym: str = "") -> str:
    return f"{fam.prefix}:{kind}:{sym}" if sym else f"{fam.prefix}:{kind}"


def params_of(fam: Fam, raw: str | None) -> PF.Params:
    """가족 기본(defaults) 위에 설정 JSON 을 덮는다. 깨진 JSON·범위 밖 값은 무시(Params.from_dict)."""
    d = dict(fam.defaults)
    try:
        user = json.loads(raw) if raw else None
    except ValueError:
        user = None
    if isinstance(user, dict):
        d.update(user)
    return PF.Params.from_dict(d)


def pending(st: dict, now_ms: int, tf_ms: int) -> bool:
    """최신 마감 봉을 아직 처리 안 했나 (새 종목 포함)."""
    return int((st or {}).get("lastb", 0) or 0) < now_ms // tf_ms * tf_ms - tf_ms


def in_quiet(fam: Fam, now_ms: int) -> bool:
    if not fam.quiet_utc:
        return False
    h = (now_ms % D1) // H1
    return fam.quiet_utc[0] <= h < fam.quiet_utc[1]


def process_symbol(sym: str, st: dict, fetch, now_ms: int, p: PF.Params, fam: Fam) -> tuple[dict, list[dict]]:
    """4H 워커 process_symbol 과 같은 순서를 봉 길이 tf 로 — 새 마감 봉과 15분봉을 시간순으로 섞어 넣는다.
    네트워크는 fetch(sym, interval, limit, start_ms) 만."""
    tf = fam.tf_ms
    events: list[dict] = []
    st = dict(st)
    lastb = int(st.pop("lastb", 0) or 0)
    last15 = int(st.pop("last15", 0) or 0)
    in_pos = st.get("mode") in ("SHORT", "LONG")
    cur = now_ms // tf * tf
    b: list[dict] = []
    todo: list[int] = []
    if lastb < cur - tf:
        bars = W._judge_bars(fetch(sym, fam.interval, BARS, None), tf, now_ms, f"{sym} {fam.name}")
        if bars:                                        # 최신 마감 봉이 확정돼 와야 판정 (묵은 응답이면 다음 회차 · Fix 582)
            if not W._contiguous(bars, tf):
                logger.info("[pumpflip%s] %s 봉 사이 빈 곳 — 있는 봉으로 판정", fam.name, sym)
            b = PF.indicators(bars)
            todo = [len(b) - 1] if lastb == 0 else [i for i, x in enumerate(b) if x["t"] > lastb]
    if todo and not in_pos:
        # Fix 577: 마감 봉 응답이 묵은 동안 15분봉 커서가 밀린 봉보다 앞서 갔을 수 있다 → 첫 밀린 봉 마감으로 되돌린다.
        # 안 그러면 거기서 진입한 뒤의 15분봉(손절·익절)을 건너뛴다. 정상 회차는 커서가 이미 이 값 이하라 그대로.
        last15 = min(last15, b[todo[0]]["t"] + tf - M15)
    need15 = in_pos or (len(todo) > 1 and st.get("mode") == "WATCH")
    b15: list[dict] = []
    seen15 = 0                                  # Fix 579: 15분봉이 여기까지 확인됨 (묵은 응답이면 지금보다 앞)
    if need15:
        start = last15 + M15 if last15 else (b[todo[0]]["t"] if todo else now_ms - 20 * M15)
        b15, seen15 = W._fetch_15m(fetch, sym, start, last15, now_ms)

    got15 = need15
    j = 0

    def run15(until: int | None) -> None:
        nonlocal j, st, last15, lastb
        while j < len(b15) and (until is None or b15[j]["t"] + M15 <= until):
            if st.get("mode") in ("SHORT", "LONG"):
                st, ev = PF.on_15m_bar(st, b15[j], p)
                events.extend(ev)
                if ev:
                    # Fix 577: 청산 전에 마감한 봉은 보유 중이라 판정할 것이 없었다 → 본 것으로 친다. 안 그러면 마감 봉 응답이 묵어
                    # 밀린 봉을 나중에 「청산된 상태」로 다시 보며 보유 중이던 시각에 새로 진입한다.
                    lastb = max(lastb, (b15[j]["t"] + M15 - 1) // tf * tf - tf)
            last15 = b15[j]["t"]
            j += 1

    for i in todo:
        close_t = b[i]["t"] + tf
        run15(close_t)                                   # 이 봉 마감까지의 15분봉 청산 먼저
        if st.get("mode") in ("SHORT", "LONG") and seen15 < close_t:
            # Fix 579: 이 마감 전에 청산됐는지 아직 모른다(묵은 15분봉) — 「보유 중」으로 넘기면 청산 뒤 재진입을 잃는다.
            # 이 봉부터 다음 회차에 이어 본다. 받은 봉의 청산은 위에서 이미 기록했다.
            break
        st, ev = PF.on_4h_close(st, b[:i + 1], p, tf_ms=tf)
        events.extend(ev)
        if any(e["type"] == "open" for e in ev):         # 진입 전 15분봉으로 청산 판정하지 않게
            last15 = max(last15, int(st["entry_t"]) - M15)
            if not got15 and now_ms >= last15 + 2 * M15:
                # Fix 567: 회차 시작 땐 포지션이 없어 15분봉을 안 받았다 — 진입 뒤 이미 마감된 15분봉을 지금 받아 다음 마감 봉
                # 판정 전에 시간순으로 청산 판정한다(다음 회차로 미루면 같은 자료를 두 번 돌릴 때 결과가 달라지고(I5 멱등) ·
                # 끝났어야 할 그림자 행이 OPEN 으로 남아 실주문 갈래가 쫓을 수 있다 · 여러 봉 따라잡기 중 청산 뒤 재진입도 놓친다).
                # 마감된 15분봉이 없으면(정상 회차) 요청하지 않는다.
                got15 = True
                try:
                    b15, seen15 = W._fetch_15m(fetch, sym, last15 + M15, last15, now_ms)
                except Exception as e:              # noqa: BLE001 — Banned 포함 (차단이면 저장 뒤 호출 쪽이 회차를 멈춘다)
                    # Fix 576: 요청이 실패해도 진입은 이번 회차에 기록한다. 이 봉까지만 처리하고 멈춘다 — 다음 회차가 진입 시각부터
                    # 순서대로 이어 본다(더 나아가면 청산 뒤 재진입을 놓친다). 청산을 확인 못 한 진입이라 실주문은 쫓지 않게 표시한다.
                    logger.warning("[pumpflip%s] %s 진입 뒤 15분봉 실패(%s) — 진입만 기록, 청산 판정은 다음 회차", fam.name, sym, type(e).__name__)
                    next(x for x in ev if x["type"] == "open")["unchecked15"] = True
                    lastb = b[i]["t"]
                    break
                j = 0
            if got15 and seen15 < now_ms and now_ms >= int(st["entry_t"]) + M15:
                # Fix 579: 오류는 없지만 최신 15분봉이 안 온 응답 — 이미 끝난 진입인지 모른다(요청 실패와 같은 표시, 실주문 안 함)
                next(x for x in ev if x["type"] == "open")["unchecked15"] = True
            while j < len(b15) and b15[j]["t"] <= last15:
                j += 1
        lastb = b[i]["t"]
    run15(None)
    st["lastb"], st["last15"] = lastb, last15
    return st, events


def _universe_all(r, fam: Fam, bc) -> set[str]:
    raw = r.get(_k(fam, "universe"))
    if raw:
        try:
            return set(json.loads(raw))
        except ValueError:
            pass
    info = bc.get_exchange_info() or {}
    syms = sorted(s["symbol"] for s in info.get("symbols", [])
                  if s.get("quoteAsset") == "USDT" and s.get("contractType") == "PERPETUAL" and s.get("status") == "TRADING")
    if syms:
        r.setex(_k(fam, "universe"), UNIVERSE_TTL, json.dumps(syms))
    return set(syms)


def run_family(fam_name: str) -> dict:
    fam = FAMS[fam_name]
    stat: dict = {"fam": fam.name, "mode": None, "watch": 0, "active": 0, "events": 0, "skipped": None}
    r = get_redis_client()
    with SessionLocal() as db:
        mode = W._setting(db, fam.mode_key, "shadow").lower()
        stat["mode"] = mode
        if mode in ("off", "0", "false"):
            stat["skipped"] = "off"
            return stat
        from app.integrations.binance.client import BinanceClient, get_ip_ban_remaining_sec
        if get_ip_ban_remaining_sec() > 0:
            stat["skipped"] = "ip_ban"
            r.setex(_k(fam, "last"), 3 * 86_400, json.dumps({"at": W._now_ms(), **stat}))
            return stat
        bc = BinanceClient(api_key="", api_secret="", is_testnet=False)   # 공개 시세만 — 키 없음
        p = params_of(fam, W._setting(db, fam.params_key, ""))
        live, PL = {"ok": False, "why": "그림자"}, None
        if fam.live and mode == "on":                    # 💰 Fix 526 — 준비(증거금·손실 한도) 안 되면 ok=False = 그림자
            from app.services import pump_flip_live as PL
            live = PL.live_params(db, PL.LIVE_FAMS[fam.live])
        stat["live"] = live.get("why") or "준비됨"
        tg = W._setting(db, "pumpflip_tf_telegram", "1").lower() not in ("0", "false", "off")
        now = W._now_ms()
        dec = lambda k: k.decode() if isinstance(k, bytes) else k
        try:
            if fam.universe == "armed4h":                 # Fix 514: 4H 실주문 가족이 이미 건 무장 키를 그대로 (티커 재조회 없음)
                watch = {dec(k).split(":", 2)[2] for k in r.scan_iter("pumpflip:arm:*")}
            elif fam.universe == "armed":
                tickers = bc.get_24hr_ticker()
                for sym in W._armed_from_tickers(tickers if isinstance(tickers, list) else []):
                    r.setex(_k(fam, "arm", sym), ARM_TTL, "1")
                now = W._now_ms()                         # Fix 583: 회차의 시각은 티커 뒤, 무장 종목을 고를 때(4H 워커와 같은 이유)
                watch = {dec(k).split(":", 2)[2] for k in r.scan_iter(f"{fam.prefix}:arm:*")}
            else:
                watch = _universe_all(r, fam, bc)
        except Exception as e:                           # noqa: BLE001 — 새 감시만 건너뛰고 상태 종목은 계속
            stat["skipped"] = f"universe:{type(e).__name__}"
            now = W._now_ms()
            arm_pat = "pumpflip:arm:*" if fam.universe == "armed4h" else f"{fam.prefix}:arm:*"
            watch = {dec(k).split(":", 2)[2] for k in r.scan_iter(arm_pat)} if fam.universe in ("armed", "armed4h") else set()
        arm_key = W._k_arm if fam.universe == "armed4h" else (lambda s: _k(fam, "arm", s))
        ends = {} if fam.universe == "all" else {s: W.arm_end(r, arm_key(s)) for s in watch}   # Fix 583: 무장 끝도 고를 때 바로 · all 은 무장 없음
        stated = {dec(k).split(":", 2)[2] for k in r.scan_iter(f"{fam.prefix}:state:*")}

        def _load(sym):
            raw = r.get(_k(fam, "state", sym))
            try:
                return json.loads(raw) if raw else PF.new_state()
            except ValueError:
                return PF.new_state()
        loaded = {s: _load(s) for s in watch | stated}
        busy = sorted(s for s, v in loaded.items() if v.get("mode", "IDLE") != "IDLE")
        idle = [] if in_quiet(fam, now) else sorted(
            (s for s, v in loaded.items() if v.get("mode", "IDLE") == "IDLE" and s in watch and pending(v, now, fam.tf_ms)),
            key=lambda s: (int(loaded[s].get("lastb", 0) or 0), s))[:fam.idle_cap]   # 오래 못 본 종목부터
        debt = [] if in_quiet(fam, now) else sorted(
            s for s, v in loaded.items() if s not in watch and W.owed(v, now, "lastb", fam.tf_ms))    # Fix 580: 감시는 끝났고 밀린 봉만 남음
        order = busy + debt + idle
        stat["watch"], stat["active"] = len(watch), len(order)
        if in_quiet(fam, now):
            stat["skipped"] = "quiet_idle"

        def fetch(sym, interval, limit, start_ms):
            if get_ip_ban_remaining_sec() > 0:
                raise W.Banned()
            if start_ms:
                return bc.get_klines(symbol=sym, interval=interval, limit=limit, start_time=start_ms) or []
            return bc.get_klines(symbol=sym, interval=interval, limit=limit) or []

        lines = []
        for sym in order:
            try:
                if sym in debt:
                    st, evs = W.pay_owed(lambda s, t: process_symbol(sym, s, fetch, t, p, fam), loaded[sym], now, fam.tf_ms)
                else:
                    st, evs = process_symbol(sym, loaded[sym], fetch, now, p, fam)
            except W.Banned:
                stat["skipped"] = "ip_ban_mid"
                break
            except Exception as e:                       # noqa: BLE001 — 한 종목 실패는 상태를 바꾸지 않는다
                logger.warning("[pumpflip%s] %s 건너뜀: %s", fam.name, sym, e)
                continue
            st = W.settle_owed(loaded[sym], st, sym in watch, ends.get(sym, 0), now, "lastb", fam.tf_ms)
            closed_now = {int(e["entry_t"]) for e in evs if e["type"] == "close"}     # Fix 567: 이번 회차에 이미 끝난 진입
            for ev in evs:
                if ev["type"] == "signal":
                    r.lpush(_k(fam, "signals"), json.dumps({"sym": sym, **ev}))
                    r.ltrim(_k(fam, "signals"), 0, 499)
                line = W._record(db, sym, ev, fam.db_mode)
                if PL is not None and ev["type"] == "open" and live.get("ok") and 0 <= now - int(ev["t"]) <= 2 * M15:
                    # 💰 Fix 526: 방금 마감한 4H 봉의 진입만(밀린 옛 사건·미래 시각 사건은 쫓지 않는다) — 4H 워커와 같은 조건
                    if int(ev["t"]) in closed_now:
                        # 🛑 Fix 567(Gemini 심판): 같은 회차의 진입 뒤 15분봉에서 이미 손절·익절로 끝난 그림자 진입은 쫓지 않는다
                        lines.append(f"💰 [{fam.name}] 실주문 {sym} {ev['side']} — 안 함: 같은 회차에 이미 청산된 진입")
                    elif ev.get("unchecked15"):
                        # 🛑 Fix 576: 진입 뒤 15분봉을 못 받아 이미 끝난 진입인지 모른다 — 모르면 주문하지 않는다(다음 회차에도 다시 쫓지 않음)
                        lines.append(f"💰 [{fam.name}] 실주문 {sym} {ev['side']} — 안 함: 진입 뒤 15분봉을 다 못 받아 청산 여부 확인 불가")
                    else:
                        ok, why = PL.with_open_lock(r, lambda: PL.open_live(db, sym, ev, live, price_now=W._last_price(bc, sym),
                                                                            fam=PL.LIVE_FAMS[fam.live]))
                        lines.append(f"💰 [{fam.name}] 실주문 {sym} {ev['side']} — {'진입 ' + why if ok else '안 함: ' + why}")
                if line:
                    lines.append(f"[{fam.name}] {line}")
                stat["events"] += 1
            db.commit()                                  # 기록 먼저 — 재처리는 유니크·OPEN 조건으로 무해
            r.setex(_k(fam, "state", sym), STATE_TTL, json.dumps(st))
            if any(e.get("unchecked15") for e in evs) and get_ip_ban_remaining_sec() > 0:
                stat["skipped"] = "ip_ban_mid"           # Fix 576: 진입은 저장했고, 차단 중이니 남은 종목은 다음 회차로
                break
        if tg and lines:
            try:
                from app.services.notification_service import NotificationService
                NotificationService(db).send_system_alert(title=f"🧪 급등 정점 {fam.name} 봉 감시"
                                                          + (" (실주문 준비됨)" if live.get("ok") else " (그림자 · 주문 없음)"),
                                                          body="\n".join(lines))
                db.commit()
            except Exception as e:                       # noqa: BLE001
                logger.warning("[pumpflip%s] 텔레그램 실패: %s", fam.name, e)
    r.setex(_k(fam, "last"), 3 * 86_400, json.dumps({"at": now, **stat}))
    return stat


def run_pump_flip_tf_once() -> dict:
    out = {}
    for name in FAMS:
        try:
            out[name] = run_family(name)
        except Exception as e:                           # noqa: BLE001 — 한 가족 실패가 다른 가족을 막지 않게
            logger.warning("[pumpflip%s] 회차 실패: %s", name, e)
            out[name] = {"error": type(e).__name__}
    return out
