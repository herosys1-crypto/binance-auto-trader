"""🧪 Fix 551 급등 정점 1번·3번 그림자 하루 보고 — 순수 함수 (2026-12-15 사장님 「1번 3번 그림자 결과 매일 알려줘」).

1번(cfm4hg2)·3번(cfm4hh2)은 12/15 사장님 지시로 실주문을 끄고 그림자 기록만 한다(D-206). 매일 KST 09:20 직전 24시간 결과 + 그림자 전환 뒤 누적을
텔레그램 한 통으로 만든다. 주문·DB·네트워크 없음 — 워커(workers/pump_flip_daily_report_worker.py)가 행을 읽어 넣는다.
손익 USDT = roi_pct(첫 증거금 대비 %) × 증거금 ÷ 100.
🧪 Fix 553 (같은 날 사장님 「비트코인 약세 숏도 매일 결과 알려줘」): 같은 보고 아래에 Fix 552 비트코인 약세 SHORT(bwk1 후보 · bwk0 비교)를 덧붙인다.
  누적은 처음부터(모두 그림자) · 오늘 비트코인 국면 한 줄(워커가 넘김, 모르면 생략).
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

H_MS = 3_600_000
DAY_MS = 24 * H_MS
MODES = {"cfm4hg2": "1번", "cfm4hh2": "3번", "cfm4hg4": "1번 자리 +3% 오른 뒤(Fix 555)", "cfm4hh4": "3번 자리 +3% 오른 뒤(Fix 555)"}
SINCE_DEFAULT_MS = 1_797_292_773_000          # 2026-12-14 23:59:33 UTC = 1번·3번 그림자 전환(D-206)
MAX_LEN = 3900                                # 텔레그램 한 메시지 4,096자 − 제목·여유
OPEN_SHOW = 10
FOOT = "참고: 만들 때 쓴 자료 88.9%/87.0% · 안 본 자료 72.2%/71.4% · 본전 약 77%"
MODES_B = {"bwk1": "비트코인 약세 SHORT 후보(bwk1)", "bwk0": "비교: 코인 지표 없이(bwk0)"}
FOOT_B = "참고(비트코인 약세): 연구 bwk1 807건 승 70.8% 건당 +9.68% · bwk0 1,268건 +7.88% · 1배 손절30%/익절30%/30일"
REGIME = {-1: "약세 → 새 진입 가능", 0: "엇갈림 → 새 진입 없음", 1: "강세 → 새 진입 없음"}
KST = timezone(timedelta(hours=9))


def _kst(ms: int) -> str:
    return datetime.fromtimestamp(ms / 1000, KST).strftime("%m/%d %H:%M")


def _usdt(roi, margin: float) -> int:
    return int(round(float(roi) * margin / 100))


def _num(x) -> float | None:
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return v if v == v and v not in (float("inf"), float("-inf")) else None


def _in(ms, lo: int, hi: int) -> bool:
    return ms is not None and lo <= int(ms) < hi


def stats(rows: list[dict], since_ms: int, margin: float = 1000.0) -> dict:
    """그림자 전환 뒤(entry_ts ≥ since_ms) 닫힌 거래의 누적. roi 없는 행은 따로 센다."""
    done = [r for r in rows if r.get("status") == "CLOSED" and r.get("entry_ts") is not None and int(r["entry_ts"]) >= since_ms]
    p = [v * margin / 100 for v in (_num(r.get("roi_pct")) for r in done) if v is not None]      # 반올림은 표시할 때만
    win = [x for x in p if x > 0]
    loss = [-x for x in p if x < 0]                                                              # 0 은 평균에서 뺀다(성공률 분모엔 들어감)
    be = None
    if win and loss:
        al, aw = sum(loss) / len(loss), sum(win) / len(win)
        be = 100 * al / (al + aw)
    return {"n": len(p), "win": len(win), "rate": 100 * len(win) / len(p) if p else None, "sum": int(round(sum(p))),
            "worst": int(round(min(p))) if p else None, "be": be, "missing": len(done) - len(p)}


def _block(name: str, rows: list[dict], now_ms: int, since_ms: int, margin: float, cum: str = "그림자 전환 뒤") -> list[str]:
    lo = now_ms - DAY_MS
    closed = sorted((r for r in rows if r.get("status") == "CLOSED" and _in(r.get("closed_at"), lo, now_ms)), key=lambda r: int(r["closed_at"]))
    new = sorted((r for r in rows if _in(r.get("entry_ts"), lo, now_ms)), key=lambda r: int(r["entry_ts"]))
    opened = sorted((r for r in rows if r.get("status") == "OPEN"), key=lambda r: int(r.get("entry_ts") or 0))
    out = [f"■ {name}"]
    for r in closed:
        v = _num(r.get("roi_pct"))
        out.append(f"  닫힘 {r.get('symbol')} · {r.get('exit_reason') or '-'} · " + (f"{_usdt(v, margin):+,} USDT" if v is not None else "손익 미기록"))
    for r in new:
        out.append(f"  진입 {r.get('symbol')} · {_num(r.get('entry_price')) or 0:.6g} ({_kst(int(r['entry_ts']))})")
    if not closed and not new:
        out.append("  어제 변화 없음")
    if opened:
        names = ", ".join(f"{r.get('symbol')} {max(0, (now_ms - int(r.get('entry_ts') or now_ms)) // H_MS)}시간" for r in opened[:OPEN_SHOW])
        more = f" 외 {len(opened) - OPEN_SHOW}건" if len(opened) > OPEN_SHOW else ""
        out.append(f"  보유 중 {len(opened)}건: {names}{more}")
    else:
        out.append("  보유 중 0건")
    s = stats(rows, since_ms, margin)
    if s["n"]:
        be = f"{s['be']:.1f}%" if s["be"] is not None else "-"
        out.append(f"  누적({cum}) {s['n']}건 · 성공 {s['win']} · 성공률 {s['rate']:.1f}% · 합 {s['sum']:+,} USDT · 최악 {s['worst']:+,} · 본전 성공률 {be}")
    else:
        out.append(f"  누적({cum}) 닫힌 거래 0건")
    if s["missing"]:
        out.append(f"  손익 미기록 {s['missing']}건")
    return out


def build_report(rows: list[dict], now_ms: int, since_ms: int = SINCE_DEFAULT_MS, margin: float = 1000.0, regime: int | None = None) -> str:
    """rows = pump_flip_trades 행 dict(시각은 ms int) · 1번·3번·bwk1·bwk0 외 mode 는 무시. 4,096자를 넘으면 줄을 잘라 「… 외 N줄」.
    regime = 오늘 비트코인 국면(-1·0·1, 모르면 None → 줄 생략)."""
    rows = rows or []
    head = [f"기간 {_kst(now_ms - DAY_MS)} ~ {_kst(now_ms)} KST"]          # 제목은 알림 제목(워커 TITLE)으로 붙는다
    body: list[str] = []
    for m, name in MODES.items():
        body += _block(name, [r for r in rows if r.get("mode") == m], now_ms, since_ms, margin)
    body.append("── 비트코인 OBV·MACD 약세 SHORT ──")
    if regime in REGIME:
        body.append(f"  오늘 비트코인: {REGIME[regime]}")
    for m, name in MODES_B.items():
        body += _block(name, [r for r in rows if r.get("mode") == m], now_ms, 0, margin, cum="시작 뒤")
    feet = [FOOT, FOOT_B]
    text = "\n".join(head + body + feet)
    if len(text) <= MAX_LEN:
        return text
    keep = head[:]
    for i, ln in enumerate(body):
        tail = f"… 외 {len(body) - i}줄"
        if len("\n".join(keep + [ln, tail] + feet)) > MAX_LEN:
            keep.append(tail)
            break
        keep.append(ln)
    return "\n".join(keep + feet)
