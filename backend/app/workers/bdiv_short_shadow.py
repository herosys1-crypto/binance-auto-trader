"""🔻 Fix 587 4시간봉 약세 다이버전스 2단계 SHORT — 그림자(가상 기록) 워커. 주문 없음 (판정 = app/services/bdiv_short.py).

Fix 586 board 회차(15분마다 :10·:25·:40·:55 UTC, scan 회차 끝에도) 끝에 돈다:
  ① 열린 가상 포지션: 마지막으로 본 봉 뒤의 마감 15분봉으로 2단계·손절·익절·기한을 진행 → 닫히면 `bdiv:sh:closed` 에 쌓고
     누계(`bdiv:sh:sum`)를 더한다. 자료가 계속 빠져 보유 기한 + 하루가 지나도 못 닫으면 마지막 종가에 「자료 결손」 정리.
  ② 유효한 신호(`bdiv:sig:<종목>`): 신호 봉 마감 뒤 유효 시간 안의 마감 15분봉에서 진입 자리에 처음 닿은 봉 → 가상 진입,
     같은 회차에 그 뒤 마감 봉까지 진행. 한 신호에 한 번만(`bdiv:sh:done:<종목>:<신호 봉>`) · 열린 포지션이 있는 종목은 건너뜀
     · 직전 가상 포지션 마감 봉 뒤부터만 찾는다(겹치지 않게).
  두 회차가 겹치지 않게 잠금(`bdiv:sh:lock`, 30분 · 끝나면 바로 풂) — 잡지 못하면 이번 회차는 건너뜀.
설정: bdiv_short_mode (기본 shadow = 가상 기록 · off = 끔 — 실주문 모드는 아직 없다) · 숫자는 bdiv_short_* (bdiv_short.SP 참조)
🚫 실주문·인스턴스·계정 코드를 import 하지 않는다. 공개 시세만(키 없음).
"""
from __future__ import annotations

import json
import logging
import math
import time
import uuid

from app.services import bdiv as D
from app.services import bdiv_short as S
from app.services import scan_bars as SB
from app.workers import pump_flip_worker as W

logger = logging.getLogger(__name__)
SIG_KEY = "bdiv:sig:"
POS_KEY, DONE_KEY, CLOSED_KEY, EXIT_KEY, SUM_KEY, LOCK_KEY = S.POS_KEY, S.DONE_KEY, S.CLOSED_KEY, S.EXIT_KEY, S.SUM_KEY, S.LOCK_KEY
KEEP_S = 30 * 86_400                # 한 번만·직전 마감 표식 보관(초) — 열린 포지션은 만료 없이 둔다
CLOSED_N = 200                      # 마감 기록 보관 개수(누계는 SUM_KEY 에 따로)
LOCK_S = 1800                       # 한 회차는 보통 1분 안 — 넉넉히(회차 사이 15분보다 길어도 겹침은 잠금이 막음)
_UNLOCK = "if redis.call('get', KEYS[1]) == ARGV[1] then return redis.call('del', KEYS[1]) else return 0 end"
STALE_BARS = 96                     # 보유 기한 뒤 이만큼(하루) 더 못 닫으면 자료 결손 정리 — Claude가 정함
PACE_S = 0.2


def _num(db, key: str, default: float, lo: float, hi: float, whole: bool = False) -> float:
    try:
        v = float(W._setting(db, key, str(default)))
    except (TypeError, ValueError):
        return default
    if not math.isfinite(v) or not lo <= v <= hi:
        return default                                                # nan·inf·범위 밖
    if whole and v != int(v):
        return default
    return v


def settings(db) -> tuple[str, S.SP]:
    mode = str(W._setting(db, "bdiv_short_mode", "shadow") or "shadow").strip().lower()
    mode = mode if mode in ("off", "shadow") else "shadow"
    d = S.SP()
    add = _num(db, "bdiv_short_add_pct", d.add_pct, 1, 200)
    sl = _num(db, "bdiv_short_sl_pct", d.sl_pct, 1, 500)
    if sl <= add:                                                     # 손절이 2단계 자리보다 낮으면 있을 수 없는 체결 → 둘 다 기본값
        add, sl = d.add_pct, d.sl_pct
    sp = S.SP(m1=_num(db, "bdiv_short_m1", d.m1, 1, 100_000), m2=_num(db, "bdiv_short_m2", d.m2, 1, 100_000),
              lev=int(_num(db, "bdiv_short_lev", d.lev, 1, 5, whole=True)), add_pct=add,
              tp_pct=_num(db, "bdiv_short_tp_pct", d.tp_pct, 1, 90), sl_pct=sl,
              hold_bars=int(_num(db, "bdiv_short_hold_days", 7, 1, 10, whole=True) * 96), cost=d.cost)
    if not S.valid(sp):                                               # 레버·2단계·손절이 서로 맞지 않으면(청산이 먼저 오는 조합) 기본값
        logger.warning("[%s] 설정 조합이 판정 순서와 맞지 않아 기본값으로 — 레버 %s · 2단계 +%s%% · 손절 +%s%%", S.FIX, sp.lev, sp.add_pct, sp.sl_pct)
        sp = S.SP(m1=sp.m1, m2=sp.m2, tp_pct=sp.tp_pct, hold_bars=sp.hold_bars)
    return mode, sp


def _closed_bars(fetch, sym: str, start: int, t_now: int) -> list[dict]:
    """start(15분 경계)부터 지금까지의 마감 15분봉 — start 에서 시작해 이어진 앞부분만(빠지면 빈 목록)."""
    n = max(1, min(1000, (t_now - start) // S.M15 + 1))
    done, _live = SB.rest_bars(fetch(sym, "15m", n, start), S.M15, t_now)
    out = []
    for b in done:
        if b["t"] < start:
            continue
        if b["t"] != (out[-1]["t"] + S.M15 if out else start):
            break
        out.append(b)
    return out


def _load(r, key: str):
    v = r.get(key)
    return json.loads(v) if v else None


def _push_closed(pipe, sym: str, closed: dict) -> None:
    pipe.lpush(CLOSED_KEY, json.dumps(closed, allow_nan=False))
    pipe.ltrim(CLOSED_KEY, 0, CLOSED_N - 1)
    pipe.hincrby(SUM_KEY, "n", 1)
    pipe.hincrby(SUM_KEY, "win", int(closed["pnl"] > 0))
    pipe.hincrbyfloat(SUM_KEY, "pnl", float(closed["pnl"]))
    pipe.setex(EXIT_KEY + sym, KEEP_S, str(closed["exit_t"]))       # 이 종목의 다음 가상 진입은 이 봉 뒤부터


def _close(r, sym: str, closed: dict) -> None:
    pipe = r.pipeline()
    _push_closed(pipe, sym, closed)
    pipe.delete(POS_KEY + sym)
    pipe.execute()
    logger.info("[%s] 가상 SHORT 마감 %s %s 손익 %+.2f (2단계 %s)", S.FIX, sym, closed["why"], closed["pnl"], closed["stage2"])


def _keys(r, prefix: str) -> list[str]:
    return sorted({(k.decode() if isinstance(k, bytes) else k) for k in r.scan_iter(prefix + "*")})


def run(r, fetch, p: D.Params, sp: S.SP, stat: dict, clock) -> None:
    stat.update(sh_open=0, sh_new=0, sh_closed=0, sh_failed=0)
    token = uuid.uuid4().hex
    if not r.set(LOCK_KEY, token, nx=True, ex=LOCK_S):
        stat["sh_skipped"] = "lock"                                   # 다른 회차가 아직 도는 중 — 같은 상태를 두 번 처리하지 않게
        return
    try:
        _run(r, fetch, p, sp, stat, clock)
    finally:
        try:
            r.eval(_UNLOCK, 1, LOCK_KEY, token)                       # 제 토큰일 때만 지운다(한 명령 — 남의 잠금을 지우지 않게)
        except Exception:                                             # noqa: BLE001 — 못 풀면 LOCK_S 뒤 저절로 풀림
            pass


def _run(r, fetch, p: D.Params, sp: S.SP, stat: dict, clock) -> None:
    # ① 열린 가상 포지션 진행
    for key in _keys(r, POS_KEY):
        sym = key[len(POS_KEY):]
        try:
            pos = _load(r, key)
            if not isinstance(pos, dict):
                continue
            psp = S.sp_of(pos, sp)
            bars = _closed_bars(fetch, sym, pos["last_t"] + S.M15, clock())
            pos2, closed = S.advance(pos, bars, psp)
            stuck = not closed and pos2["last_t"] == pos["last_t"]                      # 이번 회차에 한 봉도 나아가지 못함(봉 없음·빠짐·깨짐 — 1,000봉 상한으로 덜 받은 것과 다름)
            if not closed and stuck and clock() - pos2["t"] > (psp.hold_bars + STALE_BARS + 1) * S.M15:
                closed = S.close_now(pos2, "자료 결손", psp)
                logger.warning("[%s] %s 15분봉이 계속 빠져 마지막 종가로 정리", S.FIX, sym)
            if closed:
                _close(r, sym, closed)
                stat["sh_closed"] += 1
            else:
                r.set(key, json.dumps(pos2, allow_nan=False))
                stat["sh_open"] += 1
        except W.Banned:
            raise
        except Exception as e:                                        # noqa: BLE001 — 이 종목만, 다음 회차에 다시
            stat["sh_failed"] += 1
            logger.warning("[%s] %s 가상 포지션 진행 실패: %s", S.FIX, sym, type(e).__name__)
        time.sleep(PACE_S)
    # ② 신호 → 가상 진입
    for key in _keys(r, SIG_KEY):
        sym = key[len(SIG_KEY):]
        try:
            s = _load(r, key)
            if not isinstance(s, dict):
                continue
            sig_t, until = int(s.get("sig_t") or 0), int(s.get("until") or 0)
            t0 = sig_t + D.H4                                         # 신호 4시간봉 마감 시각
            done_key = f"{DONE_KEY}{sym}:{sig_t}"
            t_now = clock()
            if not sig_t or t_now < t0 + S.M15 or r.exists(POS_KEY + sym) or r.exists(done_key):
                continue
            t_from = max(t0, int(r.get(EXIT_KEY + sym) or 0) + S.M15)   # 직전 가상 포지션 마감 봉 뒤부터(겹치지 않게)
            bars = _closed_bars(fetch, sym, t_from - D.BB_N * S.M15, t_now)
            hit = S.find_entry(bars, t_from, until, p)
            if hit is None:
                time.sleep(PACE_S)
                continue
            i, e = hit
            if not r.set(done_key, json.dumps({"t": bars[i]["t"], "e": e}), nx=True, ex=KEEP_S):
                continue                                              # 다른 회차가 먼저 잡은 신호(한 신호 한 번)
            try:
                pos = S.open_pos(sym, sig_t, bars[i], e, sp)
                pos2, closed = S.advance(pos, bars[i:], sp)           # 같은 회차에 이미 마감된 뒤 봉까지
                pipe = r.pipeline()
                if closed:
                    _push_closed(pipe, sym, closed)
                else:
                    pipe.set(POS_KEY + sym, json.dumps(pos2, allow_nan=False))
                pipe.execute()
            except Exception:
                try:
                    r.delete(done_key)                                # 저장 실패 = 선점 풀고 다음 회차에 다시(신호를 잃지 않게)
                except Exception:                                     # noqa: BLE001
                    pass
                raise
            stat["sh_new"] += 1
            stat["sh_closed"] += bool(closed)
            stat["sh_open"] += not closed
            logger.info("[%s] 가상 SHORT 진입 %s 진입가 %.8g (신호 봉 %s)%s", S.FIX, sym, e, sig_t,
                        f" → 같은 회차 마감 {closed['why']} {closed['pnl']:+.2f}" if closed else "")
        except W.Banned:
            raise
        except Exception as e_:                                       # noqa: BLE001 — 이 종목만
            stat["sh_failed"] += 1
            logger.warning("[%s] %s 가상 진입 판정 실패: %s", S.FIX, sym, type(e_).__name__)
        time.sleep(PACE_S)
