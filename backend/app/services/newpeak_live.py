"""🪜 Fix 599 새 최고점 사다리 SHORT — 실주문 판정·설정 (주문은 workers/newpeak_live_worker.py).

2026-12-27 사장님 「포지션 진입가는 수정변경할수 있게 만들어주고 바로 실전 자동매매를 통해서 검증하고 수정할수 있게 만들어줘 실매매 오류만 없게 하고
  실자동매매 할수 있게 만들어주고 손실이 많이 발생하면 수정보완할수 있게 분석관리해줘」
첫 신호 = 그림자(Fix 598)가 적는 1단계 행 그대로(기본) 또는 「1번 신호 전 고점」(Fix 601 · npl_first_early = 1 · services/newpeak_early.py). 단계 100→300→1,200→2,400 · 새 최고점에서만 = 사장님. 나머지 숫자 = Claude가 정함.
포지션 하나 = 인스턴스 하나(1배 · 1단계). 들고 있는 동안의 다음 단계는 「포지션 확장」 주문으로 더하고, 청산된 뒤의 다음 단계는 새 인스턴스다.
손절(합친 평단 +25%)·익절(전량)은 이미 실주문에서 도는 엔진(15초)이 한다. 다음 단계가 있어도 손절은 늘 살아 있다.
Fix 602 (2026-12-28 사장님 「강제청산은 없이 마지막 4단계 2400까지 들어가면 내가 직접관리」): npl_no_stop = 1 이면 우리 시스템 손절 없음(익절만) — 거래소 강제청산은 막을 수 없다.
주 계정만 — 서브 복제 없음(단계 추가·익절가 갱신이 복제되지 않는다).
켜기(사장님만): npl_mode = on + npl_loss_breaker_usdt(누적 손실 한도). 둘 중 하나라도 없으면 주문 0.

불변식 (tests/properties/test_pbt_newpeak_live.py):
  N1 바로 진입이면 next_signal 이 그림자 replay 와 같은 봉에서 같은 단계를 연다.
  N2 다음 단계 신호는 늘 ref 보다 높은 고가 뒤, 앞 진입가 × (1 + 간격) 이상의 종가에서만 · 진입가도 그 아래로 내려가지 않는다(사람이 직접 정한 진입가는 예외).  N3 익절 폭은 20~60%, 손실이 클수록 줄지 않는다.
"""
from __future__ import annotations

import math

from app.services import newpeak_ladder as L

FIX, SIGNAL, ORIGIN, STYPE, FAM = "Fix599", "npl", "auto_npl", "newpeak_ladder", "npl"
S_MODE, S_LOSS, S_CAP, S_SL, S_WAIT = "npl_mode", "npl_loss_breaker_usdt", "npl_max_concurrent", "npl_sl_pct", "npl_wait_hours"
S_USDT = ("npl_usdt_1", "npl_usdt_2", "npl_usdt_3", "npl_usdt_4")
S_FIRST = "npl_first_early"                                # Fix 601
S_NOSTOP = "npl_no_stop"                                   # Fix 602
S_OBV = "npl_obv_drop_pct"                                 # Fix 605
S_GAP = ("npl_gap_2", "npl_gap_3", "npl_gap_4")          # Fix 600
STUDY = {0: (41, 20, 13, 26), 10: (56, 23, 11, 11), 20: (66, 22, 8, 4), 25: (70, 20, 7, 3), 30: (73, 19, 6, 2), 50: (87, 12, 1, 0)}   # 간격별 「끝난 단계」 % (2024~2026-11 · 50 은 손절 없음)
S_UP = ("npl_entry_up_1", "npl_entry_up_2", "npl_entry_up_3", "npl_entry_up_4")
NOW_TOL = 1.0               # 「바로 진입」(0%)일 때 신호가보다 이만큼(%) 낮아도 들어간다
OVER = 10.0                 # 진입가를 이만큼(%) 넘게 지나쳤으면 급등 중 — 돌아올 때까지 기다린다
FRESH_MS = 2 * L.H1         # 첫 신호는 진입 시각 뒤 이 안에 본 것만
EDIT_DAYS = 30              # 사람이 정한 진입가는 이만큼 기다린다
USDT_MAX = 5000.0
HUMAN_STOP = "사람이 멈춤"

SETTINGS: dict[str, tuple[str, str, str]] = {
    S_MODE: ("shadow", "off · shadow = 실주문 안 함(그림자 기록은 newpeak_ladder_mode 가 따로) | on = 실주문 (누적 손실 한도도 넣어야 나감 · 전면 중단 중에도 이 가족만 통과)", "사장님 12/27 「실자동매매 할수 있게 만들어주고」 · 켜기는 사장님"),
    S_LOSS: ("0", "켠 뒤 누적 실현 손실 한도 USDT — 넘으면 새 진입을 모두 멈춤. 0 = 실주문 안 함", "사장님이 정함 — 아직 0"),
    S_CAP: ("1", "동시에 진행하는 종목 수 — 한 종목이 끝까지 가면 증거금 4,000 까지 쓴다", "Claude가 정함"),
    S_SL: ("25", "손절 — 합친 평균 진입가보다 이만큼(%) 오르면 전량 청산 (새 인스턴스부터)", "Claude가 정함 — 시험한 값"),
    S_NOSTOP: ("1", "0 = 손절함 | 1 = 손절 없이 들고 가며 다음 단계를 더함(익절은 계속) — 지금 들고 있는 사다리에도 한 번 적용 · 평균 진입가의 약 2배에서 거래소가 강제청산 · 다시 0 으로 바꿔도 이미 연 포지션의 손절은 저절로 켜지지 않음",
               "사장님 12/28 「강제청산은 없이 하고싶어」"),
    S_WAIT: ("24", "신호 뒤 진입가를 기다리는 시간 — 지나면 그 신호는 버리고 다음 새 최고점을 기다림", "Claude가 정함"),
    S_FIRST: ("0", "0 = 지금 방식(24시간 20% 급등 뒤 4시간봉 꺾임) | 1 = 1번 신호 전 고점(48시간 2배 등 1번 조건이 갖춰진 뒤 1시간봉 꺾임) — 과거 시험에서 수익은 나아지지 않았고 횟수·낙폭이 줄었음 · 켠 뒤의 새 신호부터",
              "사장님 12/27 「1번 신호 전 고점 방식 추가하고」"),
    S_OBV: ("0", "0 = 안 씀 | 25 = OBV 가 폭등 중 쌓은 양의 25% 이상 줄었을 때만 진입(모든 단계 · 새 신호부터) — 과거 시험(실주문과 같은 신호)에서 1,000 USDT 넘게 잃은 비율이 약 1/3 로, 진입 횟수도 약 절반으로 줄어듦",
            "사장님 12/31 「사다리 OBV 25% 조건 개발하고」 · 기본 0(꺼짐)은 Claude가 정함"),
    **{S_USDT[k]: (f"{L.STAGES[k]:g}", f"{k + 1}단계 증거금 USDT (1배) — 새 신호부터", "사장님 12/27 「100 … 300 … 1200 … 2400」") for k in range(4)},
    **{S_GAP[k]: ("50", f"{k + 2}단계 간격 — {k + 1}단계 진입가보다 이만큼(%) 이상 오른 새 최고점에서만 진입 — 새 신호부터",
                 "사장님 12/27 「+20% 에서 +30% 이상이고 최고점일때」·「간격 설정 25%로 추가하고」 → 12/28 「간격 50% … 이조건으로 하고 강제청산없이 수정해줘」") for k in range(3)},
    **{S_UP[k]: ("0", f"{k + 1}단계 진입가 — 신호가보다 이만큼(%) 더 오르면 진입 (0 = 신호 즉시) — 새 신호부터 · 이미 기다리는 진입가는 「사다리 실주문」 칸에서 고침",
                "사장님 12/27 「진입가는 수정변경할수 있게」 · 기본 0 은 Claude가 정함") for k in range(4)},
}


def _num(raw, lo: float, hi: float, default):
    try:
        v = float(raw)
    except (TypeError, ValueError):
        return default
    return v if math.isfinite(v) and lo <= v <= hi else default


def params(db) -> dict:
    """설정. 금액·손절이 이상한 값이면 기본값이 아니라 **주문 안 함**(ok=False)."""
    from app.services.system_settings_service import SystemSettingsService
    s = SystemSettingsService(db)
    get = lambda k: (lambda v: SETTINGS[k][0] if v is None or not str(v).strip() else str(v).strip())(s.get(k))      # noqa: E731
    bare = s.get(S_NOSTOP)                                                  # 손절 스위치만은 빈칸을 기본값으로 보지 않는다 — 뜻을 모르면 주문 안 함
    obv = s.get(S_OBV)                                                      # 거르기도 같다 — 빈칸이면 주문 안 함
    p = {"mode": get(S_MODE).lower(), "loss": _num(get(S_LOSS), 1, 100_000, None), "cap": int(_num(get(S_CAP), 1, 10, 0)), "sl": _num(get(S_SL), 3, 60, None),
         "wait_h": _num(get(S_WAIT), 1, 240, None), "usdt": [_num(get(k), 5, USDT_MAX, None) for k in S_USDT], "up": [_num(get(k), 0, 100, None) for k in S_UP],
         "early": {"0": False, "1": True}.get(get(S_FIRST)), "no_stop": {"0": False, "1": True}.get(SETTINGS[S_NOSTOP][0] if bare is None else str(bare).strip()),
         "obv": _num(SETTINGS[S_OBV][0] if obv is None else obv, 0, 100, None),
         "gap": [0.0] + [_num(get(k), 0, 300, None) for k in S_GAP]}
    why = []
    if p["mode"] != "on":
        why.append("꺼짐")
    if p["loss"] is None:
        why.append("누적 손실 한도 없음")
    if not p["cap"] or None in (p["early"], p["no_stop"], p["sl"], p["wait_h"], p["obv"], *p["usdt"], *p["up"], *p["gap"]):
        why.append("설정 값이 범위 밖")
    return {**p, "ok": not why, "why": " · ".join(why)}


def cycle_lock(r, symbol: str, signal_ts: int, wait_s: int = 0):
    """한 순환은 한 번에 한쪽(워커·화면)만 만진다. 못 잡으면 RedisLockError."""
    from app.core.redis_lock import redis_lock
    return redis_lock(r, f"lock:npl:{symbol}:{int(signal_ts)}", ttl_seconds=180, wait_timeout_seconds=wait_s)


def add_lock(r, instance_id: int, wait_s: int = 10):
    """추가 주문 ↔ 사람의 종료가 겹치지 않게. 종료 쪽은 「종료 중」을 적을 때까지 쥔다."""
    from app.core.redis_lock import redis_lock
    return redis_lock(r, f"lock:strategy:{int(instance_id)}:npl_add", ttl_seconds=60, wait_timeout_seconds=wait_s)


def close_qty(client, si, recorded):
    """종료할 수량 = 지금 거래소 수량. 조회가 안 되면 기록 수량, 그것도 없으면 오류 — 모르면서 「이미 닫힘」으로 만들지 않는다."""
    from decimal import Decimal
    try:
        got = client.get_position_risk(symbol=si.symbol)
        rows = [got] if isinstance(got, dict) else got
        if not isinstance(rows, list):
            raise ValueError("포지션 응답이 목록이 아님")
        q = next((abs(Decimal(str(x["positionAmt"]))) for x in rows if x.get("symbol") == si.symbol and x.get("positionSide") == si.side), Decimal(0))
        return q if q > 0 else recorded                                     # 0 이면 닫기 직전에 한 번 더 조회해 확인한다
    except Exception as e:                                                  # noqa: BLE001
        if recorded > 0:
            return recorded
        raise RuntimeError(f"거래소 포지션을 확인하지 못해 닫지 않았습니다 — 다시 눌러 주세요 ({type(e).__name__})") from None


def human_stop(si, go):
    """사다리 포지션의 종료 버튼. 나가는 중인 추가 주문이 끝나기를 기다렸다가 닫는다. 30초를 넘기거나 Redis 가 죽었으면 그냥 닫는다(종료를 막지 않는다)."""
    lock = None
    try:
        from app.core.redis_client import get_redis_client
        lock = add_lock(get_redis_client(), si.id, 30)
        lock.__enter__()
    except Exception:                                                       # noqa: BLE001
        lock = None
    try:
        return go()
    finally:
        if lock is not None:
            try:
                lock.__exit__(None, None, None)
            except Exception:                                               # noqa: BLE001 — 60초 뒤 저절로 풀린다
                pass


def no_stop(si) -> bool:
    """손절을 끈 사다리 포지션인가 — 엔진의 마지막 손절(평단 −90%)도 걸지 않는다."""
    return getattr(si, "entry_signal", None) == SIGNAL and getattr(si, "force_sl_enabled_override", None) is False


def trigger_for(signal_price: float, up_pct: float) -> float:
    return signal_price * (1 + up_pct / 100) if up_pct > 0 else signal_price * (1 - NOW_TOL / 100)


def floor_for(last_entry: float, gap: float) -> float:
    return last_entry * (1 + gap / 100)


def reached(px, trigger: float) -> bool:
    return px is not None and math.isfinite(px) and trigger > 0 and trigger <= px <= trigger * (1 + OVER / 100)


def tp_pct(realized: float, notional: float) -> float:
    """익절 폭(%) — 이 순환에서 잃은 돈 + 든 돈의 10% 를 벌 때까지, 20~60%. realized = 끝난 포지션 손익 합(음수 = 손실)."""
    if not notional > 0:
        raise ValueError("든 돈이 0")
    lost = -realized + notional * L.FEE
    return 100 * min(L.TP_MAX, max(L.TP_MIN, lost / notional + L.TP_EXTRA))


def next_signal(bars4: list[dict], entry_t: int, ref: float, last_entry: float, first_high: float | None = None, gap: float = 0.0) -> dict:
    """gap = 앞 진입가보다 이만큼(%) 이상 위의 종가만. first_high = 진입한 봉에서 **진입 뒤** 고가(진입 전 고가를 새 최고점으로 보지 않게). 마지막 진입 뒤의 **마감된** 4시간봉으로 다음 단계 신호를 본다. go = 마지막 봉이 신호. anchor = 새 최고점 봉(대기끝 계산)."""
    out = {"go": False, "bar": None, "ref": ref, "price": None, "anchor": None}
    by = {b["t"]: v for b in bars4 if (v := L._bar(b)) is not None}
    start = entry_t // L.H4 * L.H4
    ts = [t for t in sorted(by) if t >= start]
    if not ts:
        return out
    top, at = None, None
    for t in ts:
        hi = first_high if first_high is not None and t == start else by[t][1]
        if hi > max(ref, top or 0.0):
            top, at = hi, t
    out["anchor"] = at
    t = ts[-1]
    prev = by.get(t - L.H4)
    o, _, _, c = by[t]
    if top is not None and prev is not None and t - at <= 2 * L.H4 and c < o and c < prev[3] and c >= floor_for(last_entry, gap):
        out.update(go=True, bar=t, ref=top, price=c)
    return out


OBV_BARS = 85               # 고점을 찾는 7일(42봉) + 그 앞 폭등 시작을 찾는 7일(42봉) + 앞 종가 1봉


def obv_drop(bars4: list[dict], t: int) -> float | None:
    """Fix 605 — 4시간봉 t 마감까지 OBV 가 「폭등 시작 뒤 쌓은 양」을 얼마나 되돌렸나(0.25 = 25%). 쌓인 적이 없으면 1. 모르면 None(= 진입 안 함).

    폭등 시작 = 7일 최고가 봉 앞 7일의 최저가 봉. 거래량 = 거래대금 ÷ 종가. 시험 코드 obv_hold_use_study_2026_12_31.drop4 와 같은 식."""
    by = {b["t"]: b for b in bars4 if b["t"] <= t}
    run = []
    while len(run) < OBV_BARS and (b := by.get(t - len(run) * L.H4)) is not None:
        v, q = L._bar(b), L._num(b.get("qv"))
        if v is None or q is None or q < 0 or v[3] <= 0:
            return None
        run.append((v[1], v[2], v[3], q / v[3]))
    n = len(run)
    if n < 43 or (n < OBV_BARS and min(by) < t - (n - 1) * L.H4):           # 가운데가 빈 봉이면 모른다. 상장한 지 얼마 안 된 것은 있는 만큼(첫 봉이 최저가면 시험 코드는 늘 통과, 여기는 실제 되돌림을 본다 — 더 조심스러운 쪽)
        return None
    run.reverse()
    s = max(0, n - 42)
    p = max(range(s, n), key=lambda i: (run[i][0], -i))
    a = min(range(max(0, p - 42), p + 1), key=lambda i: (run[i][1], i))
    o, obv = 0.0, []
    for i in range(a, n):
        d = run[i][2] - run[i - 1][2] if i else 0.0
        o += (d > 0) * run[i][3] - (d < 0) * run[i][3]
        obv.append(o)
    top = max(obv)
    out = (top - obv[-1]) / top if top > 0 else 1.0
    return out if math.isfinite(out) else None


def template_kwargs(symbol: str, stage: int, usdt: float, tp: float, now) -> dict:
    from decimal import Decimal as D
    kw = {"name": f"NPL_{symbol}_{stage}_{now:%Y%m%d_%H%M%S_%f}", "strategy_type": STYPE, "side": "SHORT", "leverage": 1, "total_capital": D(str(usdt)),
          "stages_config": {"capitals": [float(usdt)], "trigger_percents": [None], "stages_count": 1}, "stage1_capital": D(str(usdt)),
          "stop_loss_percent_of_capital": D(90), "is_active": True, "tp1_percent": D(str(round(tp, 4))), "tp1_qty_ratio": D(100)}
    for n in range(2, 6):                       # 첫 익절이 전량이라 쓰이지 않는다 — 칸만 오름차순으로 채운다
        kw[f"tp{n}_percent"] = D(str(round(tp + 5 * (n - 1), 4)))
        if n < 5:
            kw[f"tp{n}_qty_ratio"] = D(25)
    return kw


def cycle_view(rows: list) -> dict:
    """한 순환의 요약(화면·텔레그램)."""
    done = [r for r in rows if r.entry_ts is not None]
    return {"symbol": rows[0].symbol, "signal_ts": int(rows[0].signal_ts), "stage": max((r.stage for r in done), default=0),
            "pnl": round(sum(float(r.pnl or 0) for r in rows), 2), "over": bool(rows[-1].over), "end": rows[-1].exit_reason or rows[-1].status}


def summary(rows: list, gap: list | None = None) -> dict:
    """전체 성적 — 어느 단계에서 끝나고 잃는지. 연구값은 지금 간격에 가장 가까운 시험과 비교."""
    g = [x for x in (gap or [])[1:] if x is not None]
    study = STUDY[min(STUDY, key=lambda k: abs(k - (sum(g) / len(g) if g else 25)))]
    by: dict = {}
    for r in sorted(rows, key=lambda r: (r.signal_ts, r.symbol, r.stage)):
        by.setdefault((r.symbol, int(r.signal_ts)), []).append(r)
    cyc = [c for c in (cycle_view(v) for v in by.values()) if c["over"] and c["stage"] > 0]
    n = len(cyc)
    st = [{"stage": k, "ended": sum(c["stage"] == k for c in cyc), "wins": sum(c["stage"] == k and c["pnl"] > 0 for c in cyc),
           "pnl": round(sum(c["pnl"] for c in cyc if c["stage"] == k), 2), "study_pct": study[k - 1]} for k in range(1, 5)]
    run = peak = dd = 0.0
    for c in cyc:
        run += c["pnl"]
        peak = max(peak, run)
        dd = max(dd, peak - run)
    tips = []
    if n >= 10:
        deep = sum(c["stage"] >= 3 for c in cyc) / n
        if deep > (study[2] + study[3]) / 100 + 0.15:
            tips.append(f"3단계 이상까지 간 비율 {deep:.0%} (과거 시험 {study[2] + study[3]}%) — 단계 간격을 더 넓히는 것을 검토")
        if st[3]["pnl"] < 0 and abs(st[3]["pnl"]) > sum(s["pnl"] for s in st[:3]):
            tips.append("4단계 손실이 1~3단계 이익보다 큼 — 4단계 금액을 줄이거나 끄는 것을 검토")
    return {"cycles": n, "wins": sum(c["pnl"] > 0 for c in cyc), "pnl": round(sum(c["pnl"] for c in cyc), 2), "max_dd": round(dd, 2),
            "worst": min((c["pnl"] for c in cyc), default=0.0), "stages": st, "tips": tips, "few": n < 30}
