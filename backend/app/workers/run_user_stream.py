import logging
import threading
import time

from sqlalchemy import select

# logging.basicConfig 호출 (이게 없으면 logger.info 가 stdout 에 안 보임)
import app.core.logging  # noqa: F401
from app.core.crypto import decrypt_text
from app.core.database import SessionLocal
from app.core.redis_client import get_redis_client
from app.models.exchange_account import ExchangeAccount
from app.workers.binance_user_stream_consumer import BinanceUserStreamConsumer

logger = logging.getLogger(__name__)


# Fix 539: 감독이 연 서브계정 스트림 (account_id → consumer). 감독 스레드만 쓰고 heartbeat 스레드는 읽기만 한다.
_SUB_CONSUMERS: dict[int, object] = {}


def sub_health_keys(consumers: dict) -> list[str]:
    """Fix 539 — 지금 연결된 서브계정 스트림의 연결 표시 키. 끊긴·멈춘 스트림은 빼서 60초 뒤 표시가 사라지게(끊김이 보이게)."""
    out = []
    for aid, c in list(consumers.items()):
        try:
            if c.is_connected():
                out.append(f"health:user_stream:connected:{int(aid)}")
        except Exception:  # noqa: BLE001
            continue
    return out


def _heartbeat_loop() -> None:
    """별도 thread 에서 30초마다 Redis 에 heartbeat 갱신.

    consumer 의 _on_open / _on_message 가 호출 안 되어도 worker 가 살아있으면
    heartbeat 가 유지되도록 보장.
    Fix 539: 서브계정 스트림도 — 체결이 없어 조용할 때 60초 뒤 「모름」으로 바뀌던 것. 실제로 연결된 것만 갱신한다.
    """
    while True:
        try:
            client = get_redis_client()
            client.setex("health:user_stream:connected", 60, "1")
            for key in sub_health_keys(_SUB_CONSUMERS):
                client.setex(key, 60, "1")
        except Exception as e:
            logger.warning("user-stream heartbeat thread 실패: %s", e)
        time.sleep(30)

# Binance USDⓈ-M Futures user data stream WebSocket endpoints.
#   mainnet : wss://fstream.binance.com
#   testnet : wss://stream.binancefuture.com
WS_BASE_URL_MAINNET = "wss://fstream.binance.com"
WS_BASE_URL_TESTNET = "wss://stream.binancefuture.com"


SUB_SCAN_SECONDS = 300   # 서브계정 목록 다시 보는 주기(초) — 복제를 켠 계정은 재시작 없이 5분 안에 연결


def sub_stream_accounts(db, primary_id: int | None) -> list:
    """🔐 다계정 3a (2026-12-09): 주 계정 말고 스트림을 따로 열 서브계정 — 실계정(binance)·켜짐·양방향·copy_enabled.

    복제를 켜지 않은 계정은 연결하지 않는다(쓸모없는 listenKey·연결 안 만듦). id 오름차순.
    """
    rows = db.execute(
        select(ExchangeAccount).where(
            ExchangeAccount.exchange_name == "binance",
            ExchangeAccount.is_testnet.is_(False),   # primary-guard: ok — 서브계정 목록(주 계정은 아래에서 뺌)
            ExchangeAccount.is_active.is_(True),
            ExchangeAccount.hedge_mode_enabled.is_(True),
            ExchangeAccount.copy_enabled.is_(True),
        ).order_by(ExchangeAccount.id.asc())
    ).scalars().all()
    return [a for a in rows if primary_id is None or int(a.id) != int(primary_id)]


def _key_fp(account) -> str | None:
    from app.services.account_guard import key_fingerprint
    try:
        return key_fingerprint(decrypt_text(account.api_key_enc))
    except Exception:  # noqa: BLE001
        return None


def _start_sub_consumer(account):
    consumer = BinanceUserStreamConsumer(
        api_key=decrypt_text(account.api_key_enc),
        api_secret=decrypt_text(account.api_secret_enc),
        is_testnet=False,
        ws_base_url=WS_BASE_URL_MAINNET,
        account_id=int(account.id),
        health_key=f"health:user_stream:connected:{int(account.id)}",
    )
    t = threading.Thread(target=consumer.start, daemon=True, name=f"user-stream-acc{int(account.id)}")
    t.start()
    logger.info("[user-stream] 서브계정 #%s 스트림 시작", account.id)
    return consumer, t


def _sub_supervisor_loop(primary_id: int | None) -> None:
    """서브계정 스트림을 계정마다 하나씩 연다. 새로 복제를 켠 계정은 SUB_SCAN_SECONDS 안에 붙는다.

    목록에서 빠진 계정(복제 끔·꺼짐·삭제)이나 키가 바뀐 계정의 스트림은 멈춘다(옛 키로 끝없이 재연결·알림하지 않게).
    """
    started: dict[int, tuple] = {}   # account_id → (consumer, thread, 키 지문)
    while True:
        db = SessionLocal()
        try:
            want = {int(a.id): a for a in sub_stream_accounts(db, primary_id)}
            for aid in list(started):
                consumer, t, fp = started[aid]
                if aid not in want or _key_fp(want[aid]) != fp:
                    consumer.stop()
                    del started[aid]
                    _SUB_CONSUMERS.pop(aid, None)
                    logger.info("[user-stream] 서브계정 #%s 스트림 멈춤(복제 끔·꺼짐·키 변경)", aid)
            for aid, acc in want.items():
                cur = started.get(aid)
                if cur is None or not cur[1].is_alive():
                    try:
                        consumer, t = _start_sub_consumer(acc)
                        started[aid] = (consumer, t, _key_fp(acc))
                        _SUB_CONSUMERS[aid] = consumer
                    except Exception as e:  # noqa: BLE001 — 한 계정 실패가 다른 계정·주 계정을 막지 않게
                        logger.warning("[user-stream] 서브계정 #%s 스트림 시작 실패: %s", acc.id, type(e).__name__)
        except Exception as e:  # noqa: BLE001
            logger.warning("[user-stream] 서브계정 목록 조회 실패: %s", type(e).__name__)
        finally:
            db.close()
        time.sleep(SUB_SCAN_SECONDS)


def main() -> None:
    db = SessionLocal()
    try:
        # 여러 active 계정이 있을 때 가장 작은 id (= 가장 먼저 등록된 계정) 사용.
        # MultipleResultsFound 방지 + 신규 계정이 들어와도 stream 안정성 유지.
        from app.services.primary_account import primary_account  # Fix 529 주 계정 (실계정 여러 개여도 멈추지 않게)
        account = primary_account(db)
        if not account:
            raise RuntimeError("No active Binance exchange account found")

        api_key = decrypt_text(account.api_key_enc)
        api_secret = decrypt_text(account.api_secret_enc)
        ws_base_url = WS_BASE_URL_TESTNET if account.is_testnet else WS_BASE_URL_MAINNET
        print(f"[user-stream] is_testnet={account.is_testnet}, ws_base_url={ws_base_url}")

        # heartbeat thread 시작 (consumer 와 별개로 worker 자체 생존 신호)
        hb_thread = threading.Thread(target=_heartbeat_loop, daemon=True, name="user-stream-heartbeat")
        hb_thread.start()
        logger.info("[user-stream] heartbeat thread started")

        # 🔐 다계정 3a: 복제를 켠 서브계정마다 스트림(실계정 주 계정일 때만 — 테스트넷 주 계정이면 서브 실계정을 붙이지 않는다)
        if not account.is_testnet:
            threading.Thread(target=_sub_supervisor_loop, args=(int(account.id),), daemon=True,
                             name="user-stream-sub-supervisor").start()

        consumer = BinanceUserStreamConsumer(
            api_key=api_key,
            api_secret=api_secret,
            is_testnet=account.is_testnet,
            ws_base_url=ws_base_url,
            account_id=int(account.id),   # 🔐 3a: 주 계정 스트림도 주 계정 전략에만 붙인다(같은 종목·방향 서브 전략과 섞이지 않게)
        )
        consumer.start()
    finally:
        db.close()


if __name__ == "__main__":
    main()
