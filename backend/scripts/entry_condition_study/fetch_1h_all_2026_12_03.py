"""여러 봉 감시 연구(2026-12-03 사장님 「4시간봉과 1일봉 그리고 1시간봉등등 … 모든 봉을 참고해서 감시 수를 확보」)용 자료.

USDT 무기한 선물 전 종목 1시간봉 180일 → cache_1h_all/<SYM>.json ([t,o,h,l,c,v] 리스트).
공개 시세만 · 읽기만 · 로컬 PC 에서 실행(운영 서버 IP 와 무관). 이미 받은 종목은 건너뛴다.
무게: klines limit 1000 = 5 · 종목당 5요청 · 0.2초 간격(≈1,500/분 < 2,400).
"""
import json
import os
import sys
import time
import urllib.request

B = "https://fapi.binance.com"
H = 3_600_000
DAYS = 180
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "cache_1h_all")


def get(path):
    for k in range(4):
        try:
            return json.load(urllib.request.urlopen(B + path, timeout=20))
        except Exception as e:  # noqa: BLE001
            code = getattr(e, "code", None)
            if code in (418, 429):
                print("차단/한도", code, "— 중단", flush=True)
                sys.exit(2)
            print("retry", path[:70], e, flush=True)
            time.sleep(3 * (k + 1))
    return None


def main():
    os.makedirs(OUT, exist_ok=True)
    info = get("/fapi/v1/exchangeInfo")
    syms = sorted(s["symbol"] for s in info["symbols"]
                  if s["quoteAsset"] == "USDT" and s["contractType"] == "PERPETUAL" and s["status"] == "TRADING")
    print("종목", len(syms), flush=True)
    now = int(time.time() * 1000) // H * H
    start0 = now - DAYS * 86_400_000
    for n, s in enumerate(syms):
        fn = os.path.join(OUT, f"{s}.json")
        if os.path.exists(fn):
            continue
        rows, st = [], start0
        while st < now:
            d = get(f"/fapi/v1/klines?symbol={s}&interval=1h&startTime={st}&limit=1000")
            time.sleep(0.2)
            if not d:
                break
            rows += [[r[0], float(r[1]), float(r[2]), float(r[3]), float(r[4]), float(r[7])] for r in d]
            if len(d) < 1000:
                break
            st = d[-1][0] + H
        rows = [r for r in rows if r[0] + H <= now]          # 마감된 봉만
        with open(fn, "w") as f:
            json.dump(rows, f)
        if n % 50 == 0:
            print(n, len(syms), s, len(rows), flush=True)
    print("done", flush=True)


if __name__ == "__main__":
    main()
