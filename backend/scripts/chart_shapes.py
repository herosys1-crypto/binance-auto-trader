"""차트 모양·추세선 읽기 (QuantHarness 의 「추세선 + 교과서 모양」을 숫자 규칙으로 옮김 · 순수 계산).

입력은 마감한 봉 51개 이상의 시·고·저·종 목록(마지막 = 지금 봉). 선은 지금 봉을 뺀 앞 50봉 종가로만 긋는다 → 지금 봉이 그 선을 깼는지 본다.
추세선 = 종가를 한쪽에 모두 두는 직선 중 오차 제곱합이 가장 작은 것(QuantHarness 와 같은 정의, 여기서는 식으로 바로 푼다).
교과서 16모양 중 갭이 필요한 「섬꼴 반전」은 24시간 시장이라 뺐다. 문턱 숫자는 Claude가 정함."""
N = 50


def line(y, support):
    """(기울기, 0번 봉 값) — support 면 모든 종가 아래, 아니면 모든 종가 위."""
    n = len(y); mx = (n - 1) / 2; my = sum(y) / n
    b = sum((i - mx) * v for i, v in enumerate(y)) / (n * (n * n - 1) / 12)
    d = [v - b * i for i, v in enumerate(y)]; p = d.index(min(d) if support else max(d)); yp = y[p]
    lo, hi, sxy, sxx = -1e300, 1e300, 0.0, 0
    for i, v in enumerate(y):
        k = i - p
        if k == 0: continue
        g = (v - yp) / k; sxy += k * (v - yp); sxx += k * k
        if (k > 0) == support: hi = min(hi, g)
        else: lo = max(lo, g)
    s = min(max(sxy / sxx, lo), hi)
    return s, yp - s * p


def channel(c):
    """앞 50봉 → (모양, 지금 봉 자리의 지지선, 저항선, 평균 폭). 폭이 없으면 None."""
    y = c[-N - 1:-1]; a, a0 = line(y, True); r, r0 = line(y, False); m = N - 1
    w0, w1 = r0 - a0, r0 + r * m - a0 - a * m; w = (w0 + w1) / 2
    if w <= 0: return None
    R, P = r * m / w, a * m / w; f = .25
    if abs(R) < f and abs(P) < f: k = "박스"
    elif abs(R) < f and P >= f: k = "상승 삼각형"
    elif abs(P) < f and R <= -f: k = "하락 삼각형"
    elif R <= -f and P >= f: k = "대칭 삼각형"
    elif R >= f and P >= f: k = "상승 쐐기" if w1 < .6 * w0 else "벌어지는 모양" if w1 > 1.67 * w0 else "상승 채널"
    elif R <= -f and P <= -f: k = "하락 쐐기" if w1 < .6 * w0 else "벌어지는 모양" if w1 > 1.67 * w0 else "하락 채널"
    else: k = "벌어지는 모양"
    return k, a0 + a * N, r0 + r * N, w


def tops(o, h, l, c):
    """꼭대기 모양(지금 봉에서 막 완성된 것만). 바닥 모양은 가격을 1/x 로 뒤집어 같은 함수로 본다."""
    h, l, c = h[-N - 1:], l[-N - 1:], c[-N - 1:]; out = []
    pv = [i for i in range(3, N - 3) if h[i] == max(h[i - 3:i + 4]) and h[i] > h[i - 1]]
    if len(pv) >= 2:
        a, b = pv[-2:]; neck = min(l[a:b + 1]); t = min(h[a], h[b])
        if 8 <= b - a <= 40 and abs(h[a] / h[b] - 1) <= .03 and neck <= .95 * t and c[-1] < neck <= min(c[b:-1]): out.append("이중")
    if len(pv) >= 3:
        a, b, d = pv[-3:]; i, j = l.index(min(l[a:b + 1]), a), l.index(min(l[b:d + 1]), b)
        if h[b] >= 1.03 * max(h[a], h[d]) and abs(h[a] / h[d] - 1) <= .05 and j > i:
            g = (l[j] - l[i]) / (j - i); nk = lambda x: l[j] + g * (x - j)
            if nk(N) > 0 and c[-1] < nk(N) and all(c[x] >= nk(x) for x in range(d, N)): out.append("머리어깨")
    lo = min(l[:-1]); m = l.index(lo); top = max(h[max(0, m - 10):m + 1]); ag = N - 1 - m
    if 4 <= ag <= 20 and top / lo >= 1.15 and max(h[m + 1:-1]) <= lo + .5 * (top - lo) and c[-1] < min(l[-5:-1]) <= c[-2]: out.append("깃발")
    hi = max(h); m = len(h) - 1 - h[::-1].index(hi); bs = min(l[max(0, m - 10):m + 1]); ag = N - m
    if 3 <= ag <= 10 and hi / bs >= 1.15 and c[-1] <= hi - .7 * (hi - bs) < c[-2]: out.append("V자")
    y = [v / c[0] for v in c[1:]]; mx = (N - 1) / 2; x2 = [(i - mx) ** 2 for i in range(N)]; m2 = sum(x2) / N; my = sum(y) / N
    b1 = sum((i - mx) * v for i, v in enumerate(y)) / sum(x2); q = sum((z - m2) * v for z, v in zip(x2, y)) / sum((z - m2) ** 2 for z in x2)
    if q < 0:
        vx = mx - b1 / (2 * q); sst = sum((v - my) ** 2 for v in y); sse = sum((v - my - b1 * (i - mx) - q * (x2[i] - m2)) ** 2 for i, v in enumerate(y))
        if 15 <= vx <= 35 and sst > 0 and 1 - sse / sst >= .7 and -q * mx * mx >= .08: out.append("둥근")
    return out


def read(o, h, l, c):
    """{모양, 지지선, 저항선, 위치(%), 신호[(이름, +1 LONG/-1 SHORT)]} · 봉이 모자라거나 값이 이상하면 None."""
    if min(map(len, (o, h, l, c))) < N + 1 or min(l[-N - 1:]) <= 0: return None
    ch = channel(c)
    if ch is None: return None
    k, a, r, w = ch; x = c[-1]; sig = []
    if x > r: sig.append((k + " 위로 깸", 1))
    elif x < a: sig.append((k + " 아래로 깸", -1))
    elif w / x >= .04:
        if l[-1] <= a + .1 * w and x > o[-1]: sig.append(("지지선에서 튐", 1))
        if h[-1] >= r - .1 * w and x < o[-1]: sig.append(("저항선에서 막힘", -1))
    sig += [(n + (" 꼭대기" if n != "깃발" else " 하락"), -1) for n in tops(o, h, l, c)]
    f = [[1 / v for v in z[-N - 1:]] for z in (o, l, h, c)]
    sig += [(n + (" 바닥" if n != "깃발" else " 상승"), 1) for n in tops(*f)]
    return {"shape": k, "sup": a, "res": r, "pos": 100 * (x - a) / (r - a) if r > a else 50.0, "signals": sig}
