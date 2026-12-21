"""Fix 587 4시간봉 약세 다이버전스 가상 2단계 SHORT — 워커(bdiv_short_shadow) · API · 설정. 주문 없음."""
import json

import pytest

from app.services import bdiv as D
from app.services import bdiv_short as S
from app.workers import bdiv_short_shadow as SH
from app.workers import pump_flip_worker as W

M15, H4 = S.M15, D.H4
SIG_T = 1_000 * H4                       # 신호 4시간봉 시작
T0 = SIG_T + H4                          # 신호 봉 마감 = 진입 판정 시작


class FakeRedis:
    def __init__(self): self.d, self.ttl, self.l = {}, {}, {}
    def setex(self, k, s, v): self.d[k], self.ttl[k] = v, s
    def set(self, k, v, nx=False, ex=None):
        if nx and k in self.d:
            return None
        self.d[k] = v
        self.ttl.pop(k, None) if ex is None else self.ttl.__setitem__(k, ex)
        return True
    def hincrby(self, k, f, n): h = self.d.setdefault(k, {}); h[f] = str(int(h.get(f, 0)) + n)
    def hincrbyfloat(self, k, f, n): h = self.d.setdefault(k, {}); h[f] = str(float(h.get(f, 0)) + n)
    def hgetall(self, k): return dict(self.d.get(k) or {})
    def eval(self, script, n, key, token):
        if self.d.get(key) == token:
            self.d.pop(key, None)
            return 1
        return 0
    def get(self, k): return self.d.get(k)
    def exists(self, k): return int(k in self.d)
    def delete(self, k): self.d.pop(k, None)
    def lpush(self, k, v): self.l.setdefault(k, []).insert(0, v)
    def ltrim(self, k, a, b): self.l[k] = self.l.get(k, [])[a:b + 1]
    def lrange(self, k, a, b): return self.l.get(k, [])[a:b + 1]
    def scan_iter(self, pat):
        p = pat.rstrip("*")
        return [k for k in list(self.d) if k.startswith(p)]
    def pipeline(self): return Pipe(self)


class Pipe:
    def __init__(self, r): self.r, self.ops = r, []
    def __getattr__(self, name): return lambda *a: self.ops.append((name, a))
    def execute(self):
        for name, a in self.ops:
            getattr(self.r, name)(*a)


def flat(n, px=1.0, t=None):
    """봉 n개 — 가격 px 근처 작은 출렁임(볼린저 폭이 0 이 되지 않게)."""
    t = T0 - D.BB_N * M15 if t is None else t
    out = []
    for k in range(n):
        c = px * (1 + (0.002 if k % 2 else -0.002))
        out.append({"t": t + k * M15, "o": px, "h": max(px, c) * 1.001, "l": min(px, c) * 0.999, "c": c, "v": 1.0})
    return out


def bar(t, o, h, l, c):
    return {"t": t, "o": o, "h": h, "l": l, "c": c, "v": 1.0}


class World:
    def __init__(self, bars, now):
        self.bars, self.now, self.calls, self.raise_ = bars, now, [], None

    def fetch(self, sym, iv, limit, start):
        assert iv == "15m"
        self.calls.append((sym, limit, start))
        if self.raise_:
            raise self.raise_
        rows = [b for b in self.bars if start is None or b["t"] >= start][:limit]
        return [[b["t"], b["o"], b["h"], b["l"], b["c"], b["v"], 0, 0] for b in rows]

    def clock(self):
        return self.now


@pytest.fixture(autouse=True)
def no_sleep(monkeypatch):
    monkeypatch.setattr(SH.time, "sleep", lambda s: None)


def put_sig(r, sym="AAAUSDT", sig_t=SIG_T, valid_h=24):
    r.setex(SH.SIG_KEY + sym, 1, json.dumps({"sig_t": sig_t, "until": sig_t + H4 + valid_h * 3_600_000}))


def go(r, w, sp=S.SP()):
    stat = {}
    SH.run(r, w.fetch, D.Params(), sp, stat, w.clock)
    return stat


def closed(r):
    return [json.loads(x) for x in r.lrange(SH.CLOSED_KEY, 0, 999)]


def test_entry_then_tp_in_same_round_and_idempotent():
    """닿은 봉에서 가상 진입 → 같은 회차에 이미 마감된 뒤 봉으로 익절까지(다음 회차로 밀리지 않음). 다시 돌려도 한 건."""
    base = flat(D.BB_N + 2)
    trig = D.trigger15(base[:D.BB_N], D.Params())["trigger"]
    j = D.BB_N + 2
    bars = base + [bar(T0 + 2 * M15, 1.0, trig * 1.01, 0.99, trig), bar(T0 + 3 * M15, trig, trig, trig * 0.70, trig * 0.72)]
    # 앞 두 봉(T0, T0+15분)은 닿지 않음 → 진입은 T0+30분 봉
    w = World(bars, T0 + 4 * M15 + 60_000)
    r = FakeRedis(); put_sig(r)
    st = go(r, w)
    assert st["sh_new"] == 1 and st["sh_closed"] == 1 and st["sh_open"] == 0
    c = closed(r)
    assert len(c) == 1 and c[0]["why"] == "익절" and c[0]["t"] == T0 + 2 * M15 and c[0]["pnl"] > 0
    assert c[0]["e"] == pytest.approx(max(D.trigger15(bars[j - D.BB_N:j], D.Params())["trigger"], 1.0))
    assert r.get(SH.POS_KEY + "AAAUSDT") is None and r.exists(f"{SH.DONE_KEY}AAAUSDT:{SIG_T}")
    go(r, w)
    assert len(closed(r)) == 1                                          # 같은 신호로 두 번 들어가지 않는다


def test_one_entry_per_signal_even_after_quick_exit():
    """익절로 빨리 닫힌 뒤 같은 신호 유효 시간 안에 다시 닿아도 두 번째 가상 진입은 없다(한 신호 한 번)."""
    base = flat(D.BB_N)
    trig = D.trigger15(base, D.Params())["trigger"]
    bars = base + [bar(T0, 1.0, trig * 1.001, 0.99, trig), bar(T0 + M15, trig, trig, trig * 0.70, trig * 0.72)]
    w = World(bars, T0 + 2 * M15 + 1)
    r = FakeRedis(); put_sig(r)
    go(r, w)
    assert len(closed(r)) == 1
    w.bars = bars + flat(D.BB_N, px=trig * 0.72, t=T0 + 2 * M15)
    t_last = T0 + (2 + D.BB_N) * M15
    tr2 = D.trigger15(w.bars[-D.BB_N:], D.Params())["trigger"]
    w.bars.append(bar(t_last, trig * 0.72, tr2 * 1.5, trig * 0.70, trig * 0.72))
    w.now = t_last + M15 + 1
    go(r, w)
    assert len(closed(r)) == 1 and not r.scan_iter(SH.POS_KEY)


def test_entry_bar_low_is_not_take_profit():
    """진입 봉의 저가가 평단 −25% 아래여도(진입 전 저가일 수 있음) 그 봉에서 익절하지 않는다."""
    p0 = S.open_pos("X", 0, bar(10 * M15, 1, 1, 1, 1), 1.0, S.SP())
    pos, c = S.advance(p0, [bar(10 * M15, 0.6, 1.01, 0.5, 0.9)], S.SP())
    assert c is None and pos["last_t"] == 10 * M15
    pos, c = S.advance(pos, [bar(11 * M15, 0.9, 0.9, 0.7, 0.72)], S.SP())
    assert c["why"] == "익절" and c["bars"] == 1


def test_open_then_stage2_then_stop_across_rounds():
    base = flat(D.BB_N)
    trig = D.trigger15(base, D.Params())["trigger"]
    e = trig
    bars = base + [bar(T0, 1.0, trig * 1.001, 0.99, trig)]
    w = World(bars, T0 + M15 + 1)
    r = FakeRedis(); put_sig(r)
    assert go(r, w)["sh_open"] == 1
    pos = json.loads(r.get(SH.POS_KEY + "AAAUSDT"))
    assert pos["e"] == pytest.approx(e) and len(pos["legs"]) == 1 and pos["legs"][0][0] == 2000
    # 다음 회차: +31% (2단계 증거금 2000 = 포지션 4000) → 그다음 +46% 손절
    w.bars += [bar(T0 + M15, e, e * 1.31, e, e * 1.30), bar(T0 + 2 * M15, e * 1.30, e * 1.46, e * 1.29, e * 1.40)]
    w.now = T0 + 2 * M15 + 1
    go(r, w)
    pos = json.loads(r.get(SH.POS_KEY + "AAAUSDT"))
    assert len(pos["legs"]) == 2 and pos["legs"][1] == [4000, pytest.approx(e * 1.30)] and pos["last_t"] == T0 + M15
    w.now = T0 + 3 * M15 + 1
    go(r, w)
    c = closed(r)
    assert len(c) == 1 and c[0]["why"] == "손절" and c[0]["stage2"] and c[0]["margin"] == 3000
    exp = 2000 * (e - e * 1.45) / e + 4000 * (e * 1.30 - e * 1.45) / (e * 1.30) - 6000 * S.SP().cost
    assert c[0]["pnl"] == pytest.approx(round(exp, 2))
    assert r.get(SH.POS_KEY + "AAAUSDT") is None and int(r.get(SH.EXIT_KEY + "AAAUSDT")) == T0 + 2 * M15


def test_no_touch_no_entry_and_window_end():
    """유효 시간 안에 닿지 않으면 진입 없음 · 유효 시간이 지난 뒤 봉은 닿아도 진입하지 않음."""
    base = flat(D.BB_N + 4)                                            # T0 … T0+45분 닿지 않음
    big = bar(T0 + 4 * M15, 1.0, 9.0, 0.99, 1.0)                       # 유효 시간(1시간) 끝난 첫 봉
    w = World(base + [big], T0 + 5 * M15 + 1)
    r = FakeRedis(); put_sig(r, valid_h=1)
    st = go(r, w)
    assert st["sh_new"] == 0 and not closed(r) and not r.scan_iter(SH.POS_KEY)


def test_before_signal_close_bar_is_not_used():
    """신호 봉 마감 전 15분봉이 닿았어도 진입하지 않는다(미래 참조 방지)."""
    base = flat(D.BB_N)
    trig = D.trigger15(base[:D.BB_N], D.Params())["trigger"]
    early = bar(T0 - M15, 1.0, trig * 2, 0.99, 1.0)                    # 신호 봉 마지막 15분 — 판정 시작 전
    bars = base[:-1] + [early]
    w = World(bars, T0 + M15 + 1)
    r = FakeRedis(); put_sig(r)
    assert go(r, w)["sh_new"] == 0


def test_skip_while_position_open_and_no_overlap_after_exit():
    r = FakeRedis()
    r.setex(SH.POS_KEY + "AAAUSDT", 1, json.dumps(S.open_pos("AAAUSDT", SIG_T - H4, flat(1, t=T0 - M15)[0], 1.0, S.SP())))
    put_sig(r)
    w = World(flat(D.BB_N), T0 + 1)                                    # 아직 마감 15분봉 없음 → 열린 포지션 진행만
    st = go(r, w)
    assert st["sh_new"] == 0 and st["sh_open"] == 1
    # 마감 뒤엔 그 봉 뒤부터만 진입을 찾는다
    r2 = FakeRedis(); put_sig(r2)
    r2.setex(SH.EXIT_KEY + "AAAUSDT", 1, str(T0 + 5 * M15))
    base = flat(D.BB_N + 8)
    trig = D.trigger15(base[:D.BB_N], D.Params())["trigger"]
    base[D.BB_N + 2] = bar(T0 + 2 * M15, 1.0, trig * 3, 0.99, 1.0)   # 마감 전 봉 — 쓰지 않음
    w2 = World(base, T0 + 8 * M15 + 1)
    assert go(r2, w2)["sh_new"] == 0


def test_banned_propagates_other_errors_counted():
    r = FakeRedis(); put_sig(r)
    w = World(flat(D.BB_N + 2), T0 + 3 * M15)
    w.raise_ = W.Banned("x")
    with pytest.raises(W.Banned):
        go(r, w)
    w.raise_ = RuntimeError("boom")
    assert go(r, w)["sh_failed"] == 1


def test_gap_in_bars_halts_progress():
    p0 = S.open_pos("X", 0, bar(10 * M15, 1, 1, 1, 1), 1.0, S.SP())
    pos, c = S.advance(p0, [bar(12 * M15, 1, 1.0, 0.1, 0.2)], S.SP())      # 11번째 봉이 빠짐 → 진행하지 않음
    assert c is None and pos["last_t"] == p0["last_t"]


def test_settings_defaults_and_bounds(monkeypatch):
    vals = {}
    monkeypatch.setattr(SH.W, "_setting", lambda db, k, d: vals.get(k, d))
    mode, sp = SH.settings(None)
    assert mode == "shadow" and (sp.m1, sp.m2, sp.lev, sp.add_pct, sp.tp_pct, sp.sl_pct, sp.hold_bars) == (1000, 2000, 2, 30, 25, 45, 672)
    vals.update(bdiv_short_mode="on", bdiv_short_lev="50", bdiv_short_tp_pct="x")
    mode, sp = SH.settings(None)
    assert mode == "shadow" and sp.lev == 2 and sp.tp_pct == 25          # 실주문 모드 없음 · 범위 밖·깨진 값은 기본값
    vals.update(bdiv_short_lev="1.9", bdiv_short_sl_pct="0", bdiv_short_m2="0")
    sp = SH.settings(None)[1]
    assert sp.lev == 2 and sp.sl_pct == 45 and sp.m2 == 2000              # 소수 레버·손절 0·2단계 0 = 기본값
    vals.update(bdiv_short_sl_pct="20", bdiv_short_add_pct="30")
    sp = SH.settings(None)[1]
    assert (sp.add_pct, sp.sl_pct) == (30, 45)                          # 손절 ≤ 2단계 자리 = 모순 → 둘 다 기본값
    vals.update(bdiv_short_sl_pct="40", bdiv_short_add_pct="25", bdiv_short_lev="3")
    sp = SH.settings(None)[1]
    assert (sp.add_pct, sp.sl_pct, sp.lev) == (25, 40, 3)
    for bad in ("nan", "inf", "-inf", "1e400"):
        vals.update(bdiv_short_lev=bad, bdiv_short_hold_days=bad, bdiv_short_tp_pct=bad)
        sp = SH.settings(None)[1]
        assert sp.lev == 2 and sp.hold_bars == 672 and sp.tp_pct == 25    # 깨진 숫자 = 기본값(회차가 멈추지 않음)
    vals.update(bdiv_short_lev="5", bdiv_short_add_pct="30", bdiv_short_sl_pct="45")
    sp = SH.settings(None)[1]
    assert (sp.lev, sp.add_pct, sp.sl_pct) == (2, 30, 45) and S.valid(sp)   # 레버 5 = 2단계 전에 청산 → 기본값
    vals["bdiv_short_mode"] = None
    assert SH.settings(None)[0] == "shadow"
    vals["bdiv_short_mode"] = "off"
    assert SH.settings(None)[0] == "off"


def test_api_shadow_section(monkeypatch):
    from app.api.v1 import bdiv as A
    r = FakeRedis()
    pos = S.open_pos("AAAUSDT", SIG_T, bar(T0, 1, 1, 1, 1), 1.0, S.SP(lev=3))
    pos["mark"] = 0.9
    r.set(SH.POS_KEY + "AAAUSDT", json.dumps(pos))
    r.set(SH.POS_KEY + "ZZZUSDT", "{broken")
    pipe = r.pipeline()
    SH._push_closed(pipe, "BBBUSDT", {"symbol": "BBBUSDT", "pnl": 120.5, "why": "익절", "exit_t": 1})
    SH._push_closed(pipe, "CCCUSDT", {"symbol": "CCCUSDT", "pnl": -40.0, "why": "손절", "exit_t": 2})
    pipe.execute()
    r.lpush(SH.CLOSED_KEY, "{broken")
    monkeypatch.setattr("app.core.redis_client.get_redis_client", lambda: r)
    sh = A._shadow()
    o = sh["open"]
    assert [x["symbol"] for x in o] == ["AAAUSDT"] and o[0]["margin"] == 1000 and not o[0]["stage2"]   # 증거금 = 진입 당시 레버 3
    assert o[0]["upnl"] == pytest.approx(round(3000 * 0.1 - 3000 * S.SP().cost, 2))
    assert sh["sum"] == {"n": 2, "win": 1, "pnl": 80.5} and [c["symbol"] for c in sh["closed"]] == ["CCCUSDT", "BBBUSDT"]


def test_open_position_keeps_entry_settings():
    """보유 중 설정을 바꿔도(레버 2 → 5) 열린 포지션은 진입 당시 규칙으로 판정."""
    p0 = S.open_pos("X", 0, bar(10 * M15, 1, 1, 1, 1), 1.0, S.SP())
    b = bar(10 * M15, 1.0, 1.25, 0.99, 1.2)                             # 레버 5 면 청산가 ≈ 평단 × 1.194 → 청산 / 레버 2 면 그대로
    pos, c = S.advance(p0, [b], S.SP(lev=5))
    assert c is None and pos["last_t"] == 10 * M15


def test_stale_position_closed_after_hold_plus_a_day():
    r = FakeRedis()
    sp = S.SP(hold_bars=4)
    p0 = S.open_pos("AAAUSDT", SIG_T, bar(T0, 1, 1, 1, 1), 1.0, sp)
    r.set(SH.POS_KEY + "AAAUSDT", json.dumps(p0))
    w = World([], T0 + 10 * M15)                                       # 15분봉이 계속 없음
    go(r, w, sp)
    assert r.get(SH.POS_KEY + "AAAUSDT") is not None                   # 아직 기한 + 하루 전
    w.now = T0 + (4 + SH.STALE_BARS + 2) * M15
    go(r, w, sp)
    c = closed(r)
    assert len(c) == 1 and c[0]["why"] == "자료 결손" and c[0]["pnl"] == pytest.approx(round(-2000 * sp.cost, 2))


def test_lock_skips_overlapping_round():
    r = FakeRedis(); put_sig(r)
    r.set(SH.LOCK_KEY, "other", nx=True, ex=600)
    w = World(flat(D.BB_N + 2), T0 + 3 * M15)
    st = go(r, w)
    assert st.get("sh_skipped") == "lock" and not w.calls
    r.delete(SH.LOCK_KEY)
    go(r, w)
    assert r.get(SH.LOCK_KEY) is None                                   # 끝나면 제 잠금을 푼다


def test_broken_or_gapped_bar_stops_entry_search():
    base = flat(D.BB_N + 3)
    trig = D.trigger15(base[:D.BB_N], D.Params())["trigger"]
    base[D.BB_N] = {**base[D.BB_N], "h": base[D.BB_N]["o"] * 0.5}     # 고가 < 시가 = 깨진 봉
    base[D.BB_N + 1] = bar(T0 + M15, 1.0, trig * 2, 0.99, 1.0)         # 그 뒤 봉이 닿아도 늦게 진입하지 않음
    assert S.find_entry(base, T0, T0 + 10 * H4, D.Params()) is None


def test_progress_beyond_fetch_cap_is_not_stale():
    """한 번에 1,000봉까지만 받아도 진행했으면 「자료 결손」으로 닫지 않는다."""
    r = FakeRedis()
    sp = S.SP(hold_bars=4)
    p0 = S.open_pos("AAAUSDT", SIG_T, bar(T0, 1, 1, 1, 1), 1.0, sp)
    r.set(SH.POS_KEY + "AAAUSDT", json.dumps(p0))
    w = World([bar(T0 + k * M15, 1.0, 1.001, 0.999, 1.0) for k in range(3)], T0 + (4 + SH.STALE_BARS + 5) * M15)
    go(r, w, sp)
    assert r.get(SH.POS_KEY + "AAAUSDT") is not None and not closed(r)


def test_broken_timestamps_and_saved_settings_are_safe():
    p0 = S.open_pos("X", 0, bar(10 * M15, 1, 1, 1, 1), 1.0, S.SP())
    for b in ({"t": "bad", "o": 1, "h": 1, "l": 1, "c": 1}, {"t": None, "o": 1, "h": 1, "l": 1, "c": 1}, {"t": True, "o": 1, "h": 2, "l": 0.5, "c": 1.5}):
        assert S.advance(p0, [b]) == (p0, None) or S.advance(p0, [b])[1] is None
        assert S.find_entry(flat(D.BB_N) + [b], 0, 10**15, D.Params()) is None
    assert not S._bar_ok({"t": True, "o": 1.0, "h": 2.0, "l": 0.5, "c": 1.5})
    from dataclasses import asdict
    for bad in ({"sl_pct": 0}, {"m1": -100}, {"lev": 2.9}, {"lev": 5}, {"add_pct": float("nan")}, {"lev": True}):
        assert S.sp_of({"sp": {**asdict(S.SP()), **bad}}, S.SP(lev=3)) == S.SP()   # 깨진·모순 저장값 = 기본값


def test_permanently_broken_bar_still_closes_as_stale():
    r = FakeRedis()
    sp = S.SP(hold_bars=4)
    p0 = S.open_pos("AAAUSDT", SIG_T, bar(T0, 1, 1, 1, 1), 1.0, sp)
    p0["last_t"] = T0
    r.set(SH.POS_KEY + "AAAUSDT", json.dumps(p0))
    w = World([{"t": T0 + M15, "o": 1.0, "h": 0.5, "l": 1.2, "c": 1.0, "v": 1.0}], T0 + (4 + SH.STALE_BARS + 10) * M15)
    go(r, w, sp)
    assert [c["why"] for c in closed(r)] == ["자료 결손"] and r.get(SH.POS_KEY + "AAAUSDT") is None


def test_save_failure_releases_claim(monkeypatch):
    """선점 뒤 저장이 실패하면 선점을 풀어 다음 회차에 다시 진입한다(신호를 잃지 않음)."""
    base = flat(D.BB_N)
    trig = D.trigger15(base, D.Params())["trigger"]
    w = World(base + [bar(T0, 1.0, trig * 1.001, 0.99, trig)], T0 + M15 + 1)
    r = FakeRedis(); put_sig(r)
    real = Pipe.execute
    monkeypatch.setattr(Pipe, "execute", lambda self: (_ for _ in ()).throw(TimeoutError()))
    assert go(r, w)["sh_failed"] == 1 and not r.exists(f"{SH.DONE_KEY}AAAUSDT:{SIG_T}")
    monkeypatch.setattr(Pipe, "execute", real)
    assert go(r, w)["sh_new"] == 1 and r.get(SH.POS_KEY + "AAAUSDT")


def test_valid_rejects_stop_loss_beyond_margin():
    """손절 때 손실(비용 포함)이 총 증거금보다 크면 쓸 수 없는 설정."""
    assert S.valid(S.SP()) and S.valid(S.SP(lev=3, add_pct=25, sl_pct=48, cost=0.045))
    assert not S.valid(S.SP(lev=3, add_pct=25, sl_pct=52, cost=0.045))
    assert not S.valid(S.SP(lev=4)) and not S.valid(S.SP(tp_pct=0.1)) and not S.valid(S.SP(m1=1e308))

    assert not S.valid(S.SP(lev=5, add_pct=19, sl_pct=20, cost=0.045, hold_bars=1))   # 1단계만일 때 기한 손실 > 1단계 증거금


def test_api_broken_sum_keeps_lists(monkeypatch):
    from app.api.v1 import bdiv as A
    r = FakeRedis()
    r.lpush(SH.CLOSED_KEY, json.dumps({"symbol": "BBBUSDT", "pnl": 1.0}))
    r.d[SH.SUM_KEY] = {"n": "bad", "pnl": "NaN"}
    monkeypatch.setattr("app.core.redis_client.get_redis_client", lambda: r)
    sh = A._shadow()
    assert sh["sum"] is None and [c["symbol"] for c in sh["closed"]] == ["BBBUSDT"]
