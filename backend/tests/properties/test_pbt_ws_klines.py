"""Fix 562 공용 봉 저장소 — 속성 시험(봉 병합·4시간봉 묶기 불변식, CLAUDE.md 규칙 6)."""
from __future__ import annotations

import random

from hypothesis import given, settings, strategies as st

from app.services import ws_klines as K

H1, H4 = K.H1, K.H4
T0 = 20800 * 86_400_000          # UTC 자정 (4시간 경계)


def _bar(t, o=1.0, up=0.1, dn=0.1, c=1.0, v=10.0):
    return {"t": t, "o": o, "h": max(o, c) * (1 + up), "l": min(o, c) * (1 - dn), "c": c, "v": v}


def _bars_for(step, max_k, max_size):
    return st.lists(st.builds(lambda k, o, c, up, dn, v: _bar(T0 + k * step, o, up, dn, c, v),
                              st.integers(0, max_k), st.floats(0.5, 2), st.floats(0.5, 2), st.floats(0, 0.2),
                              st.floats(0, 0.2), st.floats(0, 1e6)), max_size=max_size)


_b = st.builds(lambda k, o, c, up, dn, v: _bar(T0 + k * H1, o, up, dn, c, v),
               st.integers(0, 80), st.floats(0.5, 2), st.floats(0.5, 2), st.floats(0, 0.2), st.floats(0, 0.2), st.floats(0, 1e6))


@st.composite
def _merge_case(draw):
    """15분·1H·4H 모두 · 운영 한도(500·500·300)를 넘는 길이까지."""
    iv = draw(st.sampled_from(sorted(K.STEP)))
    step = K.STEP[iv]
    old = draw(_bars_for(step, 800, 700))
    new = draw(_bars_for(step, 800, 120))
    cap = draw(st.one_of(st.just(K.CAP[iv]), st.integers(1, 650)))
    now = T0 + draw(st.integers(0, 820)) * step + draw(st.integers(0, step - 1))
    return step, old, new, cap, now


@settings(max_examples=300, deadline=None)
@given(_merge_case())
def test_merge_props(case):
    """① t 오름차순·중복 없음 ② 마감 봉만 ③ 길이 ≤ cap ④ 같은 t 는 new 의 마지막 값 ⑤ 결과 = 마감 봉 중 뒤쪽 cap 개."""
    step, old, new, cap, now = case
    m = K.merge(old, new, step, now, cap)
    ts = [b["t"] for b in m]
    assert ts == sorted(set(ts)) and len(m) <= cap
    assert all(t + step <= now and t % step == 0 for t in ts)
    last = {}
    for b in old + new:
        last[b["t"]] = b
    want = [K.norm(last[t]) for t in sorted(last) if t + step <= now][-cap:]
    assert m == want


@settings(max_examples=100, deadline=None)
@given(st.integers(0, 1), st.integers(0, 3))
def test_merge_never_mixes_steps(_a, off):
    """4H 저장소에 4H 경계가 아닌 시각(1시간봉 시각)이 오면 버린다."""
    t = T0 + off * H1 + (H1 if off == 0 else 0)
    assert K.merge([], [_bar(t)], H4, T0 + 100 * H4, 300) == []


@st.composite
def _order_case(draw):
    iv = draw(st.sampled_from(sorted(K.STEP)))
    return K.STEP[iv], K.CAP[iv], draw(_bars_for(K.STEP[iv], 700, 600))


@settings(max_examples=300, deadline=None)
@given(_order_case(), st.randoms())
def test_merge_order_free(case, rnd):
    """t 가 모두 다르면 넣는 순서·나눠 넣기와 상관없이 같은 결과(15분·1H·4H · 운영 한도)."""
    step, cap, bars = case
    uniq = list({b["t"]: b for b in bars}.values())
    now = T0 + 800 * step
    a = K.merge([], uniq, step, now, cap)
    sh = uniq[:]
    rnd.shuffle(sh)
    cut = rnd.randint(0, len(sh))
    b = K.merge(K.merge([], sh[:cut], step, now, cap), sh[cut:], step, now, cap)
    assert a == b


@settings(max_examples=300, deadline=None)
@given(st.lists(_b, max_size=80), st.integers(0, 90))
def test_four_hour_props(h1, now_k):
    """4시간봉: 시작이 4H 경계 · 4개 연속이 다 있을 때만 · o=첫 시가 c=마지막 종가 h=최고 l=최저 v=합 · 마감된 것만."""
    now = T0 + now_k * H1
    by = {b["t"]: b for b in h1}
    out = K.four_hour(list(by.values()), now)
    for x in out:
        g = [by[x["t"] + k * H1] for k in range(4)]
        assert x["t"] % H4 == 0 and x["t"] + H4 <= now
        assert x["o"] == g[0]["o"] and x["c"] == g[3]["c"]
        assert x["h"] == max(y["h"] for y in g) and x["l"] == min(y["l"] for y in g)
        assert abs(x["v"] - sum(y["v"] for y in g)) <= 1e-9 * max(1.0, x["v"])
    full = {t0 for t0 in {t - t % H4 for t in by} if all(t0 + k * H1 in by for k in range(4)) and t0 + H4 <= now}
    assert {x["t"] for x in out} == full


@settings(max_examples=200, deadline=None)
@given(st.lists(_b, max_size=60))
def test_pack_roundtrip(bars):
    m = K.merge([], bars, H1, T0 + 200 * H1, 500)
    assert K.unpack(K.pack(m)) == m


@settings(max_examples=200, deadline=None)
@given(st.lists(st.text(alphabet="ABCDEFGHXYZ", min_size=1, max_size=6), max_size=900), st.integers(1, 450))
def test_shard_covers_once(syms, per):
    """모든 종목이 정확히 한 연결에 · 연결당 ≤ per."""
    s = K.shard([x + "USDT" for x in syms], per)
    flat = [x for g in s for x in g]
    assert len(flat) == len(set(flat)) == len({x + "USDT" for x in syms})
    assert all(0 < len(g) <= per for g in s)


def test_missing_from_and_holes():
    now = T0 + 10 * H1 + 5
    assert K.missing_from([], H1, now) == -1
    bars = K.merge([], [_bar(T0 + k * H1) for k in range(10)], H1, now, 500)
    assert K.missing_from(bars, H1, now) is None
    assert K.missing_from(bars[:7], H1, now) == T0 + 7 * H1
    assert K.holes(bars[:3] + bars[5:], H1) == 2
    random.seed(0)
