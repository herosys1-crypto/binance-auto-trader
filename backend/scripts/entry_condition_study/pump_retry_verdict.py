"""Fix 549 손절 뒤 재진입 그림자 판정 (2026-12-14 배포 때 미리 정한 기준 · 읽기만 · 서버 컨테이너에서 python 으로 실행).

사건 = 손절 한 번(그 안의 시도 1~3 을 합침). 배포 뒤(SINCE) 첫 진입한 사건만 · 같은 종목의 10일 안 사건은 한 번만(1번 지금 방식 > 예전 방식 > 완화 순). 단위 = 증거금 1,000.
성적은 들어갈 때·나올 때 1%씩 밀린 값으로 본다. 기준(Claude가 정함): 끝난 사건 ≥ 25 · 합 > 0 · 부트스트랩 5% ≥ 0 · 가장 좋은 2건을 빼도 합 > 0 → 「통과」(사장님께 보고, 켜기는 사장님).
합 ≤ 0 이면 「채택 안 함」, 그 밖은 「보류」. 연구 빈도로는 2년에 40건쯤이라 25건까지 1년 넘게 걸린다 — 중간 값은 참고만.
"""
import random
import sys
from datetime import datetime, timezone

SINCE = datetime(2026, 12, 14, 8, tzinfo=timezone.utc)
ORDER = ("rt4hg", "rt4h0", "rt4xg", "rt4x0")
SPAN = 240 * 3_600_000


def events(rows, slip):
    by = {}
    for r in rows:
        by.setdefault((r.mode[:-1], r.symbol, int(r.signal_ts)), []).append(r)
    out, used = [], {}
    for (fam, sym, _), v in sorted(by.items(), key=lambda z: (ORDER.index(z[0][0]), min(int(r.entry_ts) for r in z[1]))):
        v.sort(key=lambda r: int(r.entry_ts))
        t = int(v[0].entry_ts)
        if t < SINCE.timestamp() * 1000 or any(r.status == "OPEN" for r in v) or all(r.roi_pct is None for r in v):
            continue
        if any(abs(t - u) < SPAN for u in used.get(sym, [])):
            continue
        used.setdefault(sym, []).append(t)
        out.append((t, fam, sym, sum(10 * slip(float(r.roi_pct)) for r in v if r.roi_pct is not None)))
    return sorted(out)


def verdict(p):
    if len(p) < 25:
        return {"n": len(p), "합": round(sum(p)), "판정": "표본 부족"}
    g = random.Random(1)
    lo = sorted(sum(g.choice(p) for _ in p) for _ in range(2000))[100]
    ok = sum(p) > 0 and lo >= 0 and sum(sorted(p)[:-2]) > 0
    return {"n": len(p), "합": round(sum(p)), "합5%": round(lo), "판정": "채택 안 함" if sum(p) <= 0 else "통과" if ok else "보류"}


if __name__ == "__main__":
    sys.path.insert(0, "/app")
    from sqlalchemy import select
    from app.core.database import SessionLocal
    from app.models.pump_flip_trade import PumpFlipTrade as T
    from app.services.pump_flip_retry import slipped
    with SessionLocal() as db:
        ev = events(db.execute(select(T).where(T.mode.like("rt4%"))).scalars().all(), slipped)
    for t, fam, sym, p in ev:
        print(datetime.fromtimestamp(t / 1000, timezone.utc).strftime("%Y-%m-%d %H:%M"), fam, sym, round(p))
    print(verdict([x[3] for x in ev]))
