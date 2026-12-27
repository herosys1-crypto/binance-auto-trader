"""펀딩비 전 종목 월별 공개 자료(data.binance.vision) → cache_funding_full/<종목>.json = [[ms, 비율], …]. 주문·키 없음."""
import concurrent.futures as cf, glob, io, json, os, re, urllib.request, zipfile
HERE = os.path.dirname(os.path.abspath(__file__)); OUT = os.path.join(HERE, "cache_funding_full"); os.makedirs(OUT, exist_ok=True)


def get(u):
    for k in range(3):
        try:
            return urllib.request.urlopen(u, timeout=30).read()
        except Exception:
            if k == 2:
                raise


def one(s):
    p = os.path.join(OUT, s + ".json")
    if os.path.exists(p):
        return s, -1
    pre = f"data/futures/um/monthly/fundingRate/{urllib.parse.quote(s)}/"
    keys = re.findall(r"<Key>([^<]+\.zip)</Key>", get(f"https://s3-ap-northeast-1.amazonaws.com/data.binance.vision?prefix={pre}").decode())
    rows = {}
    for k in keys:
        z = zipfile.ZipFile(io.BytesIO(get("https://data.binance.vision/" + urllib.parse.quote(k))))
        for ln in z.read(z.namelist()[0]).decode().splitlines():
            a = ln.split(",")
            if a[0].isdigit():
                rows[int(a[0])] = float(a[-1])
    json.dump(sorted(rows.items()), open(p, "w"))
    return s, len(rows)


if __name__ == "__main__":
    import urllib.parse
    S = sorted(os.path.basename(f)[:-8] for f in glob.glob(os.path.join(HERE, "cache_daily_vision", "*_1d.json")))
    S = ["BTCUSDT", "ETHUSDT"] + [s for s in S if s not in ("BTCUSDT", "ETHUSDT")]
    bad = []
    with cf.ThreadPoolExecutor(24) as ex:
        fu = {ex.submit(one, s): s for s in S}
        for i, f in enumerate(cf.as_completed(fu)):
            try:
                f.result()
            except Exception as e:
                bad.append((fu[f], type(e).__name__))
    print("done", len(S), "bad", bad[:20], len(bad))
