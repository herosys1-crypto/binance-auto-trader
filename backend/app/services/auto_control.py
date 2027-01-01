"""🎛 Fix 374 (2026-09-16 사장님) — 자동매매 관제실: 흩어진 자동매매 스위치를 **한 곳**에 모은다.

사장님 verbatim: "자동매매 준비 가족 12종과 모든 자동매매를 한곳으로 모아서 사용과 관리가 편리하게 ui를 개선해줘"

왜 필요한가 (2026-09-16 실측):
  · 규칙 가족 12종(rf_*)은 설정만 있고 **화면이 하나도 없었다** — `system_settings` 에 직접 SQL 을 넣어야 켜졌다.
  · `auto_trading_halt`(Fix 371) 도 화면이 없었다 — 전면 중단/재개를 DB 로만 할 수 있었다.
  · 나머지 자동매매 스위치는 세 곳에 흩어져 있다: 전략 제안 패널(`/strategy-suggestions/sajangnim-settings`),
    OBV 자동(`/strategy-suggestions/obv-settings`), 그리고 화면이 없는 키들.
  · 🚨 옛 키 `sajangnim_top_short_daily_limit` 은 이름이 「daily」지만 실제 의미는 **동시 보유 상한**이고
    (`services/position_limit.py:50` LIMIT_KEYS), 0 이면 그 계열 자동 진입이 **전부** 멈춘다. 화면 라벨을 이름대로
    적으면 사장님이 오해한다 → 여기서는 의미대로 적는다 (헌법 80: 조용한 오해 금지).

이 모듈이 하는 일 = **설정 읽기·검증·쓰기와 현황 집계뿐**. 판정·주문은 하지 않는다.
설정 값의 단일 진실은 각 모듈의 SETTINGS 다 (`rule_families` · `bb_swing_rules` · `external_strategies`) —
여기서 기본값을 다시 적지 않고 그 모듈에서 읽어 온다. 옛 워커 키는 자기 SETTINGS 가 없어 여기에 근거(파일:줄)와 함께 적는다.

화이트리스트: `apply` 는 `build` 가 만든 컨트롤 키 + `daily_max_<가족키>` 만 쓴다. 그 밖의 키는 거부한다.
켜기(on)는 **사장님만** 누른다 — 이 모듈은 어떤 경로로도 자동으로 on 을 쓰지 않는다 (CLAUDE.md 2).
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Callable, Iterable

logger = logging.getLogger(__name__)

FIX = "Fix374"
MODE3 = ("off", "shadow", "on")
OFF_WORDS = ("0", "off", "false", "no")

G_GLOBAL = "전체"
G_RULE = "규칙 가족 (가상매매 채택 규칙)"          # 🗺 Fix 387: 12 → 13 (S4 추가) — 숫자는 라벨에서 뺀다
G_WORKER = "실매매 워커"
G_EXTERNAL = "외부 매매법"
GROUPS = (G_GLOBAL, G_RULE, G_WORKER, G_EXTERNAL)


# ───────────────────────── 컨트롤 정의 ─────────────────────────
@dataclass(frozen=True)
class Ctl:
    """설정 한 칸. kind = mode3 | gate3 | switch | int | num | text | json."""
    key: str
    label: str
    kind: str
    default: str
    help: str = ""
    lo: float | None = None
    hi: float | None = None
    off_means: str = ""          # switch/int 에서 「이 값이면 꺼짐」 (예: "0")
    source: str = ""             # 값의 출처 (사장님 지시 / Claude가 정함 / 실코드 기본)
    ref: str = ""                # 이 키를 읽는 코드 (파일:줄) — 사장님이 되짚을 수 있게

    def clean(self, raw: Any) -> str:
        """입력값 → 저장 문자열. 못 쓰는 값이면 ValueError."""
        v = str(raw).strip()
        if self.kind in ("mode3", "gate3"):
            if v.lower() not in MODE3:
                raise ValueError(f"{self.key}: off | shadow | on 중 하나여야 합니다 (받은 값 {v!r})")
            return v.lower()
        if self.kind == "switch":
            if v.lower() in OFF_WORDS:
                return "0"
            if v.lower() in ("1", "on", "true", "yes"):
                return "1"
            raise ValueError(f"{self.key}: 0 또는 1 이어야 합니다 (받은 값 {v!r})")
        if self.kind in ("int", "num"):
            try:
                n = float(v)
            except (TypeError, ValueError):
                raise ValueError(f"{self.key}: 숫자여야 합니다 (받은 값 {v!r})") from None
            if n != n or n in (float("inf"), float("-inf")):
                raise ValueError(f"{self.key}: 숫자여야 합니다 (받은 값 {v!r})")
            if self.lo is not None and n < self.lo:
                raise ValueError(f"{self.key}: {self.lo} 이상이어야 합니다")
            if self.hi is not None and n > self.hi:
                raise ValueError(f"{self.key}: {self.hi} 이하여야 합니다")
            return str(int(n)) if self.kind == "int" else str(n)
        if self.kind == "json":
            import json as _json
            try:
                parsed = _json.loads(v or "{}")
            except ValueError:
                raise ValueError(f"{self.key}: JSON 형식이 아닙니다") from None
            if not isinstance(parsed, dict):
                raise ValueError(f"{self.key}: {{...}} 객체여야 합니다")
            return _json.dumps(parsed, ensure_ascii=False)
        if not v:
            raise ValueError(f"{self.key}: 빈 값은 저장하지 않습니다")
        if len(v) > 200:
            raise ValueError(f"{self.key}: 200자 이하여야 합니다")
        return v


@dataclass(frozen=True)
class Panel:
    """자동매매 한 덩어리 (= 가족 하나 = 카드 하나)."""
    fam: str                      # auto_family_registry 가족키 (daily_max_<fam>) · "" = 가족 없음
    label: str
    group: str
    gate: Ctl | None = None       # 켜기/끄기 한 칸 (없으면 코드 상수 = 화면에서 끌 수 없음)
    ctls: tuple[Ctl, ...] = ()
    job: str = ""                 # scheduler_runner job id
    every: str = ""
    note: str = ""
    daily: bool = True            # daily_max_<fam> 칸을 보여줄지


def _mod_settings(module_name: str) -> dict[str, tuple[str, str, str]]:
    """가족 모듈의 SETTINGS (없거나 import 실패 = 빈 dict — 화면이 죽지 않게)."""
    try:
        import importlib
        return dict(getattr(importlib.import_module(module_name), "SETTINGS", {}) or {})
    except Exception as e:  # noqa: BLE001
        logger.warning("[%s] %s SETTINGS 읽기 실패: %s", FIX, module_name, e)
        return {}


def _ctl_from(settings: dict[str, tuple[str, str, str]], key: str, label: str, kind: str,
              *, lo: float | None = None, hi: float | None = None, off_means: str = "", ref: str = "") -> Ctl | None:
    """모듈 SETTINGS 에서 기본값·설명·출처를 그대로 가져온다 (여기서 다시 적지 않는다)."""
    row = settings.get(key)
    if row is None:
        return None
    default, help_, source = row
    return Ctl(key=key, label=label, kind=kind, default=default, help=help_, lo=lo, hi=hi,
               off_means=off_means, source=source, ref=ref)


# ───────────────────────── 레지스트리 ─────────────────────────
def _rule_panels() -> list[Panel]:
    """규칙 가족 12 — 모든 값이 rule_families.SETTINGS 에 있다."""
    try:
        from app.services.rule_families import FAMILIES, REVIEW_NOTES
    except Exception as e:  # noqa: BLE001
        logger.warning("[%s] rule_families 읽기 실패: %s", FIX, e)
        return []
    S = _mod_settings("app.services.rule_families")
    ref = "services/rule_families.py"
    out: list[Panel] = []
    for f in FAMILIES:
        gate = _ctl_from(S, f"{f.key}_mode", "모드", "mode3", ref=f"{ref} (mode_of)")
        ctls = [c for c in (
            _ctl_from(S, f"{f.key}_chart_gate", "차트 자리 게이트", "gate3", ref="services/entry_conditions.py (Fix 375)"),
            _ctl_from(S, f"{f.key}_entry", "진입 방식", "text", ref=f"{ref} (entry_of)"),
            _ctl_from(S, f"{f.key}_places", "자리", "text", ref=f"{ref} (places_of)"),
            _ctl_from(S, f"{f.key}_max_concurrent", "동시 보유 상한", "int", lo=0, hi=50, off_means="0", ref=ref),
            _ctl_from(S, f"{f.key}_cooldown_hours", "심볼 쿨다운(시간)", "num", lo=0, hi=240, ref=ref),
            _ctl_from(S, f"{f.key}_capital_usdt", "단일 진입 증거금", "num", lo=1, hi=100000, ref=ref),
            _ctl_from(S, f"{f.key}_sl_roi", "단일 진입 손절 ROI%", "num", lo=0, hi=100, ref=ref),
        ) if c is not None]
        out.append(Panel(fam=f.key, label=f"{f.label} ({f.side})", group=G_RULE, gate=gate, ctls=tuple(ctls),
                         job="rule_families", every="60초",
                         note=f"신호 = 가상매매 규칙 {f.rule} · 진입 = {f.prefix}_*"
                              + (f" · {REVIEW_NOTES[f.key]}" if f.key in REVIEW_NOTES else "")))
    return out


def _shared_rule_ctls() -> tuple[Ctl, ...]:
    """규칙 가족 12 공용 (분할 자본·TP·손절 등) — 한 칸 고치면 12종에 같이 적용된다."""
    S = _mod_settings("app.services.rule_families")
    ref = "services/rule_families.py (split_config)"
    got = (
        _ctl_from(S, "rf_split_capitals", "분할 1·2·3차 증거금", "text", ref=ref),
        _ctl_from(S, "rf_split_steps", "분할 심도 %", "text", ref=ref),
        _ctl_from(S, "rf_split_sl_roi", "분할 평단 손절 ROI%", "num", lo=1, hi=100, ref=ref),
        _ctl_from(S, "rf_split_tp1_pct", "분할 TP1 ROI%", "num", lo=1, hi=50, ref=ref),
        _ctl_from(S, "rf_split_trailing_pct", "분할 TP1 뒤 트레일링 %", "num", lo=0.5, hi=20, ref=ref),
        _ctl_from(S, "rf_leverage", "레버리지", "num", lo=1, hi=20, ref=ref),
        _ctl_from(S, "rf_allow_hedge", "같은 심볼 반대 방향 허용", "switch", off_means="0", ref=ref),
        _ctl_from(S, "rf_max_signal_age_min", "신호 유효 시간(분)", "num", lo=1, hi=240, ref=ref),
        _ctl_from(S, "rf_max_drift_pct", "가격 이동 상한 %", "num", lo=0.1, hi=20, ref=ref),
        _ctl_from(S, "rf_tp_percents", "단일 진입 TP1~4 ROI%", "text", ref=ref),
        _ctl_from(S, "rf_single_trailing_pct", "단일 진입 TP1 뒤 트레일링 %p (0 = 기본 5)", "num", lo=0, hi=20, ref=ref),
        _ctl_from(S, "entry_chart_gate_params", "차트 게이트 숫자 (JSON)", "json", ref="services/entry_conditions.py (params)"),
    )
    return tuple(c for c in got if c is not None)


def _worker_panels() -> list[Panel]:
    """옛 워커 — 자기 SETTINGS 가 없어 키·기본값·근거를 여기에 적는다 (전부 2026-09-16 코드 확인)."""
    bbs = _mod_settings("app.services.bb_swing_rules")
    W = "workers"
    return [
        # ── 정점·저점 계열 (v219/v226) — 2026-09-16 Fix 374 로 전용 스위치를 새로 달았다 ──
        Panel(fam="top_short", label="급등 정점 SHORT (v219)", group=G_WORKER, job="auto_short_at_top", every="30초",
              gate=Ctl("sajangnim_top_short_enabled", "켜기", "switch", "1",
                       "행이 없으면 켜짐 (Fix 374 이전과 같은 동작).", off_means="0",
                       source="Fix 374 신설", ref="services/worker_switch.py"),
              note="이 스위치 전에는 공용 상한 키를 0 으로 만드는 방법밖에 없었다 (다른 워커까지 멈춘다)"),
        Panel(fam="bottom_long", label="저점 LONG (v226)", group=G_WORKER, job="auto_long_at_bottom", every="30초",
              gate=Ctl("sajangnim_bottom_long_enabled", "켜기", "switch", "1",
                       "행이 없으면 켜짐 (Fix 374 이전과 같은 동작).", off_means="0",
                       source="Fix 374 신설", ref="services/worker_switch.py"),
              ctls=(Ctl("surge_pullback_long_enabled", "「급등 중 조정」 1순위 경로", "switch", "1",
                        "이 워커의 한 갈래만 끈다 (워커 전체가 아니다).", off_means="0",
                        source="사장님 선택 B (Fix 244)", ref=f"{W}/auto_long_at_bottom_worker.py:560"),)),
        Panel(fam="bb_reentry", label="실시간 재진입 (마틴게일)", group=G_WORKER, job="realtime_reentry", every="30초",
              gate=Ctl("realtime_reentry_enabled", "켜기", "switch", "1",
                       "행이 없으면 켜짐 (Fix 374 이전과 같은 동작).", off_means="0",
                       source="Fix 374 신설", ref="services/worker_switch.py")),
        Panel(fam="success_reentry", label="수익 추가 (피라미딩)", group=G_WORKER, job="success_pyramiding", every="30초",
              gate=Ctl("sajangnim_pyramid_enabled", "켜기", "switch", "1",
                       "🚨 기본 켜짐이다 (행이 없으면 ON). 9/13 KOMAUSDT·哈基米USDT 미실현 −108·−172 중 "
                       "−91·−134 가 이 자동 추가분이었다. 끄려면 0.", off_means="0",
                       source="기존 키 (Fix 138)", ref=f"{W}/success_pyramiding_worker.py:714"),
              ctls=(Ctl("sajangnim_pyramid_capital", "1회 추가 증거금", "num", "300", "", 1, 100000,
                        source="사장님 UI 값 (Fix 176)", ref="api/v1/strategy_suggestions.py:570"),
                    Ctl("pyramid_after_tp_enabled", "익절 뒤에도 추가", "switch", "1", "기본 켜짐", off_means="0",
                        source="기존 키", ref=f"{W}/success_pyramiding_worker.py:542"),
                    Ctl("pyramid_indicator_gate_enabled", "지표 게이트", "switch", "1",
                        "기본 켜짐 (끄면 조건 없이 추가)", off_means="0",
                        source="기존 키 (Fix 273)", ref=f"{W}/success_pyramiding_worker.py:520"),
                    Ctl("pyramid_cap_loss_enabled", "손절 ROI 래칫", "switch", "0",
                        "기본 꺼짐 (Fix 363 — 켜면 추가마다 손절을 몰래 낮춘다)", off_means="0",
                        source="기존 키 (Fix 363)", ref=f"{W}/success_pyramiding_worker.py:498"))),
        # 🚨 가족키를 두지 않는다 — 이 워커는 **원래 템플릿 그대로** 새 전략을 만들어서
        #    만들어진 전략의 가족은 그 템플릿의 가족이다 (여기에 하루 최대 칸을 두면 엉뚱한 가족을 세게 된다).
        Panel(fam="", label="사다리 재시작", group=G_WORKER, job="ladder_restart", every="5분", daily=False,
              gate=Ctl("ladder_restart_enabled", "켜기", "switch", "1",
                       "행이 없으면 켜짐. 관리 재진입이 프로브 모드면 이 워커는 스스로 양보한다.", off_means="0",
                       source="Fix 374 신설", ref="services/worker_switch.py"),
              note="원래 템플릿으로 다시 1단계부터 — 하루 최대는 그 템플릿의 가족 칸이 센다"),
        Panel(fam="", label="저항 반전 SHORT", group=G_WORKER, job="resistance_reversal", every="30초", daily=False,
              gate=Ctl("resistance_reversal_enabled", "켜기", "switch", "1",
                       "행이 없으면 켜짐 (Fix 374 이전과 같은 동작).", off_means="0",
                       source="Fix 374 신설", ref="services/worker_switch.py")),
        Panel(fam="", label="전고점 돌파 반전", group=G_WORKER, job="peak_break_reversal", every="30초", daily=False,
              gate=Ctl("peak_break_reversal_enabled", "켜기", "switch", "1",
                       "행이 없으면 켜짐 (Fix 374 이전과 같은 동작).", off_means="0",
                       source="Fix 374 신설", ref="services/worker_switch.py")),
        # ── 기존 스위치가 있던 것들 ──
        Panel(fam="unified_15m", label="통합 15분 진입 (v224)", group=G_WORKER, job="unified_15m_entry", every="30초",
              gate=Ctl("unified_entry_enabled", "켜기", "switch", "1", "기본 켜짐.", off_means="0",
                       source="기존 키", ref=f"{W}/unified_15m_entry_worker.py:164"),
              note="정점 감지(pump_top_detector)를 이 워커가 포괄한다 · 상한은 auto_bb_break_daily_limit"),
        Panel(fam="pump_split", label="볼밴 분할 (급등 분할 진입)", group=G_WORKER, job="pump_split", every="15분",
              gate=Ctl("pump_split_enabled", "켜기", "switch", "0", "기본 꺼짐 — 1 이어야 돈다.", off_means="0",
                       source="기존 키", ref=f"{W}/pump_split_entry_worker.py:761"),
              ctls=(Ctl("pump_split_max_concurrent", "동시 보유 상한", "int", "3", "", 0, 100, "0",
                        source="사장님 UI 값", ref="api/v1/strategy_suggestions.py:575"),
                    Ctl("pump_split_capitals", "1·2·3차 증거금", "text", "10,100,200", "",
                        source="사장님 2026-09-15 승인", ref="api/v1/strategy_suggestions.py:576"),
                    Ctl("pump_split_steps", "심도 %", "text", "3,5,7", "",
                        source="사장님 UI 값", ref="api/v1/strategy_suggestions.py:578"),
                    Ctl("pump_split_sl_roi", "평단 손절 ROI%", "num", "10", "", 1, 100,
                        source="사장님 UI 값", ref="api/v1/strategy_suggestions.py:579"))),
        Panel(fam="bb_swing", label="볼밴 스윙", group=G_WORKER, job="bb_swing", every="60초",
              gate=_ctl_from(bbs, "bb_swing_mode", "모드", "mode3", ref="services/bb_swing_rules.py:95"),
              note="상승장 SHORT 백테스트 전부 적자 · LONG 하단 지지만 흑자 (2026-09-14) → 권장 LONG"),
        Panel(fam="bb_mid_line", label="볼밴 중단선", group=G_WORKER, job="bb_mid_line", every="15분",
              gate=Ctl("bb_mid_line_mode", "모드", "mode3", "shadow", "off | shadow | on",
                       source="Claude가 정함", ref=f"{W}/bb_mid_line_worker.py:42"),
              ctls=(Ctl("bb_mid_line_max_concurrent", "동시 보유 상한", "int", "3", "", 0, 100, "0",
                        source="Claude가 정함 (표본 없음)", ref=f"{W}/bb_mid_line_worker.py:44"),
                    Ctl("bb_mid_line_capital", "증거금", "num", "100", "", 1, 100000,
                        source="Claude가 정함", ref=f"{W}/bb_mid_line_worker.py:46"),
                    Ctl("bb_mid_line_sl_price_pct", "손절 가격 %", "num", "5", "레버 2 에서 ROI −10%", 0.1, 50,
                        source="Claude가 정함", ref=f"{W}/bb_mid_line_worker.py:48"),
                    Ctl("bb_mid_line_top_n", "상위 몇 종목", "int", "30", "", 1, 200,
                        source="Claude가 정함", ref=f"{W}/bb_mid_line_worker.py:50"),
                    Ctl("bb_mid_resist_4h_ref_enabled", "4H 저항 기준 사용", "switch", "1", "", off_means="0",
                        source="Claude가 정함", ref=f"{W}/bb_mid_line_worker.py"))),
        Panel(fam="surge_ladder", label="급등 사다리", group=G_WORKER, job="surge_peak_ladder", every="30초",
              gate=Ctl("surge_ladder_mode", "모드", "mode3", "off", "기본 off (DEFAULT_MODE)",
                       source="Claude가 정함", ref=f"{W}/surge_peak_ladder_worker.py:70")),
        Panel(fam="managed_reentry", label="심볼 관리 재진입 (10 USDT 프로브)", group=G_WORKER,
              job="managed_symbols", every="60초",
              gate=Ctl("managed_symbol_entry_enabled", "진입 켜기", "switch", "1",
                       "0 = 감시만 하고 주문은 안 한다.", off_means="0",
                       source="기존 키 (Fix 365)", ref="services/managed_symbols.py:33"),
              ctls=(Ctl("managed_symbol_enabled", "심볼 관리 기능 자체", "switch", "1", "", off_means="0",
                        source="기존 키", ref="services/managed_symbols.py:32"),
                    Ctl("obv_loss_ladder_mode", "방식", "text", "probe",
                        "probe(기본, 10 USDT 반복) | ladder(Fix 364 사다리)",
                        source="사장님 2026-09-09", ref="services/managed_symbols.py:31"),
                    Ctl("managed_symbol_daily_entry_limit", "하루 재진입 상한", "int", "10", "", 0, 100, "0",
                        source="Claude가 정함", ref="services/managed_symbols.py:35"),
                    Ctl("managed_symbol_concurrent_slots", "전용 동시 보유 슬롯", "int", "5", "", 0, 50, "0",
                        source="Claude가 정함", ref="services/managed_symbols.py:42"),
                    Ctl("managed_symbol_stage1_capital", "1단계 증거금", "num", "10", "", 1, 100000,
                        source="사장님 「다시 10usdt로 진입」", ref="services/managed_symbols.py:43"),
                    Ctl("managed_symbol_max_attempts", "재진입 횟수 상한", "int", "10", "", 0, 100,
                        source="사장님", ref="services/managed_symbols.py:34"))),
        # 🚨 2026-09-16 확인: 이 키를 읽는 워커(auto_bb_breakdown)는 **스케줄에 등록돼 있지 않다**
        #    (scheduler_runner.py:354~360 주석 — v224 통합 15분 진입으로 대체). 켜도 지금은 아무 일도 없다.
        Panel(fam="", label="OBV 자동 진입 (옛 auto_bb_breakdown)", group=G_WORKER,
              job="auto_bb_breakdown", every="스케줄 등록 안 됨", daily=False,
              gate=Ctl("auto_obv_enabled", "켜기", "switch", "0",
                       "이 키를 읽는 워커가 스케줄에서 빠져 있어 지금은 효과가 없다 (되돌릴 때만 의미).",
                       off_means="0", source="기존 키", ref="workers/auto_bb_breakdown_worker.py:341"),
              note="v224 통합 15분 진입이 이 역할을 대신한다 — 되돌리려면 scheduler_runner 주석 해제 + unified_entry_enabled=0"),
        Panel(fam="", label="예약 진입 (사람이 예약한 전략)", group=G_WORKER, job="scheduled_entry",
              every="5분", daily=False,
              gate=Ctl("scheduled_entry_enabled", "켜기", "switch", "0", "기본 꺼짐 — 1 이어야 돈다.", off_means="0",
                       source="기존 키", ref=f"{W}/scheduled_entry_worker.py:64")),
    ]


# 주문을 만들지 않는 「감지 전용」 워커 — 켜기 칸을 두지 않는다 (2026-09-16 확인: 인스턴스·주문 생성 코드 0곳).
DETECTORS: tuple[tuple[str, str], ...] = (
    ("long_bottom_detector", "저점 감지 (5분) → 저점 LONG 워커가 사용"),
    ("pump_top_detector", "정점 감지 (5분) → 통합 15분 진입이 사용"),
    ("pump_dump_early_detector", "급등·급락 초기 감지 (5분) → 알람"),
    ("bb_upper_breakout_short", "BB 상단 돌파 감지 (5분) → 알람"),
    ("macd_reversal_15m", "MACD 반전 감지 (3분) → 알람"),
)


def _external_panels() -> list[Panel]:
    S = _mod_settings("app.services.external_strategies")
    ref = "services/external_strategies.py:104 (mode_of)"
    out = []
    for fam, key, label in (("fujimoto", "fujimoto_mode", "후지모토 3역 호전"),
                            ("mach7", "mach7_mode", "마하세븐 속임수 돌파"),
                            ("emapb", "emapb_mode", "EMA 추세 눌림 (Fix 423)"),
                            ("bbema", "bbema_mode", "볼린저 EMA 추세·반전 (Fix 429)"),
                            ("bbwave", "bbwave_mode", "볼린저 중심선 파동 5분 (Fix 431)"),
                            ("trima", "trima_mode", "9EMA·20SMA·200SMA 눌림 1시간 (Fix 432)"),
                            ("trpb", "trpb_mode", "정상 추세 눌림 LONG 대형 일봉 (Fix 475)")):
        gate = _ctl_from(S, key, "모드", "mode3", ref=ref)
        if gate is not None:
            out.append(Panel(fam=fam, label=label, group=G_EXTERNAL, gate=gate, job="external_strategies", every="50초"))
    # 🎰 Fix 477 세력 펌프·덤프 SHORT 마틴게일 — 일봉 신호는 세력 그림 표시 잡(매일 KST 09:15)이 같이 본다
    gate = _ctl_from(_mod_settings("app.services.pump_dump_short"), "pds_mode", "모드", "mode3", ref="services/pump_dump_short.py (params_from)")
    if gate is not None:
        out.append(Panel(fam="pds", label="세력 펌프·덤프 SHORT 마틴게일 일봉 (Fix 477)", group=G_EXTERNAL, gate=gate,
                         job="pump_profile", every="매일 09:15"))
    # 🧪 Fix 501 급등 정점 4H — 🥇 Fix 547 부터 지표 8개 약세 확인 뒤 SHORT · 📐 Fix 548 부터 2배 · 확장 한 번 · 25% 사다리 익절 — 실주문은 증거금·가족 손실 한도를 넣어야 나간다(0 이면 그림자만)
    S = _mod_settings("app.services.pump_flip_live")
    gate = _ctl_from(S, "pumpflip_mode", "모드", "mode3", ref="services/pump_flip_live.py (live_params)")
    if gate is not None:
        ctls = tuple(c for c in (
            _ctl_from(S, "pumpflip_margin_usdt", "진입 증거금 USDT (0 = 실주문 안 함 · 레버리지 2배 · 최대 15,000 · 확장까지 하고 지면 이 금액의 약 91%)", "num", lo=0, hi=15000, off_means="0",
                      ref="services/pump_flip_live.py (MARGIN_MAX)"),
            # 가족 7일 손실 한도(pumpflip_loss_breaker_usdt)는 관제실이 모든 가족에 자동으로 붙이는 칸을 쓴다 (중복 금지)
            _ctl_from(S, "pumpflip_max_concurrent", "동시 보유 종목 수", "int", lo=1, hi=20, ref="services/pump_flip_live.py (open_live)"),
            _ctl_from(S, "copy_solo_enabled", "주 계정 증거금이 부족하면 서브계정만 진입 (「따라 하기」가 켜져 있어야 함)", "switch", off_means="0", ref="services/copy_solo.py"),
            _ctl_from(S, "copy_solo_loss_limit_usdt", "서브만 진입 — 서브마다 최근 7일 1번 손실 한도 USDT (0 = 1번 손실 한도 × 따라 하기 비율)", "num", lo=0, hi=100000,
                      ref="services/copy_solo.py (loss_limit)"),
            _ctl_from(S, "pumpflip_wait_pct", "신호 뒤 실제 가격이 이만큼(%) 더 가야 진입 (SHORT = 더 오르면 · LONG = 더 내리면 · 1번·3번 공용 · 0 = 신호 즉시)", "num", lo=0, hi=50, off_means="0",
                      ref="services/pump_flip_wait.py"),
            _ctl_from(S, "pumpflip_wait_hours", "그 가격을 기다리는 시간 (지나면 그 신호는 버림)", "num", lo=1, hi=240, ref="services/pump_flip_wait.py"),
            _ctl_from(S, "pumpflip_long_enabled", "1번 LONG 실주문 (가격 대기 진입에서만)", "switch", off_means="0", ref="services/pump_flip_live.py (FAM_4HL)"),
            _ctl_from(S, "pumpflip_wait_sl_short_pct", "대기 진입 SHORT 손절 — 진입가에서 가격 % (지표 확인 갈래는 30% 고정)", "num", lo=3, hi=40, ref="services/pump_flip_wait.py"),
            _ctl_from(S, "pumpflip_wait_sl_long_pct", "대기 진입 LONG 손절 — 진입가에서 가격 %", "num", lo=3, hi=40, ref="services/pump_flip_wait.py"),
            _ctl_from(S, "pumpflip_extend_part_pct", "포지션 확장 크기 — 진입 증거금의 % (50 = 1,000 이면 500 · 0 = 안 함)", "num", lo=0, hi=100, off_means="0",
                      ref="services/pump_flip_live.py (extend_params)"),
            _ctl_from(S, "pumpflip_extend_roi", "확장하는 손실 ROI% (1번·3번 공용)", "num", lo=5, hi=70, ref="services/pump_flip_live.py (extend_params)"),
            _ctl_from(S, "pumpflip_extend_max_roi", "이 손실 ROI% 를 넘으면 확장 안 하고 손절 (1번·3번 공용)", "num", lo=5, hi=70, ref="services/pump_flip_live.py (extend_params)"),
        ) if c is not None)
        out.append(Panel(fam="pumpflip", label="급등 정점 4시간 1번 · 2배 · 신호 뒤 ±7% 에서 진입 (Fix 498·548·573)", group=G_EXTERNAL, gate=gate,
                         ctls=ctls, job="pump_flip", every="15분 · 가격 대기 1분",
                         note="숏 신호 뒤 실제 가격이 7% 더 오르면 SHORT · 롱 신호 뒤 7% 더 내리면 LONG(72시간 안 · 레버리지와 무관한 코인 가격). 지표 확인 갈래 = 신호 뒤 120시간 안에 1시간·4시간봉 RSI·MACD·OBV·CCI 가 처음 모두 약세가 되면 SHORT 2배 · 손실 58% 에서 포지션 확장 한 번 · 손절 = 합친 증거금의 60% · 익절 = ROI 25% 부터 25%씩 · 3번과 함께 켜도 같은 신호는 한 번만 산다"))
    # 🪜 Fix 599 새 최고점 사다리 SHORT — 누적 손실 한도(npl_loss_breaker_usdt)는 관제실이 자동으로 붙인다
    NS = _mod_settings("app.services.newpeak_live")
    gate = _ctl_from(NS, "npl_mode", "모드", "mode3", ref="services/newpeak_live.py (params)")
    if gate is not None:
        ref = "services/newpeak_live.py (params)"
        ctls = [_ctl_from(NS, "npl_first_early", "1단계를 1번 신호 전 고점에서 (끄면 지금 방식)", "switch", off_means="0", ref=ref),
                _ctl_from(NS, "npl_obv_drop_pct", "OBV 거르기 — OBV 가 폭등 중 쌓은 양의 몇 % 이상 줄었을 때만 진입 (0 = 안 씀 · 시험한 값 25)", "num", lo=0, hi=100, off_means="0", ref=ref),
                _ctl_from(NS, "npl_max_concurrent", "동시에 진행하는 종목 수", "int", lo=1, hi=10, ref=ref)]
        ctls += [_ctl_from(NS, f"npl_usdt_{k}", f"{k}단계 증거금 USDT (1배)", "num", lo=5, hi=5000, ref=ref) for k in range(1, 5)]
        ctls += [_ctl_from(NS, f"npl_gap_{k}", f"{k}단계 간격 — {k - 1}단계 진입가보다 몇 % 이상 오른 새 최고점에서만", "num", lo=0, hi=300, ref=ref) for k in range(2, 5)]
        ctls += [_ctl_from(NS, f"npl_entry_up_{k}", f"{k}단계 진입가 — 신호가보다 몇 % 위 (0 = 바로)", "num", lo=0, hi=100, ref=ref) for k in range(1, 5)]
        ctls += [_ctl_from(NS, "npl_no_stop", "손절 없이 들고 가기 — 켜면 지금 들고 있는 사다리에도 적용(익절은 계속 · 거래소 강제청산은 못 막음)", "switch", off_means="0", ref=ref),
                 _ctl_from(NS, "npl_sl_pct", "손절 — 합친 평균 진입가에서 가격 % (「손절 없이」를 켜면 안 씀)", "num", lo=3, hi=60, ref=ref),
                 _ctl_from(NS, "npl_wait_hours", "진입가를 기다리는 시간", "num", lo=1, hi=240, ref=ref)]
        out.append(Panel(fam="npl", label="새 최고점 사다리 SHORT 100→300→1,200→2,400 · 1배 (Fix 599)", group=G_EXTERNAL, gate=gate,
                         ctls=tuple(x for x in ctls if x is not None), job="newpeak_live", every="1분",
                         note="첫 신호 = 24시간 20% 이상 급등해 7일 최고점을 찍고 꺾인 4시간봉(또는 「1번 신호 전 고점」을 켜면 1번 조건이 갖춰진 뒤 꺾인 1시간봉) · 다음 단계 = 새 최고점이 나온 뒤 꺾일 때만(앞 단계가 손절됐어도) · 손실 차단 기준 = 켠 뒤 누적 · "
                              "서브계정 복제 없음 · 기다리는 진입가 고치기와 단계별 성적 = 아래 「사다리 실주문」 칸"))
    # 🧺 Fix 603 분산 묶음 — 가족 손실 차단기 대신 자기 누적 한도(실현+평가)를 쓴다
    BS = _mod_settings("app.services.bundle_live")
    gate = _ctl_from(BS, "bundle_mode", "모드", "mode3", ref="services/bundle_live.py (params)")
    if gate is not None:
        ref = "services/bundle_live.py (params)"
        ctls = tuple(c for c in (
            _ctl_from(BS, "bundle_account_id", "묶음 전용 계정 번호 (주 계정 안 됨 · 「따라 하기」 꺼야 함 · 0 = 실주문 안 함)", "int", lo=0, hi=1000000, off_means="0", ref=ref),
            _ctl_from(BS, "bundle_capital_usdt", "쓸 돈 USDT (300 이상 · 0 = 실주문 안 함)", "num", lo=0, hi=10000000, off_means="0", ref=ref),
            _ctl_from(BS, "bundle_loss_limit_usdt", "누적 손실 한도 USDT — 닿으면 모두 정리하고 멈춤 (0 = 실주문 안 함)", "num", lo=0, hi=10000000, off_means="0", ref=ref),
            _ctl_from(BS, "bundle_multiplier", "크기 배수 1~3 (클수록 수익도 낙폭도 커짐)", "num", lo=0.1, hi=3, ref=ref),
        ) if c is not None)
        out.append(Panel(fam="", label="분산 묶음 LONG+SHORT · 하루 한 번 (Fix 603)", group=G_EXTERNAL, gate=gate, ctls=ctls, job="bundle_live", every="5분 · 주문은 매일 10:15", daily=False,
                         note="8개 일봉 로직을 한 계정에 합쳐 LONG·SHORT 약 50~60종목을 작게 나눠 든다 · 전면 중단과 별개로 이 칸으로만 켜고 끔 · 켜기 = 모드 on + 계정 + 쓸 돈 + 손실 한도 · "
                              "끄면 묶음 포지션을 모두 시장가로 정리 · 성적 = 위 「분산 묶음」 칸"))
    # 🧭 Fix 608 기간별 팀 가상 계좌 — 주문 없음
    TS = _mod_settings("app.services.horizon_team")
    gate = _ctl_from(TS, "team_enabled", "가상 잔액 기록", "switch", off_means="0", ref="services/horizon_team.py (config)")
    if gate is not None:
        ref = "services/horizon_team.py (config)"
        ctls = tuple(c for c in (
            _ctl_from(TS, "team_capital_usdt", "가상 시작 금액 USDT", "num", lo=100, hi=100000000, ref=ref),
            _ctl_from(TS, "team_trade_pct", "단기·중기 거래 하나의 크기 — 잔액의 %", "num", lo=0.1, hi=20, ref=ref),
            _ctl_from(TS, "team_slots", "단기·중기 각각 동시 최대 거래 수", "int", lo=1, hi=50, ref=ref),
            _ctl_from(TS, "team_loss_pct", "총 손실 한도 %", "num", lo=1, hi=90, ref=ref),
        ) if c is not None)
        out.append(Panel(fam="", label="기간별 팀 가상 계좌 · 주문 없음 (Fix 608)", group=G_EXTERNAL, gate=gate, ctls=ctls, job="horizon_team", every="1시간", daily=False,
                         note="단기(Fix 606)·중기(Fix 607)·장기(Fix 603)의 가상 기록을 계좌 하나로 합쳐 본다 · 칸을 바꾸면 처음부터 다시 계산 · 성적 = 위 「기간별 팀 가상 계좌」 칸"))
    # 🧪 Fix 526 급등 정점 4H 완화(4hx) — 그림자 감시와 같은 모드 칸 · 실주문은 자기 증거금·손실 한도(관제실 자동 칸)를 넣어야 나간다
    gate = _ctl_from(S, "pumpflip4hx_mode", "모드", "mode3", ref="services/pump_flip_live.py (FAM_4HX · live_params)")
    if gate is not None:
        ctls = tuple(c for c in (
            _ctl_from(S, "pumpflip4hx_margin_usdt", "진입 증거금 USDT (0 = 실주문 안 함 · 최대 15,000)", "num", lo=0, hi=15000, off_means="0",
                      ref="services/pump_flip_live.py (MARGIN_MAX)"),
            _ctl_from(S, "pumpflip4hx_max_concurrent", "동시 보유 종목 수 (4H 와 따로)", "int", lo=1, hi=20, ref="services/pump_flip_live.py (open_live)"),
            _ctl_from(S, "pumpflip4hx_sides", "실주문 방향 SHORT | LONG | BOTH", "text", ref="services/pump_flip_live.py (sides_of)"),
            # 12/09 사장님 「TP1 35 + 고점 대비 15%p 되돌림」 — Fix 548 부터 1번·3번·4hx 가 같이 쓴다 · 새 인스턴스에만
            _ctl_from(S, "pumpflip_tp1_roi", "첫 익절 TP1 ROI% (1번·3번·4hx 공용 · 새 진입부터)", "num", lo=5, hi=300, ref="services/pump_flip_live.py (exit_params)"),
            _ctl_from(S, "pumpflip_trailing_retrace_pct", "첫 익절 뒤 고점 대비 되돌림 청산 %p (1번·3번·4hx 공용)", "num", lo=1, hi=50,
                      ref="services/pump_flip_live.py (exit_params)"),
        ) if c is not None)
        out.append(Panel(fam="pumpflip4hx", label="급등 정점 4H 완화 SHORT · 돌파 LONG (Fix 514·526)", group=G_EXTERNAL, gate=gate,
                         ctls=ctls, job="pump_flip_tf", every="15분"))
    # 🎯 Fix 544 급등 정점 지표 합의(3번) — 4H 신호 뒤 −3% + 1h·4h 네 지표 모두 하락일 때 · 📐 Fix 548 부터 1번과 같은 2배·확장·사다리
    gate = _ctl_from(S, "pumpflipi4_mode", "모드", "mode3", ref="services/pump_flip_live.py (FAM_I4 · live_params)")
    if gate is not None:
        ctls = tuple(c for c in (
            _ctl_from(S, "pumpflipi4_margin_usdt", "진입 증거금 USDT (0 = 실주문 안 함 · 레버리지 2배 · 최대 15,000 · 확장까지 하고 지면 이 금액의 약 91%)", "num", lo=0, hi=15000,
                      off_means="0", ref="services/pump_flip_live.py (MARGIN_MAX)"),
            _ctl_from(S, "pumpflipi4_extend_part_pct", "포지션 확장 크기 — 진입 증거금의 % (50 = 1,000 이면 500 · 0 = 안 함)", "num", lo=0, hi=100, off_means="0",
                      ref="services/pump_flip_live.py (extend_params)"),
            _ctl_from(S, "pumpflipi4_max_concurrent", "동시 보유 종목 수", "int", lo=1, hi=20, ref="services/pump_flip_live.py (open_live)"),
        ) if c is not None)
        out.append(Panel(fam="pumpflipi4", label="급등 정점 지표 합의 SHORT 3번 · 2배 · 확장 한 번 (Fix 544·548)", group=G_EXTERNAL, gate=gate,
                         ctls=ctls, job="pump_flip_confirm", every="매시 :02 · :13",
                         note="손실 차단 기준 = 최근 7일이 아니라 켠 뒤(푼 뒤) 누적 · 권장 = 두 번 질 금액 (진입 증거금 × 1.8) · 1번과 함께 켜면 1번이 안 산 신호만 산다"))
    return out


def global_ctls() -> tuple[Ctl, ...]:
    """전체 스위치. 🚨 halt 는 값의 의미가 거꾸로다 (1 = 중단) — 화면에서 라벨로 구분한다."""
    return (
        Ctl("legacy_logic_visible", "기존 자동 로직 보이기·실행", "switch", "0",
            "0 = 감춤 (기존 자동 진입·알림·제안 잡을 실행하지 않고 화면 카드도 감춘다 — 지우지는 않는다) · 1 = 다시 보이고 실행. "
            "사장님이 만든 인스턴스에 작용하는 잡과 주문·점검 인프라·급등 정점 그림자는 늘 돈다.",
            off_means="0", source="사장님 2026-12-01 「기존로직을 삭제보다는 감출수 있게 해줘 기본 감춰주고」",
            ref="services/legacy_logic.py (LEGACY_JOBS · should_skip)"),
        Ctl("auto_trading_halt", "자동매매 전면 중단", "switch", "1",
            "1 = 중단 (사람이 만든 전략·사람이 누른 버튼만 주문) · 0 = 자동매매 허용. "
            "행이 없거나 읽기 실패도 중단으로 본다 (fail-closed).",
            off_means="0", source="사장님 2026-09-14 「모든 자동매매는 중단해줘」",
            ref="services/auto_trading_halt.py:47 (halt_enabled)"),
        Ctl("chart_gate_default", "차트 자리 게이트 기본값", "gate3", "on",
            "가족 칸(<가족>_chart_gate)이 비어 있는 실매매 가족에 쓴다. 사람 전략·규칙 가족은 대상이 아니다.",
            source="사장님 2026-09-17 「실매매 워커에도 차트 게이트 적용해줘」", ref="services/chart_gate_live.py (DEFAULT_KEY)"),
        Ctl("force_cci_gate_default", "세력 CCI 게이트 기본값 (볼밴 계열)", "gate3", "shadow",
            "볼밴 계열 5 가족(볼밴 분할·스윙·중단선·BB 이탈·BB 손절 뒤 재진입)의 칸이 비어 있을 때 쓴다. "
            "shadow = 판정만 기록 · on = LONG 은 1시간 세력 CCI>0, SHORT 은 <0 일 때만 새 전략을 만든다.",
            source="사장님 2026-09-19 「볼밴전략도 적극적으로 적용해줘」 · 기본 shadow 는 Claude가 정함 (효과 작음)",
            ref="services/force_cci_gate.py (DEFAULT_KEY)"),
        Ctl("family_loss_breaker_enabled", "가족별 손실 차단기", "switch", "1",
            "켬 = 자동매매 가족의 최근 N일 실현 합이 −기준 밑이면 그 가족의 새 전략을 막고, 관제실에서 풀 때까지 유지 + 알림.",
            off_means="0", source="사장님 2026-09-19 「자동은 적게벌어도 벌어야」 → 「차단기만 개발」",
            ref="services/family_loss_breaker.py (Fix 384)"),
        Ctl("family_loss_breaker_days", "손실 차단기 — 최근 며칠", "int", "7", "이 기간 안에 끝난 전략의 실현 손익을 더한다.",
            lo=1, hi=30, source="Claude가 정함 (45일 모의 = 7일·−30·풀 때까지 유지가 가장 적게 잃음)",
            ref="services/family_loss_breaker.py (S_DAYS)"),
        Ctl("family_loss_breaker_usdt", "손실 차단기 — 기준 USDT", "num", "30", "실현 합이 −이 값 밑이면 막는다.",
            lo=1, hi=100000, source="Claude가 정함", ref="services/family_loss_breaker.py (S_USDT)"),
        Ctl("auto_daily_limit_enabled", "가족별 하루 최대 한도 사용", "switch", "1",
            "0 = 하루 최대 한도를 아예 보지 않는다 (위험).", off_means="0",
            source="사장님 2026-09-15 「모두 일최대 1개」", ref="services/auto_family_registry.py (enabled)"),
        Ctl("sajangnim_top_short_daily_limit", "옛 워커 동시 보유 상한", "int", "20",
            "🚨 이름은 daily 지만 실제 의미는 **동시 보유 상한**이고, 0 이면 정점 SHORT·저점 LONG·실시간 재진입·"
            "BB 이탈 계열 자동 진입이 전부 멈춘다.", lo=0, hi=200, off_means="0",
            source="사장님 UI 값 (Fix 112b)", ref="services/position_limit.py:50 (LIMIT_KEYS)"),
        Ctl("auto_bb_break_daily_limit", "옛 워커 동시 보유 상한 (2순위 키)", "int", "20",
            "위 키가 비어 있을 때만 쓰인다. 두 키를 다르게 두면 헷갈리니 같게 두는 것이 안전하다.",
            lo=0, hi=200, off_means="0", source="옛 카드 값", ref="services/position_limit.py:51"),
    )


# 🎯 Fix 376 반박 검증: 전략 생성 게이트·하루 최대는 적용되는데 화면 줄이 없던 가족 — 칸 두 개(차트 게이트·하루 최대)만 둔다.
_GATE_ONLY_FAMILIES: tuple[tuple[str, str, str], ...] = (
    ("human_template_auto", "사람 전략 자동 재시작·재진입", "청산 뒤 자동 재진입·사다리 재시작이 사람 템플릿을 다시 열 때"),
    ("pending_hc", "HC 속행", "auto_bb_break …PENDING_HC_FAST"),
    ("rt_lastchance", "라스트 찬스 재진입", "auto_bb_break …_lastchance"),
    ("obv_hold", "OBV 보류 진입", "auto_bb_break …OBV_HOLD"),
    ("bb_break", "BB 이탈 자동 (그 밖)", "auto_bb_break (꼬리 표식 없음)"),
    ("sajangnim_top", "정점 SHORT v219 (옛 종류)", "strategy_type sajangnim_top…"),
    ("chart_pattern", "차트 패턴", "strategy_type chart_pattern…"),
    ("auto_other", "기타 자동", "분류 안 되는 자동 전략 — 종류별 칸은 chart_gate_default 를 따른다"),
)


def _gate_only_panels() -> list[Panel]:
    out = []
    for fam, label, note in _GATE_ONLY_FAMILIES:
        gate = Ctl(f"{fam}_chart_gate", "차트 자리 게이트", "gate3", "on",
                   "on = 차트 자리가 아니면 이 가족의 새 전략을 만들지 않는다. 행이 없으면 chart_gate_default → on.",
                   source="사장님 2026-09-17 「실매매 워커에도 차트 게이트 적용해줘」",
                   ref="services/chart_gate_live.py (mode_for)")
        out.append(Panel(fam=fam, label=label, group=G_WORKER, gate=gate, job="(여러 워커)", every="—",
                         note=f"켜기 스위치가 따로 없는 가족 — {note}"))
    return out


def _with_live_gate(p: Panel) -> Panel:
    """🎯 Fix 376: 실매매 가족 줄에 「차트 자리 게이트」 칸 (판정 = services/chart_gate_live · 전략 생성 지점)."""
    if not p.fam:
        return p
    from dataclasses import replace
    gate = Ctl(f"{p.fam}_chart_gate", "차트 자리 게이트", "gate3", "on",
               "on = 차트 자리(SHORT 16시간 고점 −3% 이내·일봉 UP 아님 / LONG 24h −5% 또는 5분 고점 −4% 조정)가 아니면 "
               "전략을 만들지 않는다. 행이 없으면 chart_gate_default → on.",
               source="사장님 2026-09-17 「실매매 워커에도 차트 게이트 적용해줘」 · 숫자 Claude가 정함",
               ref="services/chart_gate_live.py (mode_for)")
    from app.services.chart_gate_live import FAMILY_DEFAULT as _GATE_FAM_DEFAULT
    if p.fam in _GATE_FAM_DEFAULT:          # 가족 기본(급등 정점 = off)을 화면 기본값에도 그대로 (실제 판정 mode_for 와 같게)
        gate = replace(gate, default=_GATE_FAM_DEFAULT[p.fam])
    if p.fam == "success_reentry":
        gate = replace(gate, help="이 칸은 「익절 뒤 재진입」으로 **새 전략을 만들 때**만 본다. "
                                  "기존 포지션에 붙는 피라미딩 추가 주문은 새 전략이 아니라 이 게이트를 지나지 않는다.")
    return replace(p, ctls=(gate,) + tuple(p.ctls))


def _with_force_cci(p: Panel) -> Panel:
    """📊 Fix 380: 볼밴 계열 줄에 「세력 CCI 게이트」 칸 (판정 = services/force_cci_gate · 전략 생성 지점)."""
    from app.services.force_cci_gate import BB_FAMILIES
    if p.fam not in BB_FAMILIES:
        return p
    from dataclasses import replace
    gate = Ctl(f"{p.fam}_force_cci_gate", "세력 CCI 게이트", "gate3", "shadow",
               "on = LONG 은 1시간 세력 CCI>0, SHORT 은 <0 일 때만 이 가족의 새 전략을 만든다. "
               "행이 없으면 force_cci_gate_default → shadow(기록만). 근거 docs/learning/BB_FORCE_CCI_2026-09-19.md",
               source="사장님 2026-09-19 「볼밴전략도 적극적으로 적용해줘」 · 기본 shadow 는 Claude가 정함",
               ref="services/force_cci_gate.py (mode_for)")
    return replace(p, ctls=tuple(p.ctls) + (gate,))


def _with_loss_breaker(p: Panel) -> Panel:
    """⛔ Fix 384: 자동매매 가족 줄마다 「손실 차단」 칸 (1 = 막는 중 · 0 = 허용 — 풀면 그 뒤 손익만 다시 센다)."""
    if not p.fam:
        return p
    from dataclasses import replace
    c = Ctl(f"{p.fam}_loss_breaker", "손실 차단", "switch", "0",
            "막는 중 = 최근 손실로 차단기가 이 가족의 새 전략을 막고 있다. 「허용」으로 저장하면 풀리고, 그 시각 뒤 손익만 다시 센다.",
            source="Fix 384 가족별 손실 차단기 (자동으로 막는 중이 된다)", ref="services/family_loss_breaker.py (key_for)")
    u = Ctl(f"{p.fam}_loss_breaker_usdt", "손실 차단 기준 USDT (0 = 공통값)", "num", "0",
            "이 가족만의 차단 기준. 0(또는 1 미만)이면 공통 「손실 차단기 — 기준 USDT」(기본 30)를 쓴다. 자본을 키우면 같은 비율로 올린다(계획서 4절: 30U → 90 · 100U → 300).",
            lo=0, hi=100000, source="Fix 444 (Claude가 정함 — 기본 0 = 지금과 같음)", ref="services/family_loss_breaker.py (limit_for)")
    return replace(p, ctls=tuple(p.ctls) + (c, u))


def panels() -> list[Panel]:
    return [_with_loss_breaker(_with_force_cci(p)) for p in
            (_rule_panels() + [_with_live_gate(p) for p in _worker_panels() + _external_panels()]
             + _gate_only_panels())]


# 🙈 Fix 546 (2026-12-14 사장님 「자동매매가 승율이 90%이하는 모두 자동매매에서 숨김으로 만들어줘」):
#   여기 없는 줄은 관제실에서 기본으로 숨긴다(화면만 — 설정·워커·그림자 기록은 그대로). 실주문 ON 이거나 실주문 포지션을 들고 있는 줄은 숨기지 않는다.
#   📐 Fix 548: 지금 두 줄은 2배·확장 방식이라 90% 아래(88.9·87.0)지만 사장님이 실주문으로 직접 정했다 → 계속 보인다.
#   기준 = 승률 90% 초과 **이면서 합계 플러스**. 근거가 새로 생기면 한 줄 더한다 (줄 식별자 = line_id).
WIN_OVER_90: dict[str, str] = {
    "bundle_mode": "사장님 12/30 개발 지시 · 승률이 아니라 분산으로 버는 묶음 — 과거 시험 2021~26 연 +16.9% · 낙폭 14.9%(실주문 실적 아님)",
    "npl": "사장님 12/28 지정(간격 50% · 손절 없음) · 과거 시험 6,447번 평균 +4.3 USDT, 가장 나쁜 순환 −3,880(실주문 실적 아님)",
    "pumpflip": "사장님 12/14 실주문 지정 · 24개월 재생(2배·확장) 117건 88.9% +14,916 (증거금 1,000+500 · 실주문 실적 아님)",
    "pumpflipi4": "사장님 12/14 실주문 지정 · 24개월 재생(2배·확장) 100건 87.0% +10,304 (증거금 1,000+500 · 실주문 실적 아님)",
}


# ══════════════════════════════════════════════════════════════════════
# 🗂 Fix 381 (2026-09-19 사장님) — 한 줄씩 순서대로
#   사장님: "자동매매 전략 모두 한눈에 관리할수 있게 정리해서 한줄로 순서를 정해서 나열하고
#           선택하면 풀다운 메뉴로 볼수있게 정리해줘 자동매매 전략이 너무 많이 복잡해"
#   순서 = 사장님 사상(① 급등 정점 SHORT ② 저점 LONG ③ 급등 사다리) → 볼밴 → 재진입·추가 → 반전·기타 → 규칙 가족 → 외부.
#   줄 식별자 = 가족키, 가족키가 없는 줄은 켜기 스위치 키. 여기 없는 줄은 맨 끝 「기타」로 간다 (테스트가 빠짐을 잡는다).
# ══════════════════════════════════════════════════════════════════════
LINE_ORDER: tuple[tuple[str, tuple[str, ...]], ...] = (
    # 🧪 Fix 505 (2026-12-02 사장님 「새 전략은 맨 위 묶음으로」 · 「못찾겠어」): 지금 운영하는 새 전략을 맨 위에
    ("⓪ 새 전략 — 급등 정점 SHORT · 돌파 LONG", ("pumpflip", "pumpflip4hx", "pumpflipi4", "npl", "bundle_mode", "team_enabled")),
    ("① 사장님 핵심", ("top_short", "bottom_long", "surge_ladder")),
    ("② 볼밴 계열", ("pump_split", "bb_swing", "bb_mid_line", "bb_break")),
    ("③ 재진입 · 추가", ("bb_reentry", "success_reentry", "managed_reentry", "ladder_restart_enabled",
                      "rt_lastchance", "human_template_auto")),
    ("④ 반전 · 기타 실매매", ("unified_15m", "resistance_reversal_enabled", "peak_break_reversal_enabled",
                          "auto_obv_enabled", "obv_hold", "pending_hc", "scheduled_entry_enabled",
                          "chart_pattern", "sajangnim_top", "auto_other")),
    ("⑤ 규칙 가족 (가상매매 채택 규칙)", ("rf_s2_short", "rf_bottom_long", "rf_surge_long", "rf_confirm_peak",
                                      "rf_toprev", "rf_off8", "rf_s1_breakdown", "rf_wick_short", "rf_pullback_long",
                                      "rf_multiday_long", "rf_l1_hist_long", "rf_wick_long", "rf_zone_s4",
                                      "rf_consensus_long", "rf_pumptop30", "rf_pumptop_mid")),
    ("⑥ 외부 매매법", ("fujimoto", "mach7", "emapb", "bbema", "bbwave", "trima", "trpb", "pds")),
)
SECTION_REST = "⑦ 기타"


def line_id(p: Panel) -> str:
    return p.fam or (p.gate.key if p.gate is not None else p.label)


def line_order() -> dict[str, tuple[int, str]]:
    """줄 식별자 → (순번 1부터, 묶음 이름)."""
    out: dict[str, tuple[int, str]] = {}
    n = 0
    for sec, ids in LINE_ORDER:
        for i in ids:
            n += 1
            out[i] = (n, sec)
    return out


def whitelist() -> dict[str, Ctl]:
    """쓸 수 있는 키 전체. daily_max_* 는 가족키에서 만든다."""
    out: dict[str, Ctl] = {c.key: c for c in global_ctls()}
    for c in _shared_rule_ctls():
        out[c.key] = c
    for p in panels():
        if p.gate is not None:
            out[p.gate.key] = p.gate
        for c in p.ctls:
            out[c.key] = c
        if p.fam and p.daily:
            from app.services.auto_family_registry import FAMILY_DAILY_DEFAULT   # 🧪 Fix 503 가족별 기본값을 화면에도
            out[f"daily_max_{p.fam}"] = Ctl(
                f"daily_max_{p.fam}", "하루 최대 진입", "int", str(FAMILY_DAILY_DEFAULT.get(p.fam, 1)),
                "KST 자정 기준. 0 = 이 가족 새 진입 없음.", lo=0, hi=1000, off_means="0",
                source="사장님 2026-09-15 「모두 일최대 1개」", ref="services/auto_family_registry.py (daily_max)")
    return out
