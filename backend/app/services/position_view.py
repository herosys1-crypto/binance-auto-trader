"""보유 인스턴스 읽기 — 화면 API(Fix 518)와 알림 워커(Fix 519)가 같은 입력을 쓰도록 (읽기 전용)."""
from __future__ import annotations

import json

from sqlalchemy import select


def held(db, ids: list[int] | None = None, r=None) -> list[dict]:
    """보유 중(수량≠0) 인스턴스 → [{s, plans[(단계, 가격)] 최대 2, pf_tp, pf_sl}]. ids 없으면 전부."""
    from app.models.strategy_instance import StrategyInstance
    from app.models.strategy_stage_plan import StrategyStagePlan
    from app.models.strategy_template import StrategyTemplate
    from app.services.auto_family_registry import family_for
    q = select(StrategyInstance).where(StrategyInstance.current_position_qty != 0)
    if ids is not None:
        q = q.where(StrategyInstance.id.in_(ids))
    insts = db.execute(q.order_by(StrategyInstance.id)).scalars().all()
    if not insts:
        return []
    plans: dict[int, list[tuple[int, float | None]]] = {}
    for p in db.execute(select(StrategyStagePlan).where(StrategyStagePlan.strategy_instance_id.in_([s.id for s in insts]),
                                                        StrategyStagePlan.is_enabled.is_(True), StrategyStagePlan.is_triggered.is_(False))
                        .order_by(StrategyStagePlan.stage_no)).scalars():
        lst = plans.setdefault(p.strategy_instance_id, [])
        if len(lst) < 2:
            lst.append((p.stage_no, float(p.trigger_price) if p.trigger_price else None))
    tpls = {t.id: t for t in db.execute(select(StrategyTemplate).where(
        StrategyTemplate.id.in_({s.strategy_template_id for s in insts}))).scalars()}
    out = []
    for s in insts:
        tpl = tpls.get(s.strategy_template_id)
        fam = family_for(strategy_type=getattr(tpl, "strategy_type", None), template_name=getattr(tpl, "name", None),
                         entry_origin=getattr(s, "entry_origin", None))
        pf_tp = pf_sl = None
        if fam is not None and fam.key == "pumpflip4hx" and r is not None:   # Fix 526 자기 상태 키 · Fix 547: 1번은 진입이 달라져 그림자 손절·익절과 안 맞는다 → 인스턴스 값만
            try:
                st = json.loads(r.get(f"{fam.key}:state:{s.symbol}") or "null")
            except Exception:  # noqa: BLE001
                st = None
            if isinstance(st, dict) and st.get("mode") == s.side:
                pf_tp, pf_sl = st.get("tp"), st.get("sl")
        out.append({"s": s, "plans": plans.get(s.id, []), "pf_tp": pf_tp, "pf_sl": pf_sl})
    return out


def view(item: dict, px: float, amounts: list[float]) -> dict | None:
    from app.services import position_risk as PR
    s = item["s"]
    avg = float(s.avg_entry_price or 0)
    if not px or avg <= 0:
        return None
    return PR.instance_view(side=s.side, px=px, avg=avg, qty=abs(float(s.current_position_qty)), lev=s.leverage,
                            tp1_roi=float(s.tp1_pct_override) if s.tp1_pct_override is not None else None,
                            force_sl_on=s.force_sl_enabled_override,
                            force_sl_roi=float(s.force_sl_roi_override) if s.force_sl_roi_override is not None else None,
                            liq=float(s.liquidation_price) if s.liquidation_price else None,
                            next_stages=item["plans"], pf_tp=item["pf_tp"], pf_sl=item["pf_sl"], amounts=amounts)
