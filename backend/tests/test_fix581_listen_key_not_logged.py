"""Fix 581 — 체결 알림 접속용 임시 키(listenKey)가 로그·알림·Sentry 메시지에 찍히지 않는다.

실제 websocket 라이브러리로 로컬 서버에 접속시켜(거래소 접속 없음) 거절·바로 끊김 두 경우를 본다.
"""
from __future__ import annotations

import logging
import socket
import threading

import pytest

from app.workers import binance_user_stream_consumer as mod

KEY = "FAKE" + "k3y" * 20  # 시험용 가짜 값(64자 안팎)


@pytest.fixture
def local_server():
    """연결마다 요청 첫 줄을 기록하고 reply 를 돌려준 뒤 끊는다."""
    srv = socket.socket()
    srv.bind(("127.0.0.1", 0))
    srv.listen(5)
    state = {"reply": b"", "seen": []}

    def run():
        while True:
            try:
                c, _ = srv.accept()
            except OSError:
                return
            with c:
                state["seen"].append(c.recv(4096).split(b"\r\n")[0].decode())
                if state["reply"]:
                    c.sendall(state["reply"])

    threading.Thread(target=run, daemon=True).start()
    state["url"] = f"ws://127.0.0.1:{srv.getsockname()[1]}"
    yield state
    srv.close()


@pytest.mark.parametrize("reply", [
    b"HTTP/1.1 401 Unauthorized\r\nContent-Length: 0\r\n\r\n",
    b"",
], ids=["거절 401", "바로 끊김"])
def test_listen_key_never_logged(local_server, monkeypatch, caplog, reply):
    local_server["reply"] = reply
    out: list[str] = []
    monkeypatch.setattr(mod, "_set_user_stream_health", lambda *a, **k: None)
    monkeypatch.setattr(mod, "capture_strategy_event", lambda m, **k: out.append(f"{m} {k.get('error')} {k.get('extras')}"))
    c = mod.BinanceUserStreamConsumer(api_key="a", api_secret="b", is_testnet=True,
                                      ws_base_url=local_server["url"], account_id=7, health_key="t:7")
    monkeypatch.setattr(c, "_notify_system_error", out.append)
    monkeypatch.setattr(c.client, "start_user_stream", lambda: {"listenKey": KEY})
    real_error = c._on_error

    def stop_after_error(ws, err):
        real_error(ws, err)
        c._stopped = True

    monkeypatch.setattr(c, "_on_error", stop_after_error)
    monkeypatch.setattr(mod.time, "sleep", lambda s: setattr(c, "_stopped", True))
    with caplog.at_level(logging.DEBUG):
        c.start()

    assert KEY not in caplog.text, "listenKey 가 로그에 찍혔다"
    assert any(f"/private/ws?listenKey={KEY}" in s for s in local_server["seen"])  # 접속 주소 자체는 그대로
    assert "Starting Binance user stream consumer" in caplog.text
    assert "account=7" in caplog.text
    assert out or "Binance user stream error" in caplog.text  # 오류 경로를 실제로 지났다
    assert KEY not in "\n".join(out)
