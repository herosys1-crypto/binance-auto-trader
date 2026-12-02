"""급등 정점 자본 단계 점검 (docs/PUMP_FLIP_자본_단계안.md) — 운영 DB 읽기 전용.

실주문(인스턴스 entry_signal='pumpflip')과 그림자(pump_flip_trades)를 같은 기간으로 비교해 「올리는 기준」 4개를 본다.
  ① 실주문 건당(증거금 100 환산) ≥ 그림자 건당의 절반  ② 최악 1건 SHORT ≥ −55 · LONG ≥ −35 (100 환산)
  ③ 진입 체결가와 판정 종가 차이 중앙값 ≤ 0.5%           ④ 손실 차단기 발동 없음
실행: ssh … "cd ~/binance-auto-trader/backend && docker compose exec -T api python -" < scripts/pump_flip_stage_check.py
"""
from __future__ import annotations

import statistics as st

FLOOR = {"SHORT": -55.0, "LONG": -35.0}
MIN_CLOSED = 10


def judge(live: list[dict], shadow_avg: float | None, breaker_tripped: bool) -> dict:
    """live = [{side, pnl, capital, entry_ref, avg_entry}] (마감된 실주문). 순수 함수."""
    rows = [r for r in live if r.get("capital") and float(r["capital"]) > 0 and r.get("pnl") is not None]
    per100 = [float(r["pnl"]) / float(r["capital"]) * 100 for r in rows]
    slip = [abs(float(r["avg_entry"]) / float(r["entry_ref"]) - 1) * 100
            for r in rows if r.get("entry_ref") and r.get("avg_entry") and float(r["entry_ref"]) > 0]
    out = {"closed": len(rows), "live_avg100": round(st.mean(per100), 2) if per100 else None,
           "shadow_avg100": shadow_avg, "slip_median_pct": round(st.median(slip), 3) if slip else None, "checks": {}}
    if len(rows) < MIN_CLOSED:
        out["verdict"] = f"표본 부족 ({len(rows)}/{MIN_CLOSED}) — 이 단계 유지"
        return out
    c = out["checks"]
    c["① 건당 ≥ 그림자 절반"] = shadow_avg is not None and out["live_avg100"] >= shadow_avg / 2
    c["② 최악 1건 한도 안"] = all(p >= FLOOR.get(r.get("side"), -55.0) for p, r in zip(per100, rows))
    c["③ 체결 밀림 ≤ 0.5%"] = out["slip_median_pct"] is not None and out["slip_median_pct"] <= 0.5
    c["④ 손실 차단기 없음"] = not breaker_tripped
    out["verdict"] = "다음 단계 가능 (결정은 사장님)" if all(c.values()) else "이 단계 유지"
    return out


def main():
    from sqlalchemy import text
    from app.core.database import SessionLocal
    with SessionLocal() as db:
        db.execute(text("SET statement_timeout='60s'"))
        live = [dict(r._mapping) for r in db.execute(text(
            "SELECT side, realized_pnl AS pnl, total_capital AS capital, (entry_signal_meta->>'entry_ref')::numeric AS entry_ref, "
            "avg_entry_price AS avg_entry FROM strategy_instances WHERE entry_signal='pumpflip' "
            "AND status IN ('COMPLETED','STOPPED','LIQUIDATED','REENTRY_READY','REENTRY_DONE')"))]
        sh = db.execute(text("SELECT avg(roi_pct) FROM pump_flip_trades WHERE mode='shadow' AND status='CLOSED'")).scalar()
        br = db.execute(text("SELECT value FROM system_settings WHERE key='pumpflip_loss_breaker'")).scalar()
    out = judge(live, float(sh) if sh is not None else None, str(br or "0").strip() == "1")
    print({k: v for k, v in out.items() if k != "checks"})
    for k, v in out["checks"].items():
        print("  ", "✅" if v else "❌", k)
    print("판정:", out["verdict"])


if __name__ == "__main__":
    main()
