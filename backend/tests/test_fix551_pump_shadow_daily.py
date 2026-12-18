"""Fix 551 급등 정점 1번·3번 그림자 하루 보고 — 순수 함수 + 워커(읽기·알림만)."""
from __future__ import annotations

from contextlib import contextmanager
from types import SimpleNamespace

from hypothesis import given, settings, strategies as st

from app.services import pump_flip_daily_report as R

NOW = 1_797_300_000_000
D = R.DAY_MS


def row(mode="cfm4hg2", sym="AAAUSDT", status="CLOSED", entry=NOW - 2 * D, closed=NOW - 3_600_000, roi=25.0, why="추적", px=1.0):
    return {"mode": mode, "symbol": sym, "side": "SHORT", "entry_ts": entry, "entry_price": px, "status": status,
            "exit_reason": why if status == "CLOSED" else None, "roi_pct": roi if status == "CLOSED" else None,
            "closed_at": closed if status == "CLOSED" else None}


def test_empty():
    t = R.build_report([], NOW, NOW - 10 * D)
    assert "■ 1번" in t and "■ 3번" in t and t.count("어제 변화 없음") == 14 and "닫힌 거래 0건" in t and R.FOOT in t and t.endswith(R.FOOT_T) and "── 극단적 이탈 SHORT" in t and "── 거래량 폭발 윗꼬리 SHORT" in t and "── 1시간봉 거래량 ×30" in t and "오늘 비트코인" not in t


def test_other_modes_ignored():
    t = R.build_report([row(mode="cfm4hg1", sym="ZZZUSDT"), row(mode="shadow", sym="ZZZUSDT")], NOW, NOW - 10 * D)
    assert "ZZZUSDT" not in t


def test_window_edges():
    inside = row(sym="INUSDT", closed=NOW - D)                  # 경계 포함
    outside = row(sym="OUTUSDT", closed=NOW - D - 1)
    at_now = row(sym="NOWUSDT", closed=NOW)                      # 끝은 제외
    t = R.build_report([inside, outside, at_now], NOW, NOW - 10 * D)
    assert "닫힘 INUSDT" in t and "닫힘 OUTUSDT" not in t and "닫힘 NOWUSDT" not in t


def test_new_and_open():
    t = R.build_report([row(sym="NEWUSDT", status="OPEN", entry=NOW - 5 * 3_600_000, px=0.0123)], NOW, NOW - 10 * D)
    assert "진입 NEWUSDT · 0.0123" in t and "보유 중 1건: NEWUSDT 5시간" in t


def test_cumulative_and_breakeven():
    rs = [row(sym=f"W{i}USDT", roi=25.0) for i in range(3)] + [row(sym="LUSDT", roi=-90.7)]
    s = R.stats(rs, NOW - 10 * D)
    assert s["n"] == 4 and s["win"] == 3 and abs(s["rate"] - 75.0) < 1e-9 and s["sum"] == 3 * 250 - 907 and s["worst"] == -907
    assert abs(s["be"] - 100 * 907 / (907 + 250)) < 1e-9
    t = R.build_report(rs, NOW, NOW - 10 * D)
    assert "성공률 75.0%" in t and "합 -157 USDT" in t and "본전 성공률 78.4%" in t


def test_before_since_not_counted_and_missing_roi():
    rs = [row(sym="OLDUSDT", entry=NOW - 20 * D, roi=25.0), row(sym="NOROI", roi=None)]
    rs[1]["roi_pct"] = None
    s = R.stats(rs, NOW - 10 * D)
    assert s["n"] == 0 and s["missing"] == 1
    t = R.build_report(rs, NOW, NOW - 10 * D)
    assert "손익 미기록 1건" in t and "닫힘 NOROI · 추적 · 손익 미기록" in t


def test_tiny_win_and_zero():
    s = R.stats([row(roi=0.04), row(sym="Z", roi=0.0), row(sym="Y", roi=0.0)], NOW - 10 * D)
    assert s["win"] == 1 and s["n"] == 3 and s["be"] is None          # 0.04% 도 성공 · 본전 거래만으로는 손실 없음


def test_only_wins_breakeven_dash():
    assert R.stats([row(roi=25.0)], NOW - 10 * D)["be"] is None
    assert "본전 성공률 -" in R.build_report([row(roi=25.0)], NOW, NOW - 10 * D)


def test_truncate():
    rs = [row(sym=f"S{i:04d}USDT", status="OPEN", entry=NOW - 3_600_000) for i in range(800)] + \
         [row(sym=f"C{i:04d}USDT", closed=NOW - 60_000) for i in range(800)]
    t = R.build_report(rs, NOW, NOW - 10 * D)
    assert len(t) <= R.MAX_LEN and "… 외" in t and t.endswith(R.FOOT + "\n" + R.FOOT_B + "\n" + R.FOOT_X + "\n" + R.FOOT_V + "\n" + R.FOOT_H + "\n" + R.FOOT_T)


_r = st.builds(row, mode=st.sampled_from(["cfm4hg2", "cfm4hh2", "bwk1", "bwk0", "xdsA", "xdsC", "xdsA0", "xdsB", "vsw", "vswc", "vsh", "vsh15", "x"]), sym=st.text("ABCXYZ", min_size=1, max_size=12),
               status=st.sampled_from(["OPEN", "CLOSED"]), entry=st.integers(NOW - 40 * D, NOW + D), closed=st.integers(NOW - 40 * D, NOW + D),
               roi=st.one_of(st.none(), st.floats(-200, 500, allow_nan=False)), px=st.floats(0, 1e6, allow_nan=False))


@settings(max_examples=200, deadline=None)
@given(st.lists(_r, max_size=300), st.integers(NOW - 30 * D, NOW))
def test_props(rs, since):
    """불변식: ① 메시지는 항상 한도 안 · 끝은 참고 줄 ② 누적 성공 ≤ 건수, 합 = 각 손익 합 ③ 최악 ≤ 0 이거나 모두 이익일 때 최악 = 최소 이익"""
    t = R.build_report(rs, NOW, since, regime=-1)
    assert len(t) <= R.MAX_LEN and t.endswith(R.FOOT + "\n" + R.FOOT_B + "\n" + R.FOOT_X + "\n" + R.FOOT_V + "\n" + R.FOOT_H + "\n" + R.FOOT_T)
    if "… 외" not in t:                                                          # 안 잘렸으면 비트코인 구역 누적 줄이 독립 계산과 같다
        for m, name in R.MODES_B.items():
            k = R.stats([r for r in rs if r["mode"] == m], 0)
            seg = t[t.index("■ " + name):]
            assert (f"누적(시작 뒤) {k['n']}건" if k["n"] else "누적(시작 뒤) 닫힌 거래 0건") in seg
    if "… 외" not in t:                                                          # 극단적 이탈 구역 누적 줄 = 증거금 대비 % 독립 계산(소수 둘째 자리)
        for m, name in R.MODES_X.items():
            p = [r["roi_pct"] for r in rs if r["mode"] == m and r["status"] == "CLOSED" and r["roi_pct"] is not None]
            seg = t[t.index("■ " + name):]
            seg = seg[:seg.index("\n■ ")] if "\n■ " in seg else seg
            want = (f"누적(시작 뒤) {len(p)}건 · 성공 {sum(1 for x in p if x > 0)} · " if p else "누적(시작 뒤) 닫힌 거래 0건")
            assert want in seg and (not p or (f"합 {sum(p):+.2f}% · 최악 {min(p):+.2f}%" in seg and " USDT" not in seg.split("누적")[1]))
        for m, name in {**R.MODES_V, **R.MODES_H}.items():                        # 거래량 폭발 윗꼬리 4H·1H = 종목 줄 없이 건수 · 누적은 USDT
            k = R.stats([r for r in rs if r["mode"] == m], 0)
            seg = t[t.index("■ " + name):]
            seg = seg[:seg.index("\n■ ")] if "\n■ " in seg else seg[:seg.index("\n참고")]
            mine = [r for r in rs if r["mode"] == m]
            assert f"보유 중 {sum(r['status'] == 'OPEN' for r in mine)}건\n" in seg
            assert f"어제 진입 {sum(NOW - D <= r['entry_ts'] < NOW for r in mine)}건 · 닫힘 {sum(r['status'] == 'CLOSED' and NOW - D <= r['closed_at'] < NOW for r in mine)}건" in seg
            assert (f"누적(시작 뒤) {k['n']}건" if k["n"] else "누적(시작 뒤) 닫힌 거래 0건") in seg
            assert not any(("  닫힘 " in ln or "  진입 " in ln) for ln in seg.split("\n"))
    for m in R.MODES_X:                                                               # % 갈래 집계(반올림 전 값)
        s = R.stats([r for r in rs if r["mode"] == m], 0, 100.0)
        p = [r["roi_pct"] for r in rs if r["mode"] == m and r["status"] == "CLOSED" and r["roi_pct"] is not None]
        assert s["n"] == len(p) and abs(s["sum_f"] - sum(p)) < 1e-9 and (s["worst_f"] is None) == (not p) and (not p or s["worst_f"] == min(p))
    for m, sn in [(m, since) for m in R.MODES] + [(m, 0) for m in R.MODES_B]:
        s = R.stats([r for r in rs if r["mode"] == m], sn)
        p = [r["roi_pct"] * 10 for r in rs if r["mode"] == m and r["status"] == "CLOSED" and r["entry_ts"] >= sn and r["roi_pct"] is not None]
        assert s["n"] == len(p) and 0 <= s["win"] <= s["n"] and s["sum"] == int(round(sum(p)))
        assert (s["worst"] is None) == (not p) and (not p or s["worst"] == int(round(min(p))))
        w, l = [x for x in p if x > 0], [-x for x in p if x < 0]
        if w and l:
            al, aw = sum(l) / len(l), sum(w) / len(w)
            assert abs(s["be"] - 100 * al / (al + aw)) < 1e-6 and 0 <= s["be"] <= 100
        else:
            assert s["be"] is None
        assert s["win"] == len(w) and (s["rate"] is None) == (not p) and (not p or abs(s["rate"] - 100 * len(w) / len(p)) < 1e-9)


def test_btc_weak_section():
    """Fix 553: 비트코인 약세 SHORT 는 처음부터 누적(그림자 전환 시각 무관) · 국면 줄."""
    rs = [row(mode="bwk1", sym="OLDUSDT", entry=NOW - 20 * D, roi=29.8), row(mode="bwk1", sym="LUSDT", roi=-30.2),
          row(mode="bwk0", sym="NEWUSDT", status="OPEN", entry=NOW - 3 * 3_600_000)]
    t = R.build_report(rs, NOW, NOW - 10 * D, regime=-1)
    b = t[t.index("── 비트코인"):]
    assert "오늘 비트코인: 약세 → 새 진입 가능" in b and "누적(시작 뒤) 2건 · 성공 1 · 성공률 50.0% · 합 -4 USDT" in b
    assert "닫힘 LUSDT · 추적 · -302 USDT" in b and "보유 중 1건: NEWUSDT 3시간" in b and "OLDUSDT" not in t[:t.index("── 비트코인")]
    assert "오늘 비트코인" not in R.build_report(rs, NOW, NOW - 10 * D, regime=7)


def test_xds_section():
    """Fix 559: 극단적 이탈 SHORT 4갈래 — 처음부터 누적 · 손익은 증거금 대비 % 그대로(USDT 환산 없음)."""
    rs = [row(mode="xdsA", sym="OLDUSDT", entry=NOW - 20 * D, roi=12.4), row(mode="xdsA", sym="LUSDT", roi=-6.2, why="손절"),
          row(mode="xdsC", sym="NEWUSDT", status="OPEN", entry=NOW - 3 * 3_600_000), row(mode="xdsB", sym="BUSDT", roi=3.0, why="전부 익절")]
    t = R.build_report(rs, NOW, NOW - 10 * D)
    x = t[t.index("── 극단적 이탈"):]
    assert "■ A 공격형·상단 재진입 후보(xdsA)" in x and "누적(시작 뒤) 2건 · 성공 1 · 성공률 50.0% · 합 +6.20% · 최악 -6.20%" in x
    assert "닫힘 LUSDT · 손절 · -6.20%" in x and "보유 중 1건: NEWUSDT 3시간" in x and "닫힘 BUSDT · 전부 익절 · +3.00%" in x
    assert "USDT · 손절 · -6 USDT" not in x and "OLDUSDT" not in t[:t.index("── 극단적 이탈")]
    assert x.index("xdsA)") < x.index("xdsC)") < x.index("xdsA0)") < x.index("xdsB)")


def test_vsw_section_brief():
    """Fix 560: 거래량 폭발 윗꼬리 = 종목 줄 없이 건수·이유별 · 합은 USDT(증거금 1,000) · 누적 처음부터."""
    rs = [row(mode="vsw", sym="AUSDT", roi=29.6, why="익절"), row(mode="vsw", sym="BUSDT", roi=-15.1, why="손절", closed=NOW - 7_200_000),
          row(mode="vsw", sym="OLDUSDT", entry=NOW - 30 * D, closed=NOW - 20 * D, roi=-10.0, why="기한"),
          row(mode="vsw", sym="CUSDT", status="OPEN", entry=NOW - 3_600_000), row(mode="vswc", sym="DUSDT", status="OPEN", entry=NOW - 5 * D)]
    t = R.build_report(rs, NOW, NOW - 10 * D)
    v = t[t.index("── 거래량 폭발"):]
    assert "■ 후보: 다음 봉 시가(vsw)\n  어제 진입 1건 · 닫힘 2건(손절 1 · 익절 1) 합 +145 USDT\n  보유 중 1건\n  누적(시작 뒤) 3건 · 성공 1" in v
    assert "합 +45 USDT · 최악 -151" in v and "■ 비교: 확인 뒤 진입(vswc)\n  어제 진입 0건 · 닫힘 0건\n  보유 중 1건\n  누적(시작 뒤) 닫힌 거래 0건" in v
    assert "AUSDT" not in t and "DUSDT" not in t and R.FOOT_V in t


def test_vsh_section_brief():
    """Fix 561: 1시간봉 ×30 = Fix 560 과 같은 짧은 형식 · 4H 구역 다음 · 갈래가 섞이지 않는다."""
    rs = [row(mode="vsh", sym="HUSDT", roi=19.6, why="익절"), row(mode="vsh15", sym="HUSDT", status="OPEN", entry=NOW - 3_600_000),
          row(mode="vsw", sym="VUSDT", roi=-15.1, why="손절")]
    t = R.build_report(rs, NOW, NOW - 10 * D)
    assert t.index("── 거래량 폭발 윗꼬리 SHORT") < t.index("── 1시간봉 거래량 ×30") and t.endswith(R.FOOT_T)
    h = t[t.index("── 1시간봉 거래량 ×30"):]
    assert "■ 후보: 1H ×30 익절 −10%(vsh)\n  어제 진입 0건 · 닫힘 1건(익절 1) 합 +196 USDT\n  보유 중 0건\n  누적(시작 뒤) 1건 · 성공 1" in h
    assert "■ 비교: 1H ×30 익절 −15%(vsh15)\n  어제 진입 1건 · 닫힘 0건\n  보유 중 1건\n  누적(시작 뒤) 닫힌 거래 0건" in h
    assert "-151" not in h and "HUSDT" not in t


# ── 워커 ──
class _DB:
    def __init__(self, rows): self.rows = rows
    def execute(self, q): return SimpleNamespace(scalars=lambda: SimpleNamespace(all=lambda: self.rows))


def _setup(monkeypatch, settings_map, rows):
    from app.workers import pump_flip_daily_report_worker as WK
    sent = []

    @contextmanager
    def sess():
        yield _DB(rows)
    monkeypatch.setattr(WK, "SessionLocal", sess)
    monkeypatch.setattr(WK.W, "_setting", lambda db, k, d: settings_map.get(k, d))
    import app.services.notification_service as NS
    monkeypatch.setattr(NS, "NotificationService", lambda db: SimpleNamespace(send_system_alert=lambda title, body: sent.append((title, body))))
    return WK, sent


def _orm(**k):
    from datetime import datetime, timezone
    base = dict(mode="cfm4hg2", symbol="AAAUSDT", side="SHORT", entry_ts=NOW - 2 * D, entry_price=1.0, status="CLOSED", exit_reason="추적", roi_pct=25,
                closed_at=datetime.fromtimestamp((NOW - 3_600_000) / 1000, timezone.utc), opened_at=datetime.fromtimestamp((NOW - 2 * D) / 1000, timezone.utc))
    base.update(k)
    return SimpleNamespace(**base)


def test_worker_regime_line(monkeypatch):
    import json
    WK, sent = _setup(monkeypatch, {}, [_orm(mode="bwk1", symbol="QQQUSDT")])
    import app.core.redis_client as RC
    monkeypatch.setattr(RC, "get_redis_client", lambda: SimpleNamespace(get=lambda k: json.dumps({"at": NOW - 3_600_000, "regime": 0})))
    WK.run_pump_flip_daily_report_once(NOW)
    assert "오늘 비트코인: 엇갈림" in sent[0][1] and "QQQUSDT" in sent[0][1]
    monkeypatch.setattr(RC, "get_redis_client", lambda: SimpleNamespace(get=lambda k: json.dumps({"at": NOW - 2 * D, "regime": 0})))
    assert WK._regime(NOW) is None                                           # 하루 넘게 묵은 값은 안 씀
    for bad in ({"at": NOW - 60_000, "regime": True}, {"at": NOW + 3_600_000, "regime": -1}, {"at": "x", "regime": -1}, {"at": NOW - 60_000, "regime": -1.0}):
        monkeypatch.setattr(RC, "get_redis_client", lambda b=bad: SimpleNamespace(get=lambda k: json.dumps(b)))
        assert WK._regime(NOW) is None, bad
    monkeypatch.setattr(RC, "get_redis_client", lambda: SimpleNamespace(get=lambda k: json.dumps({"at": NOW - 60_000, "regime": -1})))
    assert WK._regime(NOW) == -1


def test_worker_off(monkeypatch):
    WK, sent = _setup(monkeypatch, {"pumpflip_shadow_report": "0"}, [_orm()])
    r = WK.run_pump_flip_daily_report_once(NOW)
    assert r["sent"] is False and not sent


def test_worker_sends(monkeypatch):
    WK, sent = _setup(monkeypatch, {"pumpflip_shadow_report_since_ms": "abc"}, [_orm(), _orm(symbol="BBBUSDT", status="OPEN", roi_pct=None, closed_at=None, exit_reason=None)])
    r = WK.run_pump_flip_daily_report_once(NOW)
    assert r == {"ok": True, "sent": True, "n_rows": 2} and len(sent) == 1
    assert sent[0][0] == WK.TITLE and "닫힘 AAAUSDT · 추적 · +250 USDT" in sent[0][1] and "BBBUSDT" in sent[0][1]


def test_worker_error_swallowed(monkeypatch):
    WK, sent = _setup(monkeypatch, {}, [])

    @contextmanager
    def boom():
        raise RuntimeError("db down")
        yield
    monkeypatch.setattr(WK, "SessionLocal", boom)
    assert WK.run_pump_flip_daily_report_once(NOW) == {"ok": False, "sent": False, "why": "RuntimeError", "n_rows": 0}


def test_worker_no_writes():
    import ast, pathlib
    src = pathlib.Path(__file__).resolve().parents[1] / "app/workers/pump_flip_daily_report_worker.py"
    tree = ast.parse(src.read_text(encoding="utf-8"))
    names = {n.attr for n in ast.walk(tree) if isinstance(n, ast.Attribute)} | {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)}
    assert not names & {"commit", "add", "delete", "update", "insert", "open_live", "flush"}


def test_worker_title_and_query_include_xds(monkeypatch):
    WK, sent = _setup(monkeypatch, {}, [_orm(mode="xdsC", symbol="XDSUSDT", roi_pct=4.6, exit_reason="손절(익절 뒤)")])
    assert WK.run_pump_flip_daily_report_once(NOW)["sent"] is True
    assert "극단적 이탈" in sent[0][0] and "닫힘 XDSUSDT · 손절(익절 뒤) · +4.60%" in sent[0][1]
    import inspect
    assert "R.MODES_X" in inspect.getsource(WK.run_pump_flip_daily_report_once) and "R.MODES_H" in inspect.getsource(WK.run_pump_flip_daily_report_once)
    assert "1H" in WK.TITLE


def test_xds_small_values_not_rounded_away():
    t = R.build_report([row(mode="xdsC", sym="TINYUSDT", roi=0.04, why="시간 손절"), row(mode="xdsC", sym="T2USDT", roi=-0.3, why="손절")], NOW, NOW - 10 * D)
    x = t[t.index("── 극단적 이탈"):]
    assert "닫힘 TINYUSDT · 시간 손절 · +0.04%" in x and "합 -0.26% · 최악 -0.30%" in x and "성공 1" in x
