"""1번 실주문 방식 재현(12/23)에 실제 펀딩비를 더한다. 분할 익절로 줄어든 수량은 몰라 「끝까지 전량」으로 셈 → 펀딩을 실제보다 크게 잡는 쪽. 주문 없음."""
import contextlib, io, json, os, sys
D = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, D); g = {"__file__": os.path.join(D, "pump1_live_exact_2026_12_23.py"), "__name__": "x"}
with contextlib.redirect_stdout(io.StringIO()):
    exec(compile(open(g["__file__"], encoding="utf-8").read(), "p1", "exec"), g)
c, miss = {}, set()


def fund(s, a, b):
    if s not in c:
        s0 = s.split("@")[0]; p = os.path.join(D, "cache_funding_full", s0 + ".json"); c[s] = json.load(open(p)) if os.path.exists(p) else []
    x = [r for t, r in c[s] if a < t <= b]
    if not x and b - a > 9 * 3600e3:
        miss.add(s)
    return sum(x)


for nm in ("L0 지금 실주문(+7%·손절25)", "K2 손절 30+확장 500", "K4 바로 1000(TP35·15)"):
    v = [dict(r[nm]) for _, _, r in g["sigs"] if nm in r]
    for x in v:
        x["f"] = 2 * g["M0"] * fund(x["sym"], x["T"], x["out"]); x["p0"] = x["p"]; x["p"] += x["f"]
    o, st = g["live_cap"](v); k = pk = dd = 0
    for x in sorted(o, key=lambda y: y["out"]):
        k += x["p"]; pk = max(pk, k); dd = min(dd, k - pk)
    f = sorted(x["f"] for x in o); print(sys.argv[1], nm, len(o), "건 | 펀딩 전", round(sum(x["p0"] for x in o)), "펀딩", round(sum(f)), "펀딩 뒤", round(sum(x["p"] for x in o)), "낙폭", round(dd), "승", round(sum(x["p"] > 0 for x in o) / len(o), 2), "| 최악 펀딩", [round(y) for y in f[:3]], "최고", round(f[-1]), "보유일", round(sum(x["out"] - x["T"] for x in o) / len(o) / 864e5, 1), "자료없음", sorted(miss)[:5])
