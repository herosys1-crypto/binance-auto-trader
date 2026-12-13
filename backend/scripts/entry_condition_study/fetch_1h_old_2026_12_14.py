"""급등 정점 손절 자리 진입 연구(2026-12-14)용 — 앞 기간(연구에 안 쓴 자료) 1시간봉 → cache_1h_old/<SYM>.json.
종목 = cache_1h_all 과 같은 목록(지금 거래 중인 종목만 = 생존 편향 있음). 공개 시세만 · 로컬 PC. 무게·차단 처리 = fetch_1h_all_2026_12_03.
"""
import json, os, time
import fetch_1h_all_2026_12_03 as F
D = os.path.dirname(os.path.abspath(__file__)); OUT = os.path.join(D, "cache_1h_old")
S0 = 1733011200000          # 2024-12-01 UTC


def main():
    os.makedirs(OUT, exist_ok=True)
    names = sorted(x[:-5] for x in os.listdir(F.OUT) if x.endswith(".json"))
    for n, s in enumerate(names):
        fn = os.path.join(OUT, s + ".json")
        if os.path.exists(fn): continue
        new = json.load(open(os.path.join(F.OUT, s + ".json")))
        end = new[0][0] if new else 1780704000000
        rows, st = [], S0
        while st < end:
            d = F.get(f"/fapi/v1/klines?symbol={s}&interval=1h&startTime={st}&endTime={end - 1}&limit=1000"); time.sleep(0.2)
            if d is None: rows = None; break
            if not d: break
            rows += [[r[0], float(r[1]), float(r[2]), float(r[3]), float(r[4]), float(r[7])] for r in d]
            if len(d) < 1000: break
            st = d[-1][0] + F.H
        if rows is None: print("건너뜀", s, flush=True); continue
        json.dump(rows, open(fn, "w"))
        if n % 50 == 0: print(n, len(names), s, len(rows), flush=True)
    print("done", flush=True)


if __name__ == "__main__":
    main()
