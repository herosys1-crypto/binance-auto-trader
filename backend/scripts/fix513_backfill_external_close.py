"""Fix 513 소급 — 이미 STOPPED 된 전략의 외부 청산(강제청산·앱 청산) 손익을 realized_pnl 에 더한다.

기본은 미리 보기(쓰기 없음). 쓰려면 --apply (운영 DB UPDATE → 사장님 승인 뒤에만).
조회 창 = stopped_at − 7일 ~ stopped_at + 10분 (바이낸스 userTrades 한 번 최대 7일).
멱등: 이미 기록한 orderId(EXTERNAL_CLOSE_PNL_RECORDED 이벤트)는 다시 더하지 않는다.

  docker compose exec -T api python scripts/fix513_backfill_external_close.py 4533 4550          # 미리 보기
  docker compose exec -T api python scripts/fix513_backfill_external_close.py 4533 4550 --apply  # 기록
"""
from __future__ import annotations

import sys

from app.core.crypto import decrypt_text
from app.core.database import SessionLocal
from app.integrations.binance.client import BinanceClient
from app.models.exchange_account import ExchangeAccount
from app.models.strategy_instance import StrategyInstance
from app.services import external_close_pnl as X


def main(argv: list[str]) -> int:
    apply = "--apply" in argv
    ids = [int(a) for a in argv if a.isdigit()]
    if not ids:
        print(__doc__)
        return 2
    with SessionLocal() as db:
        for sid in ids:
            st = db.get(StrategyInstance, sid)
            if st is None or st.stopped_at is None:
                print(f"#{sid}: 없음 또는 stopped_at 없음 → 건너뜀")
                continue
            acc = db.get(ExchangeAccount, st.exchange_account_id)
            cli = BinanceClient(api_key=decrypt_text(acc.api_key_enc), api_secret=decrypt_text(acc.api_secret_enc),
                                is_testnet=acc.is_testnet)
            now_ms = int(st.stopped_at.timestamp() * 1000) + 10 * 60 * 1000
            old = st.realized_pnl
            s = X.record_external_close_pnl(db, cli, st, now_ms=now_ms)
            if s is None:
                print(f"#{sid} {st.symbol}: 조회 실패")
                db.rollback()
                continue
            print(f"#{sid} {st.symbol} {st.side}: 외부 체결 {s['n']}건 주문 {s['order_ids']} net {s['net']:.2f} "
                  f"→ realized {old} → {st.realized_pnl}" + ("" if apply else "  (미리 보기)"))
            if apply:
                db.commit()
            else:
                db.rollback()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
