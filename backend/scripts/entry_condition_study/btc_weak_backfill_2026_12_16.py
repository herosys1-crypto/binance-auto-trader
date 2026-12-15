"""12/16 사장님 「12/05~12/11 약세 구간 과거 자료로 계산해줘」 — Fix 552 배포(12/15) 전에 지나간 비트코인 약세 구간을
운영 판정 함수(app/services/btc_weak_short.py) 그대로 다시 돌려 본다. 참고용 숫자(그림자 기록 아님 · DB 쓰기 없음 · 공개 시세만).

운영 워커와 같게: 오늘 국면 = 어제 마감 일봉 · 약세인 날에만 4시간봉 마감마다 coin_fire(마감 4시간봉 300개, 끊김 없음)
→ 다음 4시간봉 시가 SHORT · 손절 +30% · 익절 −30% · 30일 · 1시간봉 재생(replay) · 같은 갈래·종목이 열려 있거나 진입 뒤 닫혔으면 안 엶.
종목 = 지금 거래 중인 USDT 무기한 중 underlyingType COIN (운영은 coin_symbols 표 — 조금 다를 수 있음 · 그새 상장폐지된 종목 빠짐).
사용: 이 폴더에서 py -3.14 btc_weak_backfill_2026_12_16.py
"""
import json, os, sys, time, urllib.request
from datetime import datetime, timezone
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..")))
from app.services import btc_weak_short as B

API = "https://fapi.binance.com"
H, H4, DAY = B.H, B.H4, B.DAY


def get(path):
    for k in range(4):
        try:
            return json.load(urllib.request.urlopen(API + path, timeout=20))
        except Exception:
            time.sleep(2 + 3 * k)
    return None


def kl(sym, iv, start, limit):
    r = get(f"/fapi/v1/klines?symbol={sym}&interval={iv}&startTime={start}&limit={limit}") or []
    return [{"t": int(x[0]), "o": float(x[1]), "h": float(x[2]), "l": float(x[3]), "c": float(x[4]), "v": float(x[5])} for x in r]


def d(ms):
    return datetime.fromtimestamp(ms / 1000, timezone.utc).strftime("%m-%d %H:%M")


now = int(time.time() * 1000)
daily = [b for b in kl("BTCUSDT", "1d", now - 400 * DAY, 400) if b["t"] + DAY <= now]
weak_days = []                                     # 국면 약세인 「실행 날」(= 약세 일봉 다음 날) 시작 ms
for k in range(60, len(daily)):
    if B.btc_regime(daily[:k + 1]) == B.WEAK:
        weak_days.append(daily[k]["t"] + DAY)
weak_days = [t for t in weak_days if t >= now - 30 * DAY]
print("약세 실행 날(UTC):", ", ".join(datetime.fromtimestamp(t / 1000, timezone.utc).strftime("%m-%d") for t in weak_days), flush=True)
wset = set(weak_days)

info = get("/fapi/v1/exchangeInfo")
syms = sorted(s["symbol"] for s in info["symbols"] if s.get("quoteAsset") == "USDT" and s.get("contractType") == "PERPETUAL"
              and s.get("status") == "TRADING" and s.get("underlyingType") == "COIN")
print("종목", len(syms), flush=True)
p = B.Params()
first = min(weak_days)
trades = []
for n, sym in enumerate(syms):
    bars = kl(sym, "4h", first - 302 * H4, 500)
    time.sleep(0.12)
    bars = [b for b in bars if b["t"] + H4 <= now]
    taken_until = {m: 0 for m in B.MODES}
    for j in range(1, len(bars)):
        entry_ts = bars[j]["t"]
        day0 = entry_ts - entry_ts % DAY
        if day0 not in wset or bars[j - 1]["t"] + H4 != entry_ts:
            continue
        done = bars[max(0, j - 299):j]                 # 운영: 300개 받아 마지막 = 진행 중 → 마감 299개
        if not all(done[q + 1]["t"] - done[q]["t"] == H4 for q in range(len(done) - 1)):
            continue
        fire = B.coin_fire(done, p)
        for mode, on in fire.items():
            if not on or entry_ts < taken_until[mode]:
                continue
            px = bars[j]["o"]
            hrs = kl(sym, "1h", entry_ts, 1000)
            time.sleep(0.12)
            hrs = [b for b in hrs if b["t"] + H <= now]
            z = B.replay(px, px * (1 + p.sl), px * (1 - p.tp), hrs, now)
            taken_until[mode] = z["t"] if z else 10 ** 15
            low = min((b["l"] for b in hrs), default=px)
            high = max((b["h"] for b in hrs), default=px)
            last = hrs[-1]["c"] if hrs else px
            trades.append({"mode": mode, "sym": sym, "entry": d(entry_ts), "px": px, "why": z["why"] if z else "보유 중",
                           "roi": z["roi"] if z else 100 * (-(last / px - 1) - B.COST), "closed": d(z["t"]) if z else "-",
                           "best": 100 * (1 - low / px), "worst": 100 * (high / px - 1)})
    if n % 100 == 0:
        print(" …", n, flush=True)

for mode in B.MODES:
    t = [x for x in trades if x["mode"] == mode]
    c = [x for x in t if x["why"] != "보유 중"]
    o = [x for x in t if x["why"] == "보유 중"]
    print(f"\n### {mode} ({B.MODES[mode]}) — 진입 {len(t)} · 닫힘 {len(c)} · 보유 중 {len(o)}")
    if c:
        print(f"  닫힘: 승 {sum(x['roi'] > 0 for x in c)}/{len(c)} · 합 {sum(x['roi'] for x in c):+.1f}% · 건당 {sum(x['roi'] for x in c) / len(c):+.2f}%")
    if o:
        print(f"  보유 중 평가: 합 {sum(x['roi'] for x in o):+.1f}% · 건당 {sum(x['roi'] for x in o) / len(o):+.2f}% (지금 종가 기준)")
    if t:
        print(f"  전체(평가 포함): 합 {sum(x['roi'] for x in t):+.1f}% · 건당 {sum(x['roi'] for x in t) / len(t):+.2f}%")
    for x in sorted(t, key=lambda x: x["entry"]):
        print(f"  {x['entry']} {x['sym']:14s} {x['px']:.6g} → {x['why']:4s} {x['roi']:+6.1f}% (닫힘 {x['closed']} · 최대 유리 {x['best']:.1f}% · 최대 불리 {x['worst']:.1f}%)")
