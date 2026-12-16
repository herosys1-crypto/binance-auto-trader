"""🔎 Fix 564 종목 감시 누락 감사 (기획 3단계 C 의 감사·그림자 부분) — 순수 함수.

1번(급등 정점, pump_flip_worker)은 「24h +30% 또는 고/저 1.5배」로 무장한 종목만 4시간봉을 받아 판정한다.
여기서는 공용 봉 저장소(Fix 562)의 **전 종목** 4시간봉으로 같은 판정 함수(pump_flip.is_peak_signal · 같은 설정 · 같은 창 199봉)를
다시 돌려, 1번이 실제로 남긴 신호(Redis `pumpflip:signals`)와 대조한다.
  seen      = 1번도 같은 종목·같은 봉에 신호를 남김
  cooldown  = 같은 종목에 그 전 cooldown(기본 10일) 안 신호가 이미 있음 → 1번은 원래 새 신호를 내지 않는다(감시·보유 중 포함)
  pending   = 무장·상태가 있는데 1번이 아직 그 봉을 처리하지 않음(실시간 점검에서만 — 다음 실시간 점검에서 다시 보고 그때도 없으면 missed)
  missed    = 그 밖 = **놓침** (무장 밖 종목에서 난 신호 등)
🚫 1번의 판정·주문 경로는 바꾸지 않는다 — 실주문 경로를 전 종목으로 옮기는 것은 1주 감사 누락 0 확인 + 사장님 승인 뒤(D-217).
"""
from __future__ import annotations

from app.services import pump_flip as PF

H4 = 4 * 3_600_000
WINDOW = 199            # 1번 워커 = REST 4시간봉 200개(진행 중 1 포함) → 마감 199개로 지표·판정 (pump_flip_worker.BARS_4H − 1)


def pf_signal_times(bars: list[dict], p: PF.Params, t_lo: int, t_hi: int, window: int = WINDOW) -> list[int]:
    """bars = 마감 4시간봉 오름차순(끊김 없음). 시작 시각 t 가 [t_lo, t_hi] 인 봉마다 그 봉까지의 끝 window 개로
    지표를 다시 계산해 is_peak_signal 이면 t 를 돌려준다(1번 워커가 그 봉 마감 때 본 것과 같은 입력)."""
    out = []
    for i, b in enumerate(bars):
        if not t_lo <= b["t"] <= t_hi:
            continue
        w = bars[max(0, i - window + 1):i + 1]
        if len(w) < 43:
            continue
        ind = PF.indicators(w)
        if PF.is_peak_signal(ind, len(ind) - 1, p):
            out.append(b["t"])
    return out


def classify(sym: str, t: int, recorded: dict[str, list[int]], p: PF.Params,
             state: dict | None = None, watched: bool = False, realtime: bool = False, busy: bool = False) -> str:
    """recorded = 1번이 남긴 신호 {종목: [봉 시각…]} · busy = 그 시각에 1번 그림자 행이 열려 있었음(보유 중, DB 기록).
    state·watched 는 실시간 점검에서만 쓴다(지금 상태 = 그 봉 시각의 상태). 하루 감사는 지금 상태를 과거에 쓰지 않는다(Codex)."""
    mine = recorded.get(sym, [])
    if t in mine:
        return "seen"
    span = max(p.cooldown_ms, p.watch_bars * H4)    # 앞선 신호 뒤 이 안 = 쉬는 중(cooldown) 또는 감시 중(WATCH)
    if busy or any(t - span < s < t for s in mine):
        return "cooldown"
    if realtime:
        if state:
            sig_t = state.get("sig_t")
            if state.get("mode", "IDLE") != "IDLE" and isinstance(sig_t, (int, float)) and sig_t < t:
                return "cooldown"                 # 감시·보유 중(앞선 신호) — 1번은 IDLE 일 때만 새 신호를 본다
            last = state.get("last_sig_t")
            if isinstance(last, (int, float)) and t - p.cooldown_ms < last < t:
                return "cooldown"
            if watched and int(state.get("last4", 0) or 0) < t:
                return "pending"
        elif watched:
            return "pending"
    return "missed"


def recorded_from(items: list[dict]) -> dict[str, list[int]]:
    """`pumpflip:signals` 원소(dict: sym, t, …) → {종목: [시각…]}. 깨진 원소는 건너뜀."""
    out: dict[str, list[int]] = {}
    for x in items:
        try:
            sym, t = str(x["sym"]), int(x["t"])
        except (KeyError, TypeError, ValueError):
            continue
        out.setdefault(sym, []).append(t)
    return out


def shadow_health(cmp: dict[str, dict]) -> dict:
    """그림자 워커 4개 나란히 비교 하루치(scan:cmp:<워커>:<날짜>) → 합계와 문제 여부."""
    tot = {k: 0 for k in ("runs", "store", "fallback", "rest", "sampled", "bar_diff", "sig_diff")}
    per = {}
    for w, h in cmp.items():
        row = {k: int(h.get(k, 0) or 0) for k in tot}
        per[w] = row
        for k in tot:
            tot[k] += row[k]
    return {"per": per, "tot": tot, "bad": tot["bar_diff"] + tot["sig_diff"]}


def summary_line(a: dict) -> str:
    """하루 보고 맨 위 한 줄."""
    pf = a.get("pf", {})
    sh = a.get("shadow", {}).get("tot", {})
    miss = pf.get("missed", 0)
    head = "🔎 감시 누락 감사" + (" ⚠️" if miss or a.get("shadow", {}).get("bad") or a.get("store_bad") else " ✅")
    gap = pf.get("stale", 0) + pf.get("missing", 0)
    parts = [f"{head} {a.get('day', '?')} — 1번 전 종목 {pf.get('symbols', 0)}개" + (f"(판정 못 함 {gap})" if gap else ""),
             f"신호 {pf.get('signals', 0)} (1번 기록 {pf.get('seen', 0)} · 쉬는 중 {pf.get('cooldown', 0)} · 놓침 {miss}"
             + (f" · 확인 못 함 {pf['unknown']}" if pf.get("unknown") else "") + ")"]
    if pf.get("universe_src", "exchange") != "exchange":
        parts.append("종목 목록 = 저장소 키(거래소 실패)")
    parts.append(f"그림자 4개 비교 {sh.get('sampled', 0)}종목 봉 다름 {sh.get('bar_diff', 0)} · 신호 다름 {sh.get('sig_diff', 0)}")
    return " · ".join(parts)
