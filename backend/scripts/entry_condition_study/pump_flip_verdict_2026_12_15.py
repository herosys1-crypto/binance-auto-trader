"""급등 정점 SHORT · 돌파 LONG 그림자 판정 (사전등록 2026-12-02 · 판정일 2026-12-15 · Fix 498 · D-148/D-150) — 운영 DB 읽기 전용.

질문: 실시간 그림자 기록이 연구(160일 재생)만큼 나오는가 — 실주문 경로 설계로 넘어갈지.
대상: pump_flip_trades · mode shadow · 진입 FROM ~ UNTIL(UTC) · CLOSED 만 손익에 넣고 OPEN 은 따로 센다.
손익 단위: roi_pct = 증거금 대비 % (레버리지 2배 · 수수료 반영) = 증거금 100 기준 USDT.

연구 기준(재생 372건): SHORT 건당 +14.7 (49번 +718) · LONG 건당 +9.8 (18번 +176).
사전등록 기준 (Claude가 정함 · 12/02 — 판정일에 바꾸지 않는다):
  P0 마감 거래 ≥ 8 — 미만이면 「연장」(그림자 2주 더 · 기준 그대로)
  P1 전체 합계 > 0
  P2 SHORT 건당 ≥ +7.35 (연구의 절반) — SHORT 마감 ≥ 5 일 때만 판정, 미만이면 「SHORT 표본 부족」
  P3 LONG 건당 ≥ +4.9 (연구의 절반) — LONG 마감 ≥ 3 일 때만 판정
  P4 최악 한 건: SHORT ≥ −55 · LONG ≥ −35 (설계 한도 −50.2/−30.2 + 미끄러짐 여유). 넘은 건은 갭 체결인지 함께 적는다
  모두 통과 = 「실주문 설계 진행」(켜기·금액은 사장님) · P0 미달 = 「연장」 · 그 밖 = 「기각 또는 수정」
흐름 유형(단기·중기·장기, D-150)은 판정 시점까지의 자료로 붙인다(45일이 안 지나 「잠정」).

실행 (서버, 읽기만):
  ssh … "cd ~/binance-auto-trader/backend && docker compose exec -T api python -" < scripts/entry_condition_study/pump_flip_verdict_2026_12_15.py
"""
from __future__ import annotations

FROM, UNTIL = "2026-12-01", "2026-12-15"
RESEARCH = {"SHORT": 14.7, "LONG": 9.8}
MIN_ALL, MIN_SHORT, MIN_LONG = 8, 5, 3
FLOOR = {"SHORT": -55.0, "LONG": -35.0}


def _num(x):
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return v if v == v and abs(v) != float("inf") else None


def summarize(rows):
    """rows = (side, status, roi, exit_reason). 반환 = 판정 dict (순수 함수 — 시험용)."""
    closed = {"SHORT": [], "LONG": []}
    open_n = 0
    for side, status, roi, why in rows:
        if side not in closed:
            continue
        if status != "CLOSED":
            open_n += 1
            continue
        v = _num(roi)
        if v is None:
            continue
        closed[side].append((v, why))
    n = sum(len(v) for v in closed.values())
    total = round(sum(r for v in closed.values() for r, _ in v), 2)
    out = {"closed": n, "open": open_n, "total": total, "by_side": {}, "checks": {}}
    for side, v in closed.items():
        rs = [r for r, _ in v]
        out["by_side"][side] = {"n": len(rs), "sum": round(sum(rs), 2), "avg": round(sum(rs) / len(rs), 2) if rs else None,
                                "worst": min(rs) if rs else None, "wins": sum(1 for r in rs if r > 0)}
    if n < MIN_ALL:
        out["verdict"] = "연장"
        out["checks"]["P0 마감 ≥ 8"] = False
        return out
    c = out["checks"]
    c["P0 마감 ≥ 8"] = True
    c["P1 합계 > 0"] = total > 0
    s, l = out["by_side"]["SHORT"], out["by_side"]["LONG"]
    if s["n"] >= MIN_SHORT:
        c["P2 SHORT 건당 ≥ +7.35"] = s["avg"] >= RESEARCH["SHORT"] / 2
    if l["n"] >= MIN_LONG:
        c["P3 LONG 건당 ≥ +4.9"] = l["avg"] >= RESEARCH["LONG"] / 2
    c["P4 최악 한 건"] = all(b["worst"] is None or b["worst"] >= FLOOR[k] for k, b in out["by_side"].items())
    out["verdict"] = "실주문 설계 진행" if all(c.values()) else "기각 또는 수정"
    return out


def main():
    from sqlalchemy import text
    from app.core.database import SessionLocal
    with SessionLocal() as db:
        db.execute(text("SET statement_timeout='60s'"))
        rows = [tuple(r) for r in db.execute(text(
            "SELECT side, status, roi_pct, exit_reason FROM pump_flip_trades "
            "WHERE mode='shadow' AND opened_at >= :a AND opened_at < :z"), {"a": FROM, "z": UNTIL})]
        detail = [tuple(r) for r in db.execute(text(
            "SELECT symbol, side, entry_price, exit_price, exit_reason, roi_pct, opened_at, closed_at FROM pump_flip_trades "
            "WHERE mode='shadow' AND opened_at >= :a AND opened_at < :z ORDER BY opened_at"), {"a": FROM, "z": UNTIL})]
    out = summarize(rows)
    print({k: v for k, v in out.items() if k != "checks"})
    for k, v in out["checks"].items():
        print("  ", "✅" if v else "❌", k)
    print("판정:", out["verdict"])
    for d in detail:
        print("  ", d)


if __name__ == "__main__":
    main()
