"""Fix 543 확인 진입 그림자 판정 (2026-12-14 에 미리 정한 기준 · 읽기만 · 서버 컨테이너에서 python 으로 실행).

짝 = 같은 1차 신호(종목·signal_ts)의 네 갈래. 「미진입」 행이 있는 갈래만 0 으로 센다(행이 없으면 = 못 본 것 → 짝에서 뺀다). 단위 = 증거금 1,000 USDT 기준(roi% × 10).
첫 판정 2027-02-14. 배포 뒤(SINCE) 난 신호만. 기준(Claude가 정함 — 3%·10%·지표 합의를 따로 본다, 4H 와 4H 완화를 합쳐 같은 종목·24시간 안 신호는 한 번만):
  P0 끝난 짝 ≥ 25 (모자라면 2주씩 미룸)   P1 확인 합계 > 0   P2 확인 합계 − 바로 합계 > 0
  P3 큰 손실(−40% 이하) 건수가 바로보다 적음   P4 이득이 가장 큰 짝 2건을 빼도 P2 유지
  P5 (지표 합의만) 들어간 거래 승률 ≥ 88%  — 본전 승률이 83.7% 라 승률만 높고 합계가 − 면 P1 에서 떨어진다
  Fix 546 (12/14 배포 때 미리 정함) 1배 갈래 s6(손절 60%)·n1(손절 없음)·g1(Fix 547 가격 조건 없음)은 위와 따로: 들어간 끝난 거래 ≥ 25 · 합계 > 0 · 승률 ≥ 90%(사장님 기준) ·
  합계의 부트스트랩 5% 값 ≥ 0 이면 「통과」, 합계 ≤ 0 이면 「채택 안 함」, 그 밖은 「보류」.
  Fix 548 (12/14 배포 때 미리 정함) 확장 갈래 g2·h2(2배)·g3·h3(1배) 도 같은 식으로 보되 승률 기준은 85%(재생 88.9·87.0·80.3·83.9) · roi 는 첫 증거금 대비.
  모두 통과 → 실주문 전환을 사장님께 보고(켜기는 사장님). P1·P2 중 하나라도 실패 → 채택 안 함.
"""
import sys
from datetime import datetime, timezone

SINCE = datetime(2026, 12, 14, tzinfo=timezone.utc)


def verdict(pairs, arm):
    """pairs = [{"00": roi|None, "03":…, "10":…}] 끝난 짝만. roi None/없음 = 안 들어감(0)."""
    v = [(10 * (x.get(arm) or 0), 10 * (x.get("00") or 0)) for x in pairs]
    d = sorted(a - b for a, b in v)
    big = lambda i: sum(x[i] <= -400 for x in v)          # noqa: E731
    r = {"n": len(v), "확인": round(sum(a for a, _ in v)), "바로": round(sum(b for _, b in v)), "차이": round(sum(d)),
         "진입": sum(x.get(arm) is not None for x in pairs), "큰손실": (big(0), big(1)), "상위2뺌": round(sum(d[:-2]))}
    won = [x[arm] > 0 for x in pairs if x.get(arm) is not None]
    r["승률"] = round(100 * sum(won) / len(won), 1) if won else None
    r["P"] = [r["n"] >= 25, r["확인"] > 0, r["차이"] > 0, big(0) < big(1), r["상위2뺌"] > 0] + ([(r["승률"] or 0) >= 88] if arm == "i4" else [])
    r["판정"] = "표본 부족 — 2주 미룸" if not r["P"][0] else "통과" if all(r["P"]) else "채택 안 함" if not (r["P"][1] and r["P"][2]) else "보류"
    return r


def verdict_1x(rows, arm):
    """1배 갈래 하나 — 들어가서 끝난 거래만(무효·미진입 제외). 4H·완화 중복은 종목+진입 시각으로 한 번만."""
    import random
    seen = {}
    for r in rows:
        if r.mode[5:] == arm and r.status == "CLOSED" and r.roi_pct is not None and r.opened_at.replace(tzinfo=r.opened_at.tzinfo or timezone.utc) >= SINCE:
            seen[(r.symbol, int(r.entry_ts))] = 10 * float(r.roi_pct)
    v = list(seen.values())
    if len(v) < 25:
        return {"n": len(v), "합": round(sum(v)), "판정": "표본 부족 — 2주 미룸"}
    g = random.Random(1)
    lo = sorted(sum(g.choice(v) for _ in v) for _ in range(2000))[100]
    win = 100 * sum(x > 0 for x in v) / len(v)
    return {"n": len(v), "합": round(sum(v)), "승률": round(win, 1), "합5%": round(lo),
            "판정": "채택 안 함" if sum(v) <= 0 else "통과" if win >= (85 if arm[0] in "gh" and arm[1] in "23" else 90) and lo >= 0 else "보류"}


def collect(rows):
    """DB 행 → 끝난 짝. 네 갈래 행이 모두 있고(미진입 포함) 열린 것이 없어야 한다."""
    by, out, last = {}, [], {}
    for r in rows:
        if r.mode[5:] not in ("00", "03", "10", "i4"):      # 1배 갈래(Fix 546)는 짝 판정에 섞지 않는다 — 미리 정한 기준 그대로
            continue
        by.setdefault((r.mode[:5], r.symbol, int(r.signal_ts)), {})[r.mode[5:]] = r
    for (fam, sym, _), k in sorted(by.items(), key=lambda z: (z[1]["00"].entry_ts if "00" in z[1] else 0, z[0][0])):
        b = k.get("00")
        if b is None or b.opened_at.replace(tzinfo=b.opened_at.tzinfo or timezone.utc) < SINCE:
            continue
        if any(x.exit_reason == "무효" for x in k.values()):
            continue
        if sym in last and int(b.entry_ts) - last[sym] < 86_400_000:
            continue
        if len(k) < 4 or any(x.status == "OPEN" for x in k.values()):
            continue
        last[sym] = int(b.entry_ts)                          # 실제로 센 짝만 — 덜 끝난 짝이 다른 가족의 끝난 짝을 밀어내지 않게
        out.append({a: None if x.roi_pct is None else float(x.roi_pct) for a, x in k.items()})
    return out


if __name__ == "__main__":
    sys.path.insert(0, "/app")
    from sqlalchemy import select
    from app.core.database import SessionLocal
    from app.models.pump_flip_trade import PumpFlipTrade as T
    with SessionLocal() as db:
        rows = db.execute(select(T).where(T.mode.like("cfm%"))).scalars().all()
        ps = collect(rows)
        print("행", len(rows), "끝난 짝", len(ps))
        for arm in ("03", "10", "i4"):
            print(arm, verdict(ps, arm))
        for arm in ("s6", "n1", "g1", "g2", "h2", "g3", "h3"):
            print(arm, verdict_1x(rows, arm))
