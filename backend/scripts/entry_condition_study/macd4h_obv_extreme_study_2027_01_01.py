"""극단 급등 코인의 4시간봉 MACD 막대·두 선·OBV 로 하락 판단 (2027-01-01 사장님 「macd와 obv 봐 그리고 macd 막대와 선의 움직을 봐」).

고정(돌리기 전 · 배수 3·10 은 사장님 기준, 나머지는 Claude가 정함). 684종목 4시간봉 2021~2026-11. 최근 7일 최고가가 그 앞 30일 최저가의 M 배 이상(M 3·10) · 24시간 거래대금 1천만 이상.
 자리(최고가마다 처음 한 번, 마감된 봉): ① 막대가 양수인데 2봉 연속 줄어듦 ② 막대가 음수로 바뀜(두 선 교차) ③ 음수 막대가 2봉 연속 커짐 ④ 빠른 선이 0 아래로.
 ②③ 은 그때 OBV 되돌림(폭등 동안 쌓은 양 기준) 25% 미만(버팀) / 이상(꺾임)으로 나눈다.
 결과: 14일 안 새 최고가 비율 · 7일 뒤 가격(중앙) · 7일 안에 먼저 더 오른 폭(상위 25%) · SHORT 다음 봉 시가, 손절 35 익절 40, 7일(비용 0.2% + 실제 펀딩).
 쓸 만함 = 21~23·24~26 둘 다 40건 이상·평균 > 0, 24~26 날짜 묶음 90% 하한·5일·5종목 빼기 > 0. 주문 없음."""
import os, sys, json, time, urllib.request
import numpy as np
from concurrent.futures import ProcessPoolExecutor
import last_peak_study_2026_12_31 as X
import wait_and_strike_study_2027_01_01 as W
from big_win_short_funding_lib import fund
NM = ("① 막대 2봉 줄어듦", "② 막대 음수 전환", "③ 음수 막대 커짐", "④ 빠른 선 0 아래")


def ind(c, q):
    m = X.ema(c, 12) - X.ema(c, 26); s = X.ema(m, 9); return m, s, m - s, np.cumsum(np.sign(np.diff(c, prepend=c[0])) * q / c)


def flags(m, hs, i): return (hs[i] > 0 and hs[i] < hs[i - 1] < hs[i - 2], hs[i] < 0 <= hs[i - 1], hs[i] < hs[i - 1] < hs[i - 2] and hs[i - 1] < 0, m[i] < 0 <= m[i - 1])


def sym(j):
    o, h, l, c, q, ok = X.bars4(j, X.J["t0"] * 3600); f = np.where(ok)[0]
    if len(f) < 300: return []
    a0, z0 = f[0], f[-1] + 1; o, h, l, c, q, ok = (x[a0:z0] for x in (o, h, l, c, q, ok)); t = X.J["t0"] * 3600 + np.arange(a0, z0) * 14400
    g = c[np.maximum.accumulate(np.where(np.isfinite(c), np.arange(len(c)), 0))]; o, h, l, c = (np.where(np.isfinite(x), x, g) for x in (o, h, l, c)); q = np.nan_to_num(q); m, s, hs, ob = ind(c, q); kf, rf = fund(X.J["syms"][j]); seen = set(); out = []
    for i in range(230, len(c) - 1):
        if q[i - 5:i + 1].sum() < 1e7: continue
        p = i - 41 + int(np.argmax(h[i - 41:i + 1])); a = max(0, p - 180) + int(np.argmin(l[max(0, p - 180):p + 1])); G = h[p] / l[a]
        if G < 3 or i == p: continue
        for z, y in enumerate(flags(m, hs, i)):
            if not y or (p, z) in seen or not ok[i - 48:i + 1].all(): continue
            seen.add((p, z)); mx = ob[a:i + 1].max(); dr = (mx - ob[i]) / max(mx - ob[a], 1e-9); e = o[i + 1]
            if t[i] < 1609459200 or t[i] > 1796083200 - 14 * 86400: continue
            n1 = min(len(c), i + 43); r, k = W.walk(o[:n1], h[:n1], l[:n1], c[:n1], i + 1, e, -1, .35, .40, False); fd = 0.
            if len(kf): u, v = np.searchsorted(kf, [t[i + 1] // 3600 + 1, t[k] // 3600 + 5]); fd = rf[u:v].sum()
            out.append((z, G, dr, 0, int(t[i + 1]), int(t[k]), X.J["syms"][j], r - .002 + fd, bool((h[i + 1:i + 85] > h[p]).any()), c[min(len(c) - 1, i + 42)] / e - 1, h[i + 1:n1].max() / e - 1))
    return out


def magma():
    k = [b for b in json.load(urllib.request.urlopen("https://fapi.binance.com/fapi/v1/klines?symbol=MAGMAUSDT&interval=4h&limit=1000", timeout=20)) if b[6] < time.time() * 1000]
    h, l, c, q = (np.array([float(b[n]) for b in k]) for n in (2, 3, 4, 7)); m, s, hs, ob = ind(c, q); a = len(c) - 200 + int(np.argmin(l[-200:])); print(f"MAGMA 30일 최저 {l[a]} 최고 {h[-60:].max()} = {h[-60:].max()/l[a]:.0f}배")
    for i in range(len(c) - 34, len(c)): mx = ob[a:i + 1].max(); print(time.strftime("%m-%d %H", time.localtime(k[i][0] / 1000)), f"고 {h[i]:.3f} 종 {c[i]:.3f} 빠른선 {m[i]:+.3f} 느린선 {s[i]:+.3f} 막대 {hs[i]:+.3f} OBV {ob[i]/1e9:.2f}B 되돌림 {(mx-ob[i])/max(mx-ob[a],1e-9)*100:.0f}%", " ".join(NM[z][0] for z, y in enumerate(flags(m, hs, i)) if y))


def main():
    if "magma" in sys.argv: return magma()
    with ProcessPoolExecutor(5) as ex: R = [y for x in ex.map(sym, range(len(X.J["syms"])), chunksize=8) for y in x]
    for M in (3, 10):
        for z in range(4):
            for tag, f in (("전체", lambda r: 1), ("OBV 버팀", lambda r: r[2] < .25), ("OBV 꺾임", lambda r: r[2] >= .25))[:3 if z in (1, 2) else 1]:
                for y, b in (("21~23", 0), ("24~26", 1)):
                    V = [r for r in R if r[0] == z and r[1] >= M and f(r) and (r[4] >= 1704067200) == bool(b)]
                    if len(V) < 6: print(f"{M}배 {NM[z]} {tag} {y} {len(V)}건"); continue
                    print(f"{M}배 {NM[z]} {tag} {y} 새 고점 {np.mean([r[8] for r in V])*100:2.0f}% 7일뒤 {np.median([r[9] for r in V])*100:+3.0f}%(내림 {np.mean([r[9] < 0 for r in V])*100:.0f}%) 먼저 더 오름 {np.median([r[10] for r in V])*100:.0f}/{np.quantile([r[10] for r in V], .75)*100:.0f}% | SHORT", W.show(W.stat(V)))


if __name__ == "__main__": main()
