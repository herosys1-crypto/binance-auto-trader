"""Fix 524 추세 반영 30일 확률 — 표·조회·API 연결 (사장님 「여기도 추세를 반영한것도 같이 넣어줘」). 표시 전용."""
from app.services import trend_odds as T
from app.api.v1 import strategy_activity as SA


def test_table_loads_and_shape():
    t = T.load_table()
    assert t is not None and t["horizon_days"] == 30
    for side in ("LONG", "SHORT"):
        assert len(t[side]) == 32                                  # 5칸 모든 조합
        g = next(iter(t[side].values()))
        assert len(g) == len(T.FAV_GRID) and len(g[0]) == len(T.ADV_GRID) and len(g[0][0]) == 3


def test_odds_sum_and_monotone():
    st = (1, 0, 0, 0, 0)
    o = T.odds("LONG", st, 21.2, 50.4)
    assert o and abs(o["fav"] + o["adv"] + o["und"] - 100) < 0.5 and o["level"] == "같은 추세"
    # 목표가 멀수록 30일 안 도달은 줄고, 청산선이 멀수록 청산은 준다
    assert T.odds("LONG", st, 10, 50)["fav"] > T.odds("LONG", st, 50, 50)["fav"] > T.odds("LONG", st, 150, 50)["fav"]
    assert T.odds("LONG", st, 20, 20)["adv"] > T.odds("LONG", st, 20, 60)["adv"]


def test_odds_guards_and_clamp():
    assert T.odds("LONG", None, 10, 10) is None
    assert T.odds("BOTH", (1,) * 5, 10, 10) is None
    assert T.odds("LONG", (1,) * 5, 0, 10) is None
    assert T.odds("LONG", (1,) * 5, float("nan"), 10) is None
    assert T.odds("LONG", (1,) * 5, 500, 10)["clamped"] is True


def test_state_bits_direction():
    c4 = [1.0] * 60
    cd = [1.0] * 60
    assert T.state_bits(2.0, c4, cd, 1.0, "LONG") == (1, 1, 1, 1, 1)
    assert T.state_bits(2.0, c4, cd, 1.0, "SHORT") == (0, 0, 0, 0, 0)
    assert T.state_bits(2.0, c4[:10], cd, 1.0, "LONG") is None     # 4H 봉 모자람


def test_trend_view_glue():
    v = {"risk": {"fav": {"name": "TP1", "dist": 108.0}, "adv": {"name": "강제청산", "dist": -51.0}},
         "scen": [{"be_pct": 77.9, "liq_pct": -51.0}, {"be_pct": -3.0, "liq_pct": -50.0}]}
    out = SA.trend_view("LONG", {"trend": [1, 0, 0, 0, 0]}, v)
    assert out["bar"]["fav"] > 0 and out["state"][0] == ["4H EMA20 위", True]
    assert v["scen"][0]["t30"]["fav"] > 0 and v["scen"][1]["t30"] is None   # 이미 본전 위 줄은 없음
    assert SA.trend_view("LONG", {"trend": None}, v) is None
    # SHORT 는 칸을 뒤집는다: LONG 기준 [0,0,0,0,0] = SHORT 유리 5칸
    s = SA.trend_view("SHORT", {"trend": [0, 0, 0, 0, 0]}, {"risk": None, "scen": []})
    assert all(x[1] for x in s["state"])
