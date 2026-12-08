"""Fix 530 — 격리 지갑 기준 자본 동기화·TP 마진 (POWERUSDT #4668 실측 재현)."""
from __future__ import annotations

from decimal import Decimal as D

from app.services.isolated_wallet import wallet_from_position_risk, wallet_from_snapshot


def test_powerusdt_profit_not_counted_as_margin():
    # 2026-12-07 21:30 UTC 실측: 지갑 1,500 · 미실현 +356.70 → 옛 코드는 1,856.70 으로 자본을 올렸다
    item = {"isolatedMargin": "1856.70199635", "unRealizedProfit": "356.70199635", "isolatedWallet": "1500.00000000"}
    assert wallet_from_position_risk(item) == D("1500.00000000")
    # isolatedWallet 이 빠진 응답이어도 같은 값
    item.pop("isolatedWallet")
    assert wallet_from_position_risk(item) == D("1500.00000000")


def test_loss_side_wallet_kept():
    item = {"isolatedMargin": "864.21", "unRealizedProfit": "-635.79"}
    assert wallet_from_position_risk(item) == D("1500.00")


def test_missing_fields_none():
    assert wallet_from_position_risk({}) is None
    assert wallet_from_position_risk({"isolatedMargin": "100"}) is None
    assert wallet_from_position_risk({"isolatedWallet": "nan"}) is None
    assert wallet_from_position_risk({"isolatedWallet": ""}) is None
    assert wallet_from_position_risk(None) is None


def test_snapshot_by_source():
    # POSITION_RISK_SYNC = 지갑 + 미실현
    assert wallet_from_snapshot(source="POSITION_RISK_SYNC", isolated_margin=D("1856.70"),
                                unrealized_pnl=D("356.70")) == D("1500.00")
    # 미실현을 모르면 지갑을 확정할 수 없다
    assert wallet_from_snapshot(source="POSITION_RISK_SYNC", isolated_margin=D("1856.70"),
                                unrealized_pnl=None) is None
    # ACCOUNT_UPDATE = iw (이미 지갑)
    assert wallet_from_snapshot(source="ACCOUNT_UPDATE", isolated_margin=D("1500"),
                                unrealized_pnl=D("356.70")) == D("1500")
    assert wallet_from_snapshot(source="OTHER", isolated_margin=D("1500"), unrealized_pnl=D("0")) is None
    assert wallet_from_snapshot(source="ACCOUNT_UPDATE", isolated_margin=D("0"), unrealized_pnl=None) is None


def test_tp1_ratio_restored():
    # 옛 계산: 1,856.70 마진 기준 25% → 17,285개 중 ≈30.6% · 새 계산: 1,500 기준 → 25%
    qty, avg, lev = D("17285"), D("0.17341971"), D(2)
    wallet = wallet_from_snapshot(source="POSITION_RISK_SYNC", isolated_margin=D("1856.70199635"),
                                  unrealized_pnl=D("356.70199635"))
    full_margin = qty * avg / lev  # ≈ 1,498.8
    assert abs(wallet - full_margin) / full_margin < D("0.01")
