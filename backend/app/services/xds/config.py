"""Fix 557 설정 읽기 — 기본값은 같은 폴더 xds_config.json, 덮어쓰기는 dict(운영에선 system_settings 'xds_params').

알려진 키만 받고, 형이 다르거나 음수(문턱·비율)면 그 칸은 기본값을 쓴다. 실주문 모드는 없다(backtest|paper 만)."""
from __future__ import annotations

import copy
import json
import math
from pathlib import Path

DEFAULT_PATH = Path(__file__).with_name("xds_config.json")
INT_KEYS = {"macd_down_bars", "reentry_hold", "walk_bars", "walk_window", "swing_right", "hold_bars"}   # 봉 수 — 소수면 기본값
MODES = ("backtest", "paper")


def _num(x) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)


def _merge(base, over, key: str = ""):
    if isinstance(base, dict):
        if not isinstance(over, dict):
            return base
        out = dict(base)
        for k, v in over.items():
            if k in base and not k.startswith("_"):
                out[k] = _merge(base[k], v, k)
        return out
    if isinstance(base, bool):
        return over if isinstance(over, bool) else base
    if _num(base):
        if not _num(over):
            return base
        if base >= 0 and over < 0:          # 문턱·비율은 음수 불가 (음수 기본값 칸은 음수 허용)
            return base
        if key in INT_KEYS:
            return int(over) if float(over).is_integer() else base
        return int(over) if isinstance(base, int) and float(over).is_integer() else float(over)
    if isinstance(base, list):
        if not isinstance(over, list) or not over:
            return base
        if base and isinstance(base[0], list):                                  # 문턱·점수 쌍 목록
            if all(isinstance(p, list) and len(p) == 2 and all(_num(z) and z >= 0 for z in p) for p in over):
                thr = [p[0] for p in over]
                return [list(p) for p in over] if thr == sorted(thr) and all(p[1] <= 25 for p in over) else base
            return base
        if all(_num(z) and z >= 0 for z in over) and len(over) == len(base):    # 숫자 목록(같은 길이)
            return list(over)
        return base
    if isinstance(base, str):
        return over if isinstance(over, str) and over else base
    return base


def load(override: dict | None = None, path: Path | None = None) -> dict:
    cfg = json.loads((path or DEFAULT_PATH).read_text(encoding="utf-8"))
    out = _merge(cfg, copy.deepcopy(override or {}))
    if out.get("mode") not in MODES:
        out["mode"] = "backtest"
    for grp, path in (("overheat_weights", None), ("exhaustion", "weights")):     # 가중치 합 100 유지
        w = out[grp] if path is None else out[grp][path]; w0 = cfg[grp] if path is None else cfg[grp][path]
        if abs(sum(w.values()) - 100) > 1e-6:
            if path is None:
                out[grp] = copy.deepcopy(w0)
            else:
                out[grp][path] = copy.deepcopy(w0)
    for k in ("macd_down_bars", "reentry_hold"):
        if out["exhaustion"][k] < 1:
            out["exhaustion"][k] = cfg["exhaustion"][k]
    for k in ("walk_bars", "walk_window"):
        if out["filters"][k] < 1:
            out["filters"][k] = cfg["filters"][k]
    if out["strategies"]["C"]["swing_right"] < 1:
        out["strategies"]["C"]["swing_right"] = cfg["strategies"]["C"]["swing_right"]
    r = out["risk"]
    if len(r["tp_part"]) != len(r["tp_r"]) or sum(r["tp_part"]) > 1 + 1e-9 or r["tp_r"] != sorted(r["tp_r"]) or min(r["tp_r"]) <= 0:
        r["tp_part"], r["tp_r"] = cfg["risk"]["tp_part"], cfg["risk"]["tp_r"]
    if r["leverage"] < 1:
        r["leverage"] = cfg["risk"]["leverage"]
    return out
