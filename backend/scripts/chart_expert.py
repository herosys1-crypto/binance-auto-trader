"""차트 전문가 도구 — 바이낸스 선물 한 종목을 15분·1시간·4시간·1일봉에서 함께 잰다 (읽기 전용 · 공개 시세만 · 주문 없음).

사용: python scripts/chart_expert.py MAGMAUSDT [YYYY-MM-DDTHH:MM (KST, 과거 시점)]
마감한 봉만 쓴다. chart-expert 에이전트(.claude/agents/chart-expert.md)가 이 숫자를 근거로 판단한다.
"""
import datetime as dt
import json
import re
import sys
import urllib.parse
import urllib.request
from pathlib import Path

sys.path.append(str(Path(__file__).resolve().parents[1] / "app" / "services"))
import chart_shapes  # noqa: E402 — 차트 모양·추세선(QuantHarness 방식)

BASE = "https://fapi.binance.com/fapi/v1/"
KST = dt.timezone(dt.timedelta(hours=9))
FRAMES = (("15분", "15m", 900), ("1시간", "1h", 3600), ("4시간", "4h", 14400), ("1일", "1d", 86400))


def fetch(path: str, **params):
    url = BASE + path + "?" + urllib.parse.urlencode(params)
    with urllib.request.urlopen(url, timeout=20) as res:
        return json.load(res)


def ema(xs, n):
    out, a = [xs[0]], 2 / (n + 1)
    for x in xs[1:]:
        out.append(a * x + (1 - a) * out[-1])
    return out


def rsi(c, n):
    ch = [b - a for a, b in zip(c, c[1:])]
    up = sum(max(x, 0) for x in ch[:n]) / n
    dn = sum(max(-x, 0) for x in ch[:n]) / n
    for x in ch[n:]:
        up, dn = (up * (n - 1) + max(x, 0)) / n, (dn * (n - 1) + max(-x, 0)) / n
    return 50.0 if up + dn == 0 else 100 * up / (up + dn)


def measure(bars):
    """마감 봉 [t,o,h,l,c,v] 60개 이상 → 지표 dict. 부족하면 None."""
    if len(bars) < 60:
        return None
    h, l, c, v = ([b[i] for b in bars] for i in (2, 3, 4, 5))
    fast = [a - b for a, b in zip(ema(c, 12), ema(c, 26))]
    slow = ema(fast, 9)
    hist = [a - b for a, b in zip(fast, slow)]
    obv = [0.0]
    for i in range(1, len(c)):
        obv.append(obv[-1] + (v[i] if c[i] > c[i - 1] else -v[i] if c[i] < c[i - 1] else 0))
    w = c[-20:]
    mid = sum(w) / 20
    sd = (sum((x - mid) ** 2 for x in w) / 20) ** 0.5
    tp = [(a + b + d) / 3 for a, b, d in zip(h[-9:], l[-9:], c[-9:])]
    m = sum(tp) / 9
    dev = sum(abs(x - m) for x in tp) / 9
    ob_hi, ob_lo = max(obv), min(obv)
    run = 1
    while run < len(hist) - 1 and (hist[-run] - hist[-run - 1]) * (hist[-1] - hist[-2]) > 0:
        run += 1
    cross = next((i for i in range(1, len(hist)) if hist[-i] * hist[-i - 1] <= 0), None)
    return {
        "close": c[-1], "hist": hist[-1], "hist_pct": 100 * hist[-1] / c[-1], "hist_up": hist[-1] > hist[-2], "hist_run": run - 1,
        "fast": fast[-1], "slow": slow[-1], "cross_ago": cross,
        "bb_pos": 50.0 if sd == 0 else 100 * (c[-1] - mid + 2 * sd) / (4 * sd), "bb_width": 100 * 4 * sd / mid,
        "rsi6": rsi(c, 6), "rsi14": rsi(c, 14), "cci9": 0.0 if dev == 0 else (tp[-1] - m) / (0.015 * dev),
        "obv_pos": 50.0 if ob_hi == ob_lo else 100 * (obv[-1] - ob_lo) / (ob_hi - ob_lo), "obv_drop": 0.0 if ob_hi <= min(obv[:obv.index(ob_hi) + 1]) else 100 * (ob_hi - obv[-1]) / (ob_hi - min(obv[:obv.index(ob_hi) + 1])), "obv_up": obv[-1] > sum(obv[-20:]) / 20,
        "vol_x": v[-1] / max(sum(v[-21:-1]) / 20, 1e-12),
        "new_high": max(h[-5:]) >= max(h[-60:]), "obv_new_high": max(obv[-5:]) >= max(obv[-60:]),
        "new_low": min(l[-5:]) <= min(l[-60:]), "obv_new_low": min(obv[-5:]) <= min(obv[-60:]),
    }


def extra(bars):
    """밖의 도구에서 가져온 참고값: ATR14 %, 50봉 평균에서 떨어진 정도(z), 20봉 효율비(1=곧게 감, 0=제자리)."""
    h, l, c = ([b[i] for b in bars] for i in (2, 3, 4))
    a = h[0] - l[0]
    for i in range(1, len(c)):
        a += (max(h[i] - l[i], abs(h[i] - c[i - 1]), abs(l[i] - c[i - 1])) - a) / 14
    w = c[-50:]
    m = sum(w) / 50
    sd = (sum((x - m) ** 2 for x in w) / 49) ** 0.5
    path = sum(abs(x - y) for x, y in zip(c[-20:], c[-21:-1]))
    return {"atr_pct": 100 * a / c[-1], "z": 0.0 if sd == 0 else (c[-1] - m) / sd, "er": 0.0 if path == 0 else abs(c[-1] - c[-21]) / path}


def shape_words(bars):
    """마지막 봉의 모양·추세선과 최근 3봉 안에 나온 모양 신호."""
    cut = lambda k: [[b[i] for b in bars[:len(bars) - k]] for i in (1, 2, 3, 4)]   # noqa: E731
    now = chart_shapes.read(*cut(0))
    if now is None:
        return "읽을 수 없음"
    seen = [f"{n}({'LONG' if d > 0 else 'SHORT'} 쪽, {'이번 봉' if k == 0 else f'{k}봉 전'})" for k in range(3) for n, d in (chart_shapes.read(*cut(k)) or {"signals": []})["signals"]]
    return f"{now['shape']} · 지지선 {now['sup']:.5g} 저항선 {now['res']:.5g} · 그 사이 {now['pos']:.0f}% 자리 · 신호 {', '.join(seen) or '없음'}"


def crowd(sym):
    """계정 쏠림·미결제약정·체결 주도(공개 자료). 참고만 — 5년 시험에서 예측력은 탈락."""
    url = "https://fapi.binance.com/futures/data/"
    get = lambda name: json.load(urllib.request.urlopen(f"{url}{name}?" + urllib.parse.urlencode({"symbol": sym, "period": "1h", "limit": 25}), timeout=20))   # noqa: E731
    a, t, o, k = (get(n) for n in ("globalLongShortAccountRatio", "topLongShortPositionRatio", "openInterestHist", "takerlongshortRatio"))
    if not (a and t and o and k):
        return "자료 없음"
    oi = 100 * (float(o[-1]["sumOpenInterest"]) / float(o[0]["sumOpenInterest"]) - 1)
    return f"전체 계정 LONG {100 * float(a[-1]['longAccount']):.0f}% · 상위 거래자 포지션 LONG {100 * float(t[-1]['longAccount']):.0f}% · 미결제약정 24시간 {oi:+.0f}% · 시장가 매수/매도 {float(k[-1]['buySellRatio']):.2f}"


def bar_word(hist: float, up: bool) -> str:
    """막대가 0 에서 멀어지면 커짐, 가까워지면 줄어듦."""
    return ("양수" if hist >= 0 else "음수") + (" 커지는 중" if (hist >= 0) == up else " 줄어드는 중")


def tier(multiple: float) -> str:
    """사장님이 정한 단계: 30일 저가 대비 3·10·20배."""
    return "초극단(20배↑)" if multiple >= 20 else "극단(10배↑)" if multiple >= 10 else "일반(3배↑)" if multiple >= 3 else "단계 아님(3배 미만)"


def main(argv):
    if len(argv) < 2 or not re.fullmatch(r"\w{4,30}", argv[1]):
        print(__doc__)
        return 2
    sym = argv[1].upper()
    now = dt.datetime.strptime(argv[2], "%Y-%m-%dT%H:%M").replace(tzinfo=KST) if len(argv) > 2 else dt.datetime.now(KST)
    ms = int(now.timestamp() * 1000)
    print(f"{sym} · {now:%Y-%m-%d %H:%M} KST 기준 · 마감한 봉만")
    for name, iv, sec in FRAMES:
        raw = fetch("klines", symbol=sym, interval=iv, limit=499, endTime=ms)
        bars = [[float(x) for x in b[:6]] for b in raw if b[0] + sec * 1000 <= ms]
        if iv == "1h" and bars:
            month = [b for b in fetch("klines", symbol=sym, interval="4h", limit=180, endTime=ms)]
            top = max(float(b[2]) for b in month[-42:])
            k = max(range(len(month) - min(42, len(month)), len(month)), key=lambda i: float(month[i][2]))
            low = min(float(b[3]) for b in month[:k + 1])
            print(f"크기: 30일 저가 {low:g} → 7일 고가 {top:g} = {top / low:.1f}배 · {tier(top / low)} · 고가에서 {100 * (bars[-1][4] / top - 1):+.0f}%")
        x = measure(bars)
        if x is None:
            print(f"[{name}] 봉 부족({len(bars)}개) — 판단 제외")
            continue
        div = "가격만 새 고가(OBV 못 따라옴)" if x["new_high"] and not x["obv_new_high"] else "가격만 새 저가(OBV 버팀)" if x["new_low"] and not x["obv_new_low"] else "없음"
        cross = "없음" if x["cross_ago"] is None else f"{x['cross_ago']}봉 전"
        print(f"[{name}] 종가 {x['close']:g} | MACD 막대 {x['hist']:+.4g}({x['hist_pct']:+.2f}%) {bar_word(x['hist'], x['hist_up'])} {x['hist_run']}봉 · 빠른 선 {x['fast']:+.4g} 느린 선 {x['slow']:+.4g} · 교차 {cross}"
              f" | OBV 위치 {x['obv_pos']:.0f}%(최고에서 {x['obv_drop']:.0f}% 줄어듦) {'평균 위' if x['obv_up'] else '평균 아래'} · 어긋남 {div} | 볼밴 {x['bb_pos']:.0f}% 폭 {x['bb_width']:.0f}% | RSI6 {x['rsi6']:.0f} RSI14 {x['rsi14']:.0f} CCI9 {x['cci9']:+.0f} | 거래량 {x['vol_x']:.1f}배")
        e = extra(bars)
        print(f"   모양: {shape_words(bars)} | ATR {e['atr_pct']:.1f}% · 50봉 평균에서 {e['z']:+.1f}σ · 효율비 {e['er']:.2f}")
    if len(argv) < 3:
        p = fetch("premiumIndex", symbol=sym)
        print(f"펀딩 {100 * float(p['lastFundingRate']):+.4f}% · 표시가 {float(p['markPrice']):g}")
        try:
            print(f"쏠림(참고만): {crowd(sym)}")
        except (OSError, ValueError, KeyError, ZeroDivisionError) as err:
            print(f"쏠림: 읽지 못함({type(err).__name__})")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
