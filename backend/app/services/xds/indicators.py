"""Fix 557 지표 — 기획서 3·4·5장. 모두 확정봉 기준·인과적(봉 i 값은 봉 0..i 만 씀). 「_prev」 통계는 현재 봉 제외.
데이터 부족·분모 0 은 NaN → 조건 비교에서 False(미충족)가 된다(NaN 비교는 항상 False).

Fix 558: 운영 이미지에 numpy 가 없어 순수 파이썬(float 목록)으로 옮김 — 입력은 목록·numpy 배열 모두 받고, 출력은 float 목록.
NaN 전파 규칙은 numpy 판과 같게(결측이 낀 창·연산은 NaN, max 도 NaN 우선)."""
from __future__ import annotations

import math

NAN = float("nan")


def _fl(a) -> list[float]:
    return [float(x) for x in a]


def _max(a: float, b: float) -> float:
    """numpy.maximum 처럼 NaN 우선."""
    return NAN if (a != a or b != b) else (a if a >= b else b)


def _mean(w) -> float:
    return math.fsum(w) / len(w) if not any(x != x for x in w) else NAN


def ema(a, n: int) -> list[float]:
    """결측 봉은 NaN, 그 뒤 첫 유효값에서 다시 시작(복구)."""
    a = _fl(a); out = [NAN] * len(a); k = 2.0 / (n + 1)
    for i, x in enumerate(a):
        if x != x:
            continue
        out[i] = x if (i == 0 or out[i - 1] != out[i - 1]) else x * k + out[i - 1] * (1 - k)
    return out


def wilder(a, n: int) -> list[float]:
    """RMA — 처음 n 개 평균으로 시작, 그 전은 NaN. 결측 뒤 연속 n 개가 모이면 다시 시작."""
    a = _fl(a); out = [NAN] * len(a); run = 0
    for i, x in enumerate(a):
        if x != x:
            run = 0; continue
        run += 1
        if i > 0 and out[i - 1] == out[i - 1]:
            out[i] = (out[i - 1] * (n - 1) + x) / n
        elif run >= n:
            out[i] = _mean(a[i - n + 1:i + 1])
    return out


def rsi(c, n: int) -> list[float]:
    c = _fl(c)
    d = [c[i] - c[i - 1] for i in range(1, len(c))]                # 결측 변화는 NaN 그대로
    g = wilder([x if x != x else (x if x > 0 else 0.0) for x in d], n)
    lo = wilder([x if x != x else (-x if x < 0 else 0.0) for x in d], n)
    r = []
    for gi, li in zip(g, lo):
        if li == 0:
            r.append(100.0 if gi > 0 else NAN)
        elif gi != gi or li != li:
            r.append(NAN)
        else:
            r.append(100 - 100 / (1 + gi / li))
    return [NAN] + r if c else []


def macd(c, f=12, s=26, sig=9):
    ef, es = ema(c, f), ema(c, s)
    line = [x - y for x, y in zip(ef, es)]; sg = ema(line, sig); h = [x - y for x, y in zip(line, sg)]
    for i in range(min(s + sig, len(line))):                       # 예열 전은 NaN
        line[i] = sg[i] = h[i] = NAN
    return line, sg, h


def roll_mean(a, n: int, prev: bool = False) -> list[float]:
    """끝이 i(포함) 인 n 개 평균 · prev=True 면 끝이 i-1 (현재 봉 제외). 결측이 낀 창만 NaN."""
    a = _fl(a); out = [NAN] * len(a); off = 1 if prev else 0
    for i in range(n - 1 + off, len(a)):
        out[i] = _mean(a[i - off - n + 1:i - off + 1])
    return out


def roll_std(a, n: int, prev: bool = False) -> list[float]:
    """모표준편차(ddof=0)."""
    a = _fl(a); out = [NAN] * len(a); off = 1 if prev else 0
    for i in range(n - 1 + off, len(a)):
        w = a[i - off - n + 1:i - off + 1]; m = _mean(w)
        out[i] = math.sqrt(math.fsum((x - m) ** 2 for x in w) / n) if m == m else NAN
    return out


def cci(h, l, c, n=9) -> list[float]:
    h, l, c = _fl(h), _fl(l), _fl(c)
    tp = [(x + y + z) / 3 for x, y, z in zip(h, l, c)]; out = [NAN] * len(c)
    for i in range(n - 1, len(c)):
        w = tp[i - n + 1:i + 1]; m = _mean(w)
        if m != m:
            continue
        md = math.fsum(abs(x - m) for x in w) / n
        out[i] = (tp[i] - m) / (0.015 * md) if md > 0 else NAN
    return out


def obv(c, v) -> list[float]:
    c, v = _fl(c), _fl(v); out = []; acc = 0.0
    for i in range(len(c)):
        if i:
            d = c[i] - c[i - 1]
            s = NAN if d != d else (1.0 if d > 0 else -1.0 if d < 0 else 0.0)
            x = s * v[i]
            acc += 0.0 if x != x else x                            # 결측 봉은 OBV 변화 0
        out.append(acc)
    return out


def atr(h, l, c, n=14) -> list[float]:
    h, l, c = _fl(h), _fl(l), _fl(c)
    tr = []
    for i in range(len(c)):
        pc = c[i - 1] if i else c[0]
        tr.append(_max(h[i] - l[i], _max(abs(h[i] - pc), abs(l[i] - pc))))
    return wilder(tr, n)


def shift(a, k: int) -> list[float]:
    a = _fl(a)
    return [NAN] * min(k, len(a)) + a[:max(0, len(a) - k)]


def _div(a: float, b: float) -> float:
    """numpy 나눗셈처럼 0 으로 나누면 ±inf·NaN (예외 없음)."""
    if b == 0:
        return NAN if (a == 0 or a != a) else math.copysign(math.inf, a) * math.copysign(1.0, b)
    return a / b


def compute(o, h, l, c, v, wick_based: bool = False) -> dict:
    """기획서 3장 지표 일괄. 반환 dict 의 모든 목록 길이 = 봉 수.
    wick_based=True 면 가격 급등·ATR 이격·중심선 이격을 종가 대신 고가로(꼬리 급등 비교용 — 기획서 밖 변형)."""
    o, h, l, c, v = (_fl(x) for x in (o, h, l, c, v))
    R = range(len(c))
    line, sg, hist = macd(c)
    mid = roll_mean(c, 20); sd = roll_std(c, 20)
    up = [m + 2 * s for m, s in zip(mid, sd)]; dn = [m - 2 * s for m, s in zip(mid, sd)]
    a14 = atr(h, l, c, 14); ob = obv(c, v); vma20p = roll_mean(v, 20, prev=True)
    vm60p = roll_mean(v, 60, prev=True); vs60p = roll_std(v, 60, prev=True)
    rng = [h[i] - l[i] for i in R]; body_top = [_max(o[i], c[i]) for i in R]
    px = h if wick_based else c
    a14p = shift(a14, 1); e20 = ema(c, 20)
    uw = [(h[i] - body_top[i]) / rng[i] if rng[i] > 0 else NAN for i in R]
    X = dict(
        o=o, h=h, l=l, c=c, v=v, macd=line, signal=sg, hist=hist,
        macd_gap_pct=[_div(hist[i], c[i]) * 100 if hist[i] > 0 else 0.0 for i in R],
        rsi6=rsi(c, 6), rsi12=rsi(c, 12), rsi24=rsi(c, 24), cci9=cci(h, l, c, 9),
        obv=ob, obv_ema5=ema(ob, 5), bb_mid=mid, bb_up=up, bb_dn=dn,
        bb_up_break_pct=[_div(c[i] - up[i], up[i]) * 100 for i in R],
        percent_b=[(c[i] - dn[i]) / (up[i] - dn[i]) if up[i] - dn[i] > 0 else NAN for i in R],
        bbw=[_div(up[i] - dn[i], mid[i]) * 100 for i in R],
        atr14=a14, atr14_prev=a14p, ema7=ema(c, 7), ema20=e20,
        volume_ratio=[v[i] / vma20p[i] if vma20p[i] > 0 else NAN for i in R], vma20_prev=vma20p,
        volume_z=[(v[i] - vm60p[i]) / vs60p[i] if vs60p[i] > 0 else NAN for i in R],
        upper_wick=uw,
    )
    X["rsi_gap"] = [a - b for a, b in zip(X["rsi6"], X["rsi24"])]
    X["bb_mid_gap_pct"] = [_div(px[i] - mid[i], mid[i]) * 100 for i in R]
    X["atr_extension"] = [(px[i] - e20[i]) / a14p[i] if a14p[i] > 0 else NAN for i in R]
    ob3 = shift(ob, 3)
    X["obv_strength"] = [(ob[i] - ob3[i]) / (vma20p[i] * 3) if vma20p[i] > 0 else NAN for i in R]
    for n in (1, 3, 6, 24):
        cn = shift(c, n); X[f"pump_{n}"] = [(px[i] / cn[i] - 1) * 100 if cn[i] > 0 else NAN for i in R]
    X["shooting_star"] = [uw[i] >= 0.6 and ((min(o[i], c[i]) - l[i]) / rng[i] if rng[i] > 0 else 1) <= 0.1
                          and (abs(c[i] - o[i]) / rng[i] if rng[i] > 0 else 1) <= 0.3 for i in R]
    po, pc = shift(o, 1), shift(c, 1)
    X["bear_engulf"] = [c[i] < o[i] and pc[i] > po[i] and o[i] >= pc[i] and c[i] <= po[i] for i in R]
    pl = shift(l, 1)
    X["prev_low_break"] = [c[i] < pl[i] for i in R]
    return X
