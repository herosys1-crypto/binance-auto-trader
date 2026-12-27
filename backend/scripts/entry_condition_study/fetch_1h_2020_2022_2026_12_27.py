"""1시간봉 2020-01~2022-12 전 종목(상폐 포함) 공개 자료 → cache_1h_2020_2022/<종목>.npy [시각ms,o,h,l,c,달러거래대금]. 주문·키 없음."""
import concurrent.futures as cf, io, os, re, urllib.parse, urllib.request, zipfile
import numpy as np
HERE = os.path.dirname(os.path.abspath(__file__)); OUT = os.path.join(HERE, "cache_1h_2020_2022"); os.makedirs(OUT, exist_ok=True)
S3 = "https://s3-ap-northeast-1.amazonaws.com/data.binance.vision?delimiter=/&prefix="


def get(u):
    for k in range(4):
        try:
            return urllib.request.urlopen(u, timeout=30).read()
        except Exception:
            if k == 3:
                raise


def one(s):
    p = os.path.join(OUT, s + ".npy")
    if os.path.exists(p):
        return
    pre = f"data/futures/um/monthly/klines/{urllib.parse.quote(s)}/1h/"
    keys = [k for k in re.findall(r"<Key>([^<]+\.zip)</Key>", get(S3 + pre).decode()) if re.search(r"-202[012]-\d\d\.zip$", k)]
    rows = {}
    for k in keys:
        z = zipfile.ZipFile(io.BytesIO(get("https://data.binance.vision/" + urllib.parse.quote(k))))
        for ln in z.read(z.namelist()[0]).decode().splitlines():
            a = ln.split(",")
            if a[0].isdigit():
                rows[int(a[0])] = [float(a[0]), *(float(x) for x in a[1:5]), float(a[7])]
    if rows:
        np.save(p, np.array([rows[k] for k in sorted(rows)]))


if __name__ == "__main__":
    S = []; mk = ""
    while True:
        x = get(S3 + "data/futures/um/monthly/klines/" + (f"&marker={mk}" if mk else "")).decode()
        S += re.findall(r"<Prefix>data/futures/um/monthly/klines/([^/<]+)/</Prefix>", x); m = re.search(r"<NextMarker>([^<]+)</NextMarker>", x)
        if not m:
            break
        mk = urllib.parse.quote(m.group(1))
    S = [s for s in S if s.endswith("USDT")]; bad = []
    with cf.ThreadPoolExecutor(32) as ex:
        fu = {ex.submit(one, s): s for s in S}
        for f in cf.as_completed(fu):
            if f.exception():
                bad.append((fu[f], repr(f.exception())[:60]))
    print("symbols", len(S), "saved", len(os.listdir(OUT)), "bad", len(bad), bad[:4])
