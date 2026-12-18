"""🧪 Fix 551 급등 정점 1번·3번 그림자 하루 보고 — 순수 함수 (2026-12-15 사장님 「1번 3번 그림자 결과 매일 알려줘」).

1번(cfm4hg2)·3번(cfm4hh2)은 12/15 사장님 지시로 실주문을 끄고 그림자 기록만 한다(D-206). 매일 KST 09:20 직전 24시간 결과 + 그림자 전환 뒤 누적을
텔레그램 한 통으로 만든다. 주문·DB·네트워크 없음 — 워커(workers/pump_flip_daily_report_worker.py)가 행을 읽어 넣는다.
손익 USDT = roi_pct(첫 증거금 대비 %) × 증거금 ÷ 100.
🧪 Fix 553 (같은 날 사장님 「비트코인 약세 숏도 매일 결과 알려줘」): 같은 보고 아래에 Fix 552 비트코인 약세 SHORT(bwk1 후보 · bwk0 비교)를 덧붙인다.
  누적은 처음부터(모두 그림자) · 오늘 비트코인 국면 한 줄(워커가 넘김, 모르면 생략).
🧪 Fix 559 (같은 날 사장님 「매일 그림자 보고에 극단적 이탈 SHORT 결과도 넣어줘」): Fix 558 극단적 이탈 SHORT(xdsA·xdsC 후보 · xdsA0·xdsB 비교)를
  맨 아래 구역으로 덧붙인다. 이 갈래의 roi_pct 는 위험 예산으로 정한 증거금 대비 % 라 USDT 대신 % 로 보인다 · 누적은 처음부터.
"""
from __future__ import annotations

import math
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
MODES_X = {"xdsA": "A 공격형·상단 재진입 후보(xdsA)", "xdsC": "C 추세 확인형 후보(xdsC)", "xdsA0": "비교: A 공격형 전체(xdsA0)", "xdsB": "비교: B 확인형(xdsB)"}
MODES_V = {"vsw": "후보: 다음 봉 시가(vsw)", "vswc": "비교: 확인 뒤 진입(vswc)"}
FOOT_V = "참고(거래량 폭발 윗꼬리): 연구 vsw 안 본 기간 3,351건 승 54.0% 건당 +17.5 · 만든 기간 1,758건 +6.8 (같은 시각 무작위 대비 둘 다 +12.7) · vswc 안 본 2,167건 +19.1 · 2배·1,000·손절 고가+5%·익절 −15%·10일"
MODES_H = {"vsh": "후보: 1H ×30 익절 −10%(vsh)", "vsh15": "비교: 1H ×30 익절 −15%(vsh15)",
           "vshr": "재도전: 1H ×30 손절 뒤 최대 3번 · 2.5R(vshr · 한 줄 = 한 시도)"}
MODES_T = {"tpk0": "꺾임 즉시(tpk0)", "tpk7": "꺾임 +7% 반등 지정가(tpk7)", "tpkA": "정점 다이버전스(tpkA)", "tpkB": "첫 급락 뒤 +10% 반등(tpkB)"}
FOOT_T = "참고(급등 꺾임 · Fix 569): 연구 R/거래 2025~26·2023~24 — tpk7 +0.14·+0.36(두 기간 하한>0) · tpk0 +0.05·+0.25 · tpkA +0.18·−0.25 · tpkB +0.04·+0.03 · 계단 잠금·10일"
FOOT_H = "참고(1H 거래량 ×30): 연구 vsh 안 본 기간 2,676건 건당 +16.6(같은 시각 아무 코인 +3.3) · 만든 기간 1,221건 +14.4(−1.4) · vsh15 안 본 2,622건 +19.6 · 40조합 중 고름 · 4H 신호와 65% 겹침"
FOOT_X = "참고(극단적 이탈): 손익 = 증거금 대비 %(2배·건당 위험 0.5%) · 백테스트 시험 기간 xdsA 15건 +0.48R · xdsC 38건 +0.29R · xdsA0 41건 +0.11R · xdsB 136건 −0.07R"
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
    p = [v if margin == 100 else v * margin / 100 for v in (_num(r.get("roi_pct")) for r in done) if v is not None]   # 반올림은 표시할 때만 · % 갈래(100)는 값 그대로
    win = [x for x in p if x > 0]
    loss = [-x for x in p if x < 0]                                                              # 0 은 평균에서 뺀다(성공률 분모엔 들어감)
    be = None
    if win and loss:
        al, aw = sum(loss) / len(loss), sum(win) / len(win)
        be = 100 * al / (al + aw)
    return {"n": len(p), "win": len(win), "rate": 100 * len(win) / len(p) if p else None, "sum": int(round(sum(p))),
            "worst": int(round(min(p))) if p else None, "be": be, "missing": len(done) - len(p),
            "sum_f": sum(p), "worst_f": min(p) if p else None}                                     # Fix 559: % 표시는 소수 둘째 자리


def _block(name: str, rows: list[dict], now_ms: int, since_ms: int, margin: float, cum: str = "그림자 전환 뒤", unit: str = " USDT",
           brief: bool = False) -> list[str]:
    """unit = 손익 뒤에 붙는 단위. 극단적 이탈 갈래는 margin=100·unit='%' 로 불러 roi_pct 를 그대로 % 로 보인다.
    brief = 종목 줄 없이 건수만(Fix 560 거래량 폭발 윗꼬리 — 하루 약 10건이라 종목을 다 적으면 보고가 잘린다)."""
    lo = now_ms - DAY_MS
    closed = sorted((r for r in rows if r.get("status") == "CLOSED" and _in(r.get("closed_at"), lo, now_ms)), key=lambda r: int(r["closed_at"]))
    new = sorted((r for r in rows if _in(r.get("entry_ts"), lo, now_ms)), key=lambda r: int(r["entry_ts"]))
    opened = sorted((r for r in rows if r.get("status") == "OPEN"), key=lambda r: int(r.get("entry_ts") or 0))
    out = [f"■ {name}"]
    if brief:
        vs = [v for v in (_num(r.get("roi_pct")) for r in closed) if v is not None]
        why: dict = {}
        for r in closed:
            why[r.get("exit_reason") or "-"] = why.get(r.get("exit_reason") or "-", 0) + 1
        kinds = " · ".join(f"{k} {n}" for k, n in sorted(why.items()))
        out.append(f"  어제 진입 {len(new)}건 · 닫힘 {len(closed)}건" + (f"({kinds}) 합 {_usdt(math.fsum(vs), margin):+,}{unit}" if closed else ""))
        out.append(f"  보유 중 {len(opened)}건")
        closed = new = opened = []
    for r in closed:
        v = _num(r.get("roi_pct"))
        amt = f"{v:+.2f}%" if unit == "%" and v is not None else f"{_usdt(v, margin):+,}{unit}" if v is not None else None
        out.append(f"  닫힘 {r.get('symbol')} · {r.get('exit_reason') or '-'} · " + (amt or "손익 미기록"))
    for r in new:
        out.append(f"  진입 {r.get('symbol')} · {_num(r.get('entry_price')) or 0:.6g} ({_kst(int(r['entry_ts']))})")
    if not closed and not new and not brief:
        out.append("  어제 변화 없음")
    if brief:
        pass
    elif opened:
        names = ", ".join(f"{r.get('symbol')} {max(0, (now_ms - int(r.get('entry_ts') or now_ms)) // H_MS)}시간" for r in opened[:OPEN_SHOW])
        more = f" 외 {len(opened) - OPEN_SHOW}건" if len(opened) > OPEN_SHOW else ""
        out.append(f"  보유 중 {len(opened)}건: {names}{more}")
    else:
        out.append("  보유 중 0건")
    s = stats(rows, since_ms, margin)
    if s["n"]:
        be = f"{s['be']:.1f}%" if s["be"] is not None else "-"
        if unit == "%":                                                    # 극단적 이탈: 증거금 대비 % 를 소수 둘째 자리까지(DB 넷째 자리 · 읽기용)
            sm, wo = f"{s['sum_f']:+.2f}%", f"{s['worst_f']:+.2f}%"
        else:
            sm, wo = f"{s['sum']:+,}{unit}", f"{s['worst']:+,}"
        out.append(f"  누적({cum}) {s['n']}건 · 성공 {s['win']} · 성공률 {s['rate']:.1f}% · 합 {sm} · 최악 {wo} · 본전 성공률 {be}")
    else:
        out.append(f"  누적({cum}) 닫힌 거래 0건")
    if s["missing"]:
        out.append(f"  손익 미기록 {s['missing']}건")
    return out


def build_report(rows: list[dict], now_ms: int, since_ms: int = SINCE_DEFAULT_MS, margin: float = 1000.0, regime: int | None = None) -> str:
    """rows = pump_flip_trades 행 dict(시각은 ms int) · 1번·3번·bwk1·bwk0·xds*·vsw*·vsh* 외 mode 는 무시. 4,096자를 넘으면 줄을 잘라 「… 외 N줄」.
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
    body.append("── 극단적 이탈 SHORT (Fix 558) ──")
    for m, name in MODES_X.items():
        body += _block(name, [r for r in rows if r.get("mode") == m], now_ms, 0, 100.0, cum="시작 뒤", unit="%")
    body.append("── 거래량 폭발 윗꼬리 SHORT (Fix 560) ──")
    for m, name in MODES_V.items():
        body += _block(name, [r for r in rows if r.get("mode") == m], now_ms, 0, margin, cum="시작 뒤", brief=True)
    body.append("── 1시간봉 거래량 ×30 윗꼬리 SHORT (Fix 561) ──")
    for m, name in MODES_H.items():
        body += _block(name, [r for r in rows if r.get("mode") == m], now_ms, 0, margin, cum="시작 뒤", brief=True)
    body.append("── 급등 꺾임 SHORT 4갈래 (Fix 569) ──")
    for m, name in MODES_T.items():
        body += _block(name, [r for r in rows if r.get("mode") == m], now_ms, 0, margin, cum="시작 뒤")
    feet = [FOOT, FOOT_B, FOOT_X, FOOT_V, FOOT_H, FOOT_T]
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
