"""📡 Fix 562 공용 봉 저장소 일치 검사 (읽기 전용 · 주문·키 없음).

  python -m scripts.ws_kline_parity_check --n 50 --days 7          # 서버: Redis kc:ws:* ↔ 거래소 REST
  python -m scripts.ws_kline_parity_check --derive --n 50           # 어디서나: 1시간봉 4개 묶음 ↔ 거래소 4시간봉

비교: 시가·고가·저가·종가는 정확히 같아야 하고, 거래량은 상대 1e-6 안. 저장소에 없는 봉 = 빠짐으로 센다.
REST 무게: 종목당 2회 × 2 = 4 (50 종목 ≈ 200) · 0.25초 간격.
"""
from __future__ import annotations

import argparse
import random
import time

from app.services import ws_klines as K


def _same(a: dict, b: dict) -> bool:
    return all(a[k] == b[k] for k in "ohlc") and abs(a["v"] - b["v"]) <= 1e-6 * max(1.0, b["v"])


def compare(store_bars: list[dict], rest_bars: list[dict], since: int) -> dict:
    s = {b["t"]: b for b in store_bars if b["t"] >= since}
    r = {b["t"]: b for b in rest_bars if b["t"] >= since}
    both = s.keys() & r.keys()
    return {"rest": len(r), "missing": len(r.keys() - s.keys()), "diff": sum(not _same(s[t], r[t]) for t in both),
            "diff_t": sorted(t for t in both if not _same(s[t], r[t]))[:3]}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=50)
    ap.add_argument("--days", type=int, default=7)
    ap.add_argument("--derive", action="store_true")
    ap.add_argument("--testnet", action="store_true")
    a = ap.parse_args()
    from app.integrations.binance.client import BinanceClient, get_ip_ban_remaining_sec, set_caller
    from app.workers.market_kline_stream import PREFIX, coin_universe
    set_caller("kline_stream")
    bc = BinanceClient(api_key="", api_secret="", is_testnet=a.testnet)
    syms = coin_universe(bc.get_exchange_info())
    random.seed(562)
    pick = random.sample(syms, min(a.n, len(syms)))
    now = int(time.time() * 1000)
    since = now - a.days * 86_400_000
    store = None
    if not a.derive:
        from app.services.kline_store import RedisKlineStore
        store = RedisKlineStore(PREFIX[a.testnet], frozenset({"15m", "1h", "4h"}))
    ivs = ("1h", "4h") if a.derive else ("15m", "1h", "4h")     # 15분봉은 저장소 대조에서만(묶기 시험엔 없음)
    tot = {iv: [0, 0, 0] for iv in ivs}
    since_of = {"15m": max(since, now - 480 * K.M15), "1h": since, "4h": since}   # 15분봉은 한 번에 받을 수 있는 최근 480봉(5일)
    bad = []
    done, stopped = 0, False
    for sym in pick:
        if get_ip_ban_remaining_sec() > 0:
            print("IP 차단 — 멈춤")
            stopped = True
            break
        rest = {}
        for iv in ivs:
            lim = 300 if iv == "4h" else 499
            rest[iv] = K.merge([], K.rest_rows(bc.get_klines(symbol=sym, interval=iv, limit=lim, start_time=since_of[iv])),
                               K.STEP[iv], now, K.CAP[iv])
            time.sleep(0.25)
        if a.derive:
            mine = {"1h": rest["1h"], "4h": K.four_hour(rest["1h"], now)}
        else:
            mine = {iv: K.unpack(store.load(sym, iv)) for iv in ivs}
        for iv in ivs:
            c = compare(mine[iv], rest[iv], since_of[iv] + (4 * K.H1 if iv == "4h" else 0))
            tot[iv][0] += c["rest"]
            tot[iv][1] += c["missing"]
            tot[iv][2] += c["diff"]
            if c["missing"] or c["diff"]:
                bad.append((sym, iv, c))
        done += 1
    for iv, (n, miss, diff) in tot.items():
        print(f"{iv}: 거래소 봉 {n:,} · 저장소에 없음 {miss:,} · 값 다름 {diff:,}")
    for x in bad[:20]:
        print("  ", x)
    ok = not bad and not stopped and a.n > 0 and done == a.n and all(t[0] > 0 for t in tot.values())
    print(f"비교 종목 {done}/{a.n}" + (" · 중단됨" if stopped else ""))
    print("PASS" if ok else ("FAIL" if bad else "미완료"))


if __name__ == "__main__":
    main()
