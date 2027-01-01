import logging
from datetime import datetime, timedelta, timezone   # Fix 219: 발화 시각 오프셋

from apscheduler.schedulers.blocking import BlockingScheduler
from apscheduler.triggers.interval import IntervalTrigger
from apscheduler.triggers.cron import CronTrigger

# logging.basicConfig 호출 (이게 없으면 APScheduler/우리 logger.info 가 stdout 에 안 보임)
import app.core.logging  # noqa: F401
from app.core.crypto import decrypt_text
from app.core.redis_client import get_redis_client
from app.observability.metrics import scheduler_leader_status
from app.workers.auto_reentry_worker import run_auto_reentry_once
from app.workers.binance_changelog_monitor import run_binance_changelog_monitor_once
from app.workers.daily_loss_aggregator import run_daily_loss_check_once
from app.workers.distributed_scheduler_guard import DistributedSchedulerGuard
from app.workers.daily_summary_worker import run_daily_summary_once
from app.workers.endpoint_health_monitor import run_endpoint_health_monitor_once
from app.workers.keepalive_worker import run_keepalive_once
from app.workers.reconcile_worker import run_position_reconcile_once
from app.workers.run_workers import run_symbol_sync_once, run_tp_sl_once
from app.workers.stage_trigger_worker import run_stage_trigger_once
from app.workers.self_check_worker import run_self_check_once  # 🌟 v17: silent bug 자동 차단
from app.workers.trade_anomaly_monitor import run_trade_anomaly_monitor_once  # 🌟 v20: TP 청산 silent bug 자동 차단
from app.workers.stage_calc_audit_worker import run_stage_calc_audit_once  # 🌟 v44: 단계 계산 사상 자동 검증 (= Phase 3 작은 시작!)
from app.workers.silent_bug_detector import run_silent_bug_detector_once  # 🌟 v45: 잠재 silent bug 자동 감지 (= Phase 3 worker 2!)
from app.workers.user_intent_validator import run_user_intent_validator_once  # 🌟 v46: 사장님 의도 vs 실제 검증 (= Phase 3 worker 3!)
from app.workers.edit_mode_validator import run_edit_mode_validator_once  # 🌟 v47: 「수정 모드」 결과 자동 검증 (= Phase 3 worker 4!)
from app.workers.spec_audit_worker import run_spec_audit_once  # 🌟 v48: 코드 ↔ spec 동기 검증 (= Phase 3 worker 5!)
from app.workers.auto_fix_proposer import run_auto_fix_proposer_once  # 🌟 v49: 자동 fix 제안 (= Phase 3 worker 6!)
from app.workers.memory_consolidator import run_memory_consolidator_once  # 🌟 v50: 매일 학습 + 메모리 갱신 (= Phase 3 100% 완성!)
from app.workers.mainnet_safety_worker import run_mainnet_safety_check_once  # 🌟 v51: mainnet 안전 점검 (= #23 옛 미해결!)
from app.workers.settings_sync_worker import run_settings_sync_once  # 🌟 v52: settings 일관성 (= #125 옛 미해결!)
from app.workers.setting_preservation_agent import run_setting_preservation_once  # 🌟 v54: 사장님 처음 세팅 영구 유지 (= EVAAUSDT #149 사건!)
from app.workers.telegram_retry_worker import run_telegram_retry_once  # 🌟 v56: 사장님 Telegram 실패 알림 자동 재시도!
from app.workers.reentry_alert_watcher import run_reentry_alert_watcher  # 🌟 v130: 재진입 알람 (OBV+RSI+10% 신호!)
from app.workers.pump_bb_middle_watcher import run_pump_bb_watcher  # 🌟 v131: 급등+BB중단 알람!
from app.workers.tp_miss_detector_worker import run_tp_miss_detector_once  # 🌟 v57: TP 단계 도달 + 자동 진입 X = critical 감지! (사장님 ESPORTSUSDT #182!)
from app.workers.liquidation_risk_worker import run_liquidation_risk_once  # 🚨 v58: Liquidation 사전 알림! (사장님 SYNUSDT -585 USDT 손실!)

logger = logging.getLogger(__name__)


# Redis heartbeat 키 — API process 가 폴링해서 Prometheus gauge 갱신
HEALTH_KEY_SCHEDULER_LEADER = "health:scheduler:leader"
HEALTH_TTL_SECONDS = 60


JOB_LAST_KEY = "sched:last"   # 🏢 Fix 458: 잡별 마지막 실행(시작·끝·성공/오류) — 「사무실」 화면이 읽는다. 기록 실패는 잡에 영향 없음


def _record_job(redis_client, job_name: str, rec: dict) -> None:
    try:
        import json as _json
        (redis_client or get_redis_client()).hset(JOB_LAST_KEY, job_name, _json.dumps(rec))
    except Exception:  # noqa: BLE001 — 진단 기록이 잡 실행을 막으면 안 된다
        pass


# 🏢 Fix 459 (2026-10-15 사장님 「1번 2번 진행해줘」): 사무실 화면의 「최근 24시간 오류 n/실행 m」 · 「다음 실행」
JOB_RUNS_PREFIX = "sched:runs:"     # + UTC YYYYMMDDHH, 필드 = 잡 이름, 값 = 그 시간 칸 실행 수
JOB_ERRS_PREFIX = "sched:errs:"     # 같은 칸 오류 수
JOB_COUNT_TTL = 26 * 3600
JOB_NEXT_KEY = "sched:next"         # 잡 id → 다음 실행 epoch 초(일시정지면 null)
JOB_NEXT_TTL = 600


def record_job_count(redis_client, job_name: str, ok: bool, now: float) -> None:
    """끝난 잡 1건을 시간 칸에 센다(파이프라인 한 번). 실패는 삼킨다 — 잡 실행·예외 전파에 영향 없음."""
    try:
        from datetime import datetime as _dt, timezone as _tz
        hour = _dt.fromtimestamp(now, _tz.utc).strftime("%Y%m%d%H")
        pipe = (redis_client or get_redis_client()).pipeline(transaction=False)
        keys = [JOB_RUNS_PREFIX + hour] + ([] if ok else [JOB_ERRS_PREFIX + hour])
        for k in keys:
            pipe.hincrby(k, job_name, 1)
            pipe.expire(k, JOB_COUNT_TTL)
        pipe.execute()
    except Exception:  # noqa: BLE001
        pass


def snapshot_next_runs(scheduler, redis_client) -> int:
    """스케줄러 잡별 다음 실행 시각을 Redis 에 한 번에 남긴다(API 프로세스는 스케줄러를 못 본다). 기록한 잡 수."""
    try:
        import json as _json
        m = {}
        for job in scheduler.get_jobs():
            nrt = getattr(job, "next_run_time", None)
            # 사무실 책상은 guarded_job 이름으로 찾는다 — 잡 id 가 달라도 이어지게 래퍼에 단 이름을 우선
            name = getattr(getattr(job, "func", None), "job_name", None) or job.id
            m[name] = _json.dumps(round(nrt.timestamp(), 1) if nrt else None)
        if not m:
            return 0
        pipe = (redis_client or get_redis_client()).pipeline(transaction=True)   # MULTI — 지우고 쓰는 사이 빈 해시를 읽지 않게(감사 지적)
        pipe.delete(JOB_NEXT_KEY)          # 지워진 잡이 남지 않게 통째로 바꾼다
        pipe.hset(JOB_NEXT_KEY, mapping=m)
        pipe.expire(JOB_NEXT_KEY, JOB_NEXT_TTL)
        pipe.execute()
        return len(m)
    except Exception:  # noqa: BLE001
        return 0


def _set_scheduler_health(is_leader: bool, redis_client=None) -> None:
    try:
        client = redis_client or get_redis_client()
        if is_leader:
            client.setex(HEALTH_KEY_SCHEDULER_LEADER, HEALTH_TTL_SECONDS, "1")
        else:
            client.delete(HEALTH_KEY_SCHEDULER_LEADER)
    except Exception:  # pragma: no cover
        pass


HEARTBEAT_SECONDS = 10      # Claude가 정함 — 리더 잠금 TTL 30초의 1/3 (Fix 483)


def _scheduler_heartbeat_loop(redis_client, stop=None, guard=None) -> None:
    """30초마다 Redis 에 scheduler heartbeat 갱신 — 별도 thread. Fix 420: 종료 신호(stop) 뒤엔 health 키를 되살리지 않는다.
    🩹 Fix 483: guard 가 있으면 리더 잠금도 확인·연장(사라졌으면 다시 잡음)하고, **리더일 때만** health "1" — 아니면 지운다
    (10/22 사고 때 리더가 아닌데도 health 가 「정상」이라 20시간 정지를 가렸다)."""
    import time
    while not (stop is not None and stop.is_set()):
        try:
            if guard is None or guard.refresh_leader():
                redis_client.setex(HEALTH_KEY_SCHEDULER_LEADER, HEALTH_TTL_SECONDS, "1")
            else:
                redis_client.delete(HEALTH_KEY_SCHEDULER_LEADER)
        except Exception as e:
            logger.warning("scheduler heartbeat thread 실패: %s", e)
        # Fix 483 교차 감사: 주기 = 리더 TTL(30초)이면 잡이 막힐 때 잠금이 만료돼 헛 「다시 잡음」 → TTL/3
        if stop is not None:
            stop.wait(HEARTBEAT_SECONDS)
        else:
            time.sleep(HEARTBEAT_SECONDS)


# ═══════════════════════════════════════════════════════════════════════
# ⏱ Fix 420 (2026-10-04 운영 docker events 실측): 배포 재시작마다 스케줄러 ~15초 공백.
#   PID 1 파이썬은 SIGTERM 처리기가 없어 신호를 무시 → 10초 뒤 SIGKILL(137) → 리더 잠금(TTL 30초)이 남음
#   → 새 프로세스가 「another node is leader」로 종료·재시작 5회 → 그 사이 `compose exec` 검사기도 죽음.
#   ① SIGTERM 에 내 리더 잠금만 풀고 블로킹 해제 ② 시작 때 잠금이 남아 있으면 바로 죽지 말고 잠시 기다린다.
#   잡 잠금(sched:job:*)은 그대로 둔다 — 진행 중인 실주문 잡과 새 프로세스의 이중 실행을 막는 안전장치다.
# ═══════════════════════════════════════════════════════════════════════
LEADER_WAIT_SECONDS = 45    # Claude가 정함 — 리더 잠금 TTL 30초 + 여유 (진짜 다른 리더면 계속 연장되므로 45초 뒤 기존처럼 종료)
LEADER_RETRY_SECONDS = 2    # Claude가 정함


def wait_for_leader(guard, *, monotonic=None, sleep=None) -> bool:
    import time
    monotonic = monotonic or time.monotonic
    sleep = sleep or time.sleep
    deadline = monotonic() + LEADER_WAIT_SECONDS
    while True:
        try:
            if guard.try_become_leader():
                return True
        except Exception as e:  # noqa: BLE001 — Redis 일시 오류는 재시도
            logger.warning("[scheduler] 리더 획득 시도 실패: %s", e)
        remaining = deadline - monotonic()
        if remaining <= 0:
            return False
        sleep(min(LEADER_RETRY_SECONDS, remaining))


def make_shutdown_handler(guard, redis_client, scheduler, set_health, *, spawn=None):
    """신호 처리기 + 정리 함수. 처리기는 메인 스레드 바이트코드 사이에 끼어드므로 잠금이 필요한 일(Redis 풀·
    executor 종료)을 직접 하지 않고 정리 스레드로 넘긴다 (교차 감사: 자기 교착 방지). 중복·재진입 신호는 무시."""
    import threading
    stopping = threading.Event()
    once = threading.Lock()
    done = threading.Event()

    def cleanup():
        try:
            _cleanup_steps()
        finally:
            done.set()

    def _cleanup_steps():
        try:
            guard.release_leader()                   # ① 새 프로세스가 곧바로 리더가 되게
        except Exception:  # noqa: BLE001
            pass
        try:
            set_health(False, redis_client)          # ②
        except Exception:  # noqa: BLE001
            pass
        try:
            scheduler.shutdown(wait=False)           # ③ 블로킹 해제 (진행 중 잡은 마저 끝나거나 SIGKILL)
        except Exception:  # noqa: BLE001
            pass

    cleanup.done = done     # Gemini: 메인이 끝나기 전에 정리 완료를 기다릴 수 있게 (데몬 스레드 동반 소멸 방지)

    def _spawn(fn):
        threading.Thread(target=fn, daemon=True, name="scheduler-shutdown").start()

    def handle_signal(signum=None, frame=None):
        try:
            if not once.acquire(blocking=False):
                return
            stopping.set()
            (spawn or _spawn)(cleanup)
        except Exception:  # noqa: BLE001 — 처리기는 예외를 내지 않는다
            pass

    try:   # 신호가 등록 끝~start() 진입 사이에 오면 블로킹에 들어가 버린다 → 시작 직후 한 번 더 확인 (GPT 초안)
        from apscheduler.events import EVENT_SCHEDULER_STARTED

        def _on_started(_event):
            if stopping.is_set():
                (spawn or _spawn)(lambda: scheduler.shutdown(wait=False))
        scheduler.add_listener(_on_started, EVENT_SCHEDULER_STARTED)
    except Exception:  # noqa: BLE001
        pass
    return handle_signal, stopping, cleanup


def start_scheduler() -> None:
    import threading

    # ═══════════════════════════════════════════════════════════════════
    # ⏰ Fix 337 (2026-09-03 감사): 6시간 주기 잡이 **구조적으로 굶고 있었다**.
    #
    #   job_defaults 가 없어 misfire_grace_time 이 APScheduler 기본 **1초**였다.
    #   등록~시작 사이 약 2초 지연으로 **부팅 직후 첫 실행이 매번 폐기**된다:
    #     Run time of job "(trigger: interval[6:00:00]...)" was missed by 0:00:01.95
    #   72시간 집계: interval[6:00:00] → Running **0** / missed **18**.
    #   → `chart_patterns` 가 0행 (2026-08-16 에 만든 차트분석 팀이 한 번도 실행 안 됨),
    #     `binance_changelog_monitor` 도 같이 굶음.
    #
    #   300초: 부팅 지연(수 초)과 앞 잡의 점유(guarded_job 타임아웃 ≤ 600)를 넉넉히 덮되,
    #          한참 지난 실행을 뒤늦게 몰아서 돌리지는 않는 값. coalesce=True 로
    #          밀린 여러 회를 **1회**로 합친다 (거래소 API 폭주 방지 — 8/26 IP ban 전력).
    #
    #   ⚠️ 한계: 재시작이 잦으면(오늘만 여러 번) 6시간 **타이머 자체가 매번 리셋**된다.
    #      grace 만으로는 「부팅+6시간」 문제를 못 푼다. 근본 해결은 마지막 실행 시각을
    #      Redis 에 남기고 부팅 시 「6시간 지났으면 즉시 1회」로 바꾸는 것 — 별건.
    # ═══════════════════════════════════════════════════════════════════
    scheduler = BlockingScheduler(
        timezone="Asia/Seoul",
        job_defaults={"misfire_grace_time": 300, "coalesce": True},
    )
    redis_client = get_redis_client()
    guard = DistributedSchedulerGuard(redis_client)
    if not wait_for_leader(guard):     # Fix 420: 옛 프로세스 잠금이 남은 재시작 직후엔 잠시 기다린다
        print("[scheduler] another node is leader; exiting")
        scheduler_leader_status.set(0)
        _set_scheduler_health(False, redis_client)
        return
    print("[scheduler] became leader, registering jobs")
    scheduler_leader_status.set(1)
    _set_scheduler_health(True, redis_client)

    # heartbeat thread (job 주기와 별개로 30초 보장)
    import signal
    _on_signal, _stopping, _cleanup = make_shutdown_handler(guard, redis_client, scheduler, _set_scheduler_health)
    signal.signal(signal.SIGTERM, _on_signal)      # Fix 420: PID 1 은 기본 처리기가 없다
    signal.signal(signal.SIGINT, _on_signal)

    hb_thread = threading.Thread(target=_scheduler_heartbeat_loop, args=(redis_client, _stopping, guard), daemon=True, name="scheduler-heartbeat")
    hb_thread.start()
    print("[scheduler] heartbeat thread started")

    # ═══════════════════════════════════════════════════════════════════════
    # 🚨 Fix 139 (2026-08-26): guarded_job 의 무로그 return 2개 (헌법 80)
    #
    # 사장님 "이익일때 추가 300씩 두번 진입도 하는거지?" 를 확인하려는데
    # success_pyramiding 로그가 한 줄도 없었다. 워커 자체는 등록돼 있는데도.
    #
    # 원인: 아래 두 return 이 아무 로그를 남기지 않는다.
    #   (1) refresh_leader 실패 = 이 컨테이너가 리더가 아님
    #   (2) acquire_job_lock 실패 = 이전 실행이 아직 락을 쥐고 있음
    # success_pyramiding 은 락 TTL 25s / 주기 30s 라, 한 번이라도 25초를 넘기면
    # 그 뒤로 계속 건너뛸 수 있고 「워커가 죽었는지 조용한지」 구별이 불가능하다.
    # 이 클래스의 침묵이 이번 세션에서만 4번 나왔다 (Fix 103/109/121/138).
    #
    # 매 skip 마다 로그하면 41개 job × 고빈도 = spam 이므로,
    # 「연속 skip 횟수」를 세어 처음과 20회마다만 남긴다 (지속 이상만 눈에 띄게).
    # ═══════════════════════════════════════════════════════════════════════
    _skip_streak: dict[str, int] = {}

    def _note_skip(job_name: str, why: str) -> None:
        n = _skip_streak.get(job_name, 0) + 1
        _skip_streak[job_name] = n
        if n == 1 or n % 20 == 0:
            logger.warning(
                "[scheduler] job '%s' 건너뜀 (%s) — 연속 %d회", job_name, why, n,
            )

    def guarded_job(job_name: str, ttl_seconds: int, fn):
        def _wrapped():
            if not guard.refresh_leader():
                scheduler_leader_status.set(0)
                _set_scheduler_health(False, redis_client)
                _note_skip(job_name, "리더 아님")
                return
            scheduler_leader_status.set(1)
            _set_scheduler_health(True, redis_client)  # heartbeat 갱신
            # 🙈 Fix 499 (2026-12-01 사장님 「기존로직을 삭제보다는 감출수 있게 해줘 기본 감춰주고」): 감춘 기존 로직 잡은 실행하지 않는다.
            _hide = False
            try:
                from app.services import legacy_logic as _LG
                _hide = _LG.should_skip(job_name)       # 설정 읽기 실패는 should_skip 안에서 「감춤」으로 처리된다
            except Exception:      # 모듈 자체를 못 읽는 경우만 — 이때는 평소대로 돈다
                _hide = False
            if _hide:              # 판정이 「감춤」이면 기록 성공 여부와 무관하게 반드시 건너뛴다 (Gemini 심판)
                _record_job(redis_client, job_name, {"s": round(__import__("time").time(), 1), "st": "hidden"})
                return
            if not guard.acquire_job_lock(job_name, ttl_seconds):
                _note_skip(job_name, f"락 점유 중 (ttl={ttl_seconds}s)")
                return
            _skip_streak.pop(job_name, None)      # 정상 실행 = 연속 카운터 리셋
            # 🔍 Fix 393 (2026-09-23): 이 잡이 쓴 바이낸스 가중치를 잡 이름으로 분해한다.
            #   klines 가 분당 885 까지 갔는데 「누가」인지 몰라 줄일 곳을 못 고르고 있었다.
            _tok = None
            try:
                from app.integrations.binance.client import reset_caller, set_caller
                _tok = set_caller(job_name)
            except Exception:      # 진단이 잡 실행을 막으면 안 된다
                _tok = None
            import time as _time
            _t0 = _time.time()
            _record_job(redis_client, job_name, {"s": round(_t0, 1), "st": "run"})     # 🏢 Fix 458
            _ok, _err = False, None
            try:
                fn()
                _ok = True
            except Exception as _e:
                _err = f"{type(_e).__name__}: {_e}"[:160]
                raise
            finally:
                _t1 = _time.time()
                _record_job(redis_client, job_name, {"s": round(_t0, 1), "e": round(_t1, 1),
                                                     "st": "ok" if _ok else "err", "err": _err})
                record_job_count(redis_client, job_name, _ok, _t1)     # 🏢 Fix 459
                if _tok is not None:
                    try:
                        from app.integrations.binance.client import reset_caller
                        reset_caller(_tok)
                    except Exception:
                        pass
        _wrapped.job_name = job_name       # 🏢 Fix 459: 다음 실행 스냅숏이 잡 id 대신 이 이름으로 남긴다
        return _wrapped

    scheduler.add_job(guarded_job("listenkey_keepalive", 120, lambda: run_keepalive_once(decrypt_text)), trigger=IntervalTrigger(minutes=30), id="listenkey_keepalive", replace_existing=True, max_instances=1, coalesce=True)
    # 🌟 2026-06-09 v17 (사장님 헌법 6+7번): Self-Check Worker = 매 1시간 자기 검증
    # = silent bug 자동 차단 (= reserved 계산 일치, stage_plans 무결성, DB ↔ 거래소)
    # = 사장님 자본 보호 자동화 (= 사람 의존 X)
    scheduler.add_job(guarded_job("self_check", 300, run_self_check_once), trigger=IntervalTrigger(hours=1), id="self_check", replace_existing=True, max_instances=1, coalesce=True)
    # 🌟 2026-06-10 v20 사장님 critical (= TP 청산 silent bug 영구 차단):
    # 사장님 사상: "왜 이런 일이 일어나면 안 되는 부분이잖아" (VELVETUSDT TP1 전량 청산)
    # = TP 청산 직후 = tp_sl_orchestrator 가 TP_EXECUTION_AUDIT RiskEvent 자동 기록
    # = 이 worker = 매 5분 분석 + CRITICAL = 즉시 Telegram (1h dedup)
    # = 사장님 자본 보호 = silent bug 즉시 감지
    scheduler.add_job(guarded_job("trade_anomaly_monitor", 60, run_trade_anomaly_monitor_once), trigger=IntervalTrigger(minutes=5), id="trade_anomaly_monitor", replace_existing=True, max_instances=1, coalesce=True)
    # 🌟 2026-06-11 v44 Phase 3 작은 시작: 단계 계산 사상 자동 검증 (= 사장님 추천!)
    # 사장님 spec: docs/spec/stage_calculation_spec_2026-06-11.md
    # = 매 5분 = 모든 활성 strategy 단계 계산 = 사장님 사상 검증
    # = SHORT 오름차순 / LONG 내림차순 검증
    # = 위배 시 = RiskEvent CRITICAL + Telegram 즉시!
    scheduler.add_job(guarded_job("stage_calc_audit", 60, run_stage_calc_audit_once), trigger=IntervalTrigger(minutes=5), id="stage_calc_audit", replace_existing=True, max_instances=1, coalesce=True)
    # 🌟 2026-06-11 v45 Phase 3 worker 2: silent_bug_detector (= 사장님 추천!)
    # = 매 1분 = NULL field + Position 불일치 등 = 자동 감지!
    # = 30분 dedup + Telegram 즉시 알림!
    scheduler.add_job(guarded_job("silent_bug_detector", 50, run_silent_bug_detector_once), trigger=IntervalTrigger(minutes=1), id="silent_bug_detector", replace_existing=True, max_instances=1, coalesce=True)
    # 👥 다계정 3b (2026-12-09): 부모가 끝난 복제 자식을 그 계정 키로 따라 닫음 — 자식이 없으면 조회 1번뿐
    def _copy_mirror_job():
        from app.services.copy_orders import run_mirror_close_once
        return run_mirror_close_once()
    scheduler.add_job(guarded_job("copy_mirror_close", 50, _copy_mirror_job), trigger=IntervalTrigger(minutes=1), id="copy_mirror_close", replace_existing=True, max_instances=1, coalesce=True)
    # 👥 Fix 542: 진입 3분 뒤 서브계정을 거래소와 대조해 알림(읽기만) — 따라 닫기를 늦추지 않게 별도 잡
    def _copy_verify():
        from app.services.copy_verify import run_verify_once
        return run_verify_once()
    scheduler.add_job(guarded_job("copy_verify", 55, _copy_verify), trigger=IntervalTrigger(minutes=1), id="copy_verify", replace_existing=True, max_instances=1, coalesce=True)
    # 👥 Fix 542: 매일 KST 08:30 서브계정 점검 — 모의 주문(체결 안 됨)·잔액. 문제 있을 때만 알림
    def _copy_daily_check():
        from app.services.copy_verify import run_daily_check_once
        return run_daily_check_once()
    scheduler.add_job(guarded_job("copy_daily_check", 120, _copy_daily_check), trigger=CronTrigger(hour=8, minute=30, timezone="Asia/Seoul"), id="copy_daily_check", replace_existing=True, max_instances=1, coalesce=True, misfire_grace_time=1800)
    # 🌟 2026-06-11 v46 Phase 3 worker 3: user_intent_validator (= 사장님 옵션 vs 실제 적용 검증!)
    scheduler.add_job(guarded_job("user_intent_validator", 60, run_user_intent_validator_once), trigger=IntervalTrigger(minutes=5), id="user_intent_validator", replace_existing=True, max_instances=1, coalesce=True)
    # 🌟 2026-06-11 v47 Phase 3 worker 4: edit_mode_validator (= 「수정 모드」 누적 사상 자동 검증!)
    scheduler.add_job(guarded_job("edit_mode_validator", 60, run_edit_mode_validator_once), trigger=IntervalTrigger(minutes=5), id="edit_mode_validator", replace_existing=True, max_instances=1, coalesce=True)
    # 🌟 2026-06-11 v48 Phase 3 worker 5: spec_audit_worker (= 코드 ↔ spec 정적 분석!)
    scheduler.add_job(guarded_job("spec_audit", 300, run_spec_audit_once), trigger=IntervalTrigger(hours=1), id="spec_audit", replace_existing=True, max_instances=1, coalesce=True)
    # 🌟 2026-06-11 v49 Phase 3 worker 6: auto_fix_proposer (= 자동 fix 제안!)
    scheduler.add_job(guarded_job("auto_fix_proposer", 60, run_auto_fix_proposer_once), trigger=IntervalTrigger(minutes=5), id="auto_fix_proposer", replace_existing=True, max_instances=1, coalesce=True)
    # 🌟 2026-06-11 v50 Phase 3 worker 7 (= 100% 완성!): memory_consolidator (매일 KST 03:00! = UTC 18:00 — 트리거는 컨테이너 UTC)
    scheduler.add_job(guarded_job("memory_consolidator", 600, run_memory_consolidator_once), trigger=CronTrigger(hour=18, minute=0), id="memory_consolidator", replace_existing=True, max_instances=1, coalesce=True)
    # 🌟 2026-06-11 v51 신: mainnet_safety_worker (= #23 옛 미해결 = mainnet 진입 직전 점검!)
    scheduler.add_job(guarded_job("mainnet_safety", 300, run_mainnet_safety_check_once), trigger=IntervalTrigger(hours=1), id="mainnet_safety", replace_existing=True, max_instances=1, coalesce=True)
    # 🌟 2026-06-11 v52 신: settings_sync_worker (= #125 옛 미해결!)
    scheduler.add_job(guarded_job("settings_sync", 300, run_settings_sync_once), trigger=IntervalTrigger(hours=1), id="settings_sync", replace_existing=True, max_instances=1, coalesce=True)
    # 🌟 2026-06-15 v54 신: setting_preservation_agent (= 사장님 EVAAUSDT #149 자동 진입 미발동 사건!)
    # 사장님 사상: '수정모드 + 포지션추가 + 증거금추가 = 중간 진행 시 = 처음 세팅과 문제 X!'
    scheduler.add_job(guarded_job("setting_preservation", 120, run_setting_preservation_once), trigger=IntervalTrigger(minutes=3), id="setting_preservation", replace_existing=True, max_instances=1, coalesce=True)
    # 🌟 2026-06-16 v56 신: telegram_retry_worker (= 사장님 Telegram 실패 알림 자동 재시도!)
    # 사장님 critical: '[send_error] HTTPSConnectionPool' = Telegram 일시 끊김 = 사장님 알림 X!
    scheduler.add_job(guarded_job("telegram_retry", 120, run_telegram_retry_once), trigger=IntervalTrigger(minutes=5), id="telegram_retry", replace_existing=True, max_instances=1, coalesce=True)
    # 🌟 2026-06-18 v57 신: tp_miss_detector_worker (= 사장님 ESPORTSUSDT #182 TP2/TP3 누락 사건!)
    # 사장님: '결과 좋은 게 문제가 아니야! 실제 수익은 더 많았어야!'
    scheduler.add_job(guarded_job("tp_miss_detector", 90, run_tp_miss_detector_once), trigger=IntervalTrigger(minutes=2), id="tp_miss_detector", replace_existing=True, max_instances=1, coalesce=True)
    # 🚨 2026-06-19 v58 신: liquidation_risk_worker (= 사장님 SYNUSDT Liquidation -585 USDT 손실!)
    # 사장님: SL -100% = Liquidation 보다 먼저 발동 X = 사장님 자본 손실!
    # 신: ROI -70% 도달 시 = 즉시 critical 알림!
    scheduler.add_job(guarded_job("liquidation_risk", 50, run_liquidation_risk_once), trigger=IntervalTrigger(minutes=1), id="liquidation_risk", replace_existing=True, max_instances=1, coalesce=True)
    # 🌟 2026-08-06 v130 신: reentry_alert_watcher (= 사장님 요구 = OBV+RSI+10% 신호 알림!)
    # 강제 종료된 심볼 = 4H OBV/RSI 반전 + 10% 이동 시 = 알람!
    # 사장님이 = 알람 선택 = 신 전략 즉시 생성!
    def _reentry_alert_wrap():
        from app.core.database import SessionLocal
        from app.core.crypto import decrypt_text as _dec
        with SessionLocal() as _db:
            run_reentry_alert_watcher(_db, _dec)
    # 사장님 (2026-08-21): 매 5분 → 매 2분! (빠른 시장 = 실시간 감지!)
    scheduler.add_job(guarded_job("reentry_alert", 100, _reentry_alert_wrap), trigger=IntervalTrigger(minutes=2), id="reentry_alert", replace_existing=True, max_instances=1, coalesce=True)
    # 🌟 2026-08-09 v131 신: pump_bb_middle_watcher (= 사장님 요구!)
    # 급등 top 50 종목 = 4H 최고점 = BB중단(20MA!) ±5% 근접 = 알람!
    # 10분마다 실행 (자원 절약!)
    def _pump_bb_wrap():
        from app.core.database import SessionLocal
        from app.core.crypto import decrypt_text as _dec
        with SessionLocal() as _db:
            run_pump_bb_watcher(_db, _dec)
    scheduler.add_job(guarded_job("pump_bb_watcher", 540, _pump_bb_wrap), trigger=IntervalTrigger(minutes=10), id="pump_bb_watcher", replace_existing=True, max_instances=1, coalesce=True)
    # 🌟 2026-08-11 v132 신: Strategy Suggestion Team!
    # 사장님 요구: 매일 자동 예측 → 전략 draft 제안 → 사장님 결정!
    # 06:30 UTC = 매일 예측! (Team Lead 통해 EventBus로!)
    def _suggestion_daily_predict():
        from app.core.database import SessionLocal
        from app.core.crypto import decrypt_text as _dec
        from app.agents.strategy_suggestion_team.team_lead import StrategySuggestionTeamLead
        with SessionLocal() as _db:
            StrategySuggestionTeamLead().run_daily_prediction(_db, _dec)
    scheduler.add_job(
        guarded_job("suggestion_daily_predict", 1800, _suggestion_daily_predict),
        trigger=CronTrigger(hour=6, minute=30),
        id="suggestion_daily_predict",
        replace_existing=True, max_instances=1, coalesce=True,
    )
    # 매 1시간 = 자동 삭제 (24h 미실행!)
    def _suggestion_cleanup():
        from app.core.database import SessionLocal
        from app.agents.strategy_suggestion_team.team_lead import StrategySuggestionTeamLead
        with SessionLocal() as _db:
            StrategySuggestionTeamLead().run_hourly_cleanup(_db)
    scheduler.add_job(
        guarded_job("suggestion_cleanup", 300, _suggestion_cleanup),
        trigger=IntervalTrigger(hours=1),
        id="suggestion_cleanup",
        replace_existing=True, max_instances=1, coalesce=True,
    )
    # 매일 07:00 = 자동 실행 배치! (사장님 옵션 ON 시!)
    def _suggestion_auto_execute():
        from app.core.database import SessionLocal
        from app.agents.strategy_suggestion_team.team_lead import StrategySuggestionTeamLead
        with SessionLocal() as _db:
            StrategySuggestionTeamLead().run_auto_execute(_db)
    scheduler.add_job(
        guarded_job("suggestion_auto_execute", 600, _suggestion_auto_execute),
        trigger=CronTrigger(hour=7, minute=0),
        id="suggestion_auto_execute",
        replace_existing=True, max_instances=1, coalesce=True,
    )
    # 🌅 매일 아침 브리핑! (KST 07:30 = UTC 22:30 = 사장님 요구!)
    # 사장님: "학습한 내용을 매일 아침에 간략하게 요점정리해서 브리핑해줘"
    def _daily_briefing():
        from app.core.database import SessionLocal
        from app.agents.strategy_suggestion_team.team_lead import StrategySuggestionTeamLead
        with SessionLocal() as _db:
            StrategySuggestionTeamLead().run_daily_briefing(_db)
    scheduler.add_job(
        guarded_job("daily_briefing", 300, _daily_briefing),
        trigger=CronTrigger(hour=22, minute=30),  # KST 07:30 = UTC 22:30
        id="daily_briefing",
        replace_existing=True, max_instances=1, coalesce=True,
    )
    # 🎓 v134 신 (2026-08-13 사장님!): 모든 거래 자동 학습!
    # 활성 전략 = on_entry/snapshot, STOPPED = on_exit + insights!
    def _learning_sync():
        from app.workers.learning_sync_worker import run_learning_sync
        run_learning_sync()
    scheduler.add_job(
        guarded_job("learning_sync", 240, _learning_sync),
        trigger=IntervalTrigger(minutes=5),
        id="learning_sync",
        replace_existing=True, max_instances=1, coalesce=True,
    )
    # 📉 Fix 371b (2026-09-14 사장님 「손실이 발행하는 원일을 학습해서 수정할수 있게 기록」): 손실 거래 원인 태깅 + 30일 보고서.
    #   주문 없음 — trade_learning_records.insights["loss_causes"] 와 system_settings.loss_cause_report_last 만 쓴다.
    def _loss_cause():
        from app.workers.loss_cause_worker import run_loss_cause_once
        run_loss_cause_once()
    scheduler.add_job(
        guarded_job("loss_cause", 600, _loss_cause),
        trigger=IntervalTrigger(minutes=60),
        id="loss_cause",
        replace_existing=True, max_instances=1, coalesce=True,
    )
    # 📐 Fix 372 (2026-09-15 사장님 「빠른 진입과 늦은 진입 그리고 잘못된 포지션」): 진입 4시간 뒤 5분봉으로 타이밍 채점 (가상·실거래). 주문 없음.
    def _chart_timing():
        from app.workers.chart_timing_worker import run_chart_timing_once
        run_chart_timing_once(decrypt_text)
    scheduler.add_job(
        guarded_job("chart_timing", 900, _chart_timing),
        trigger=IntervalTrigger(minutes=30),
        id="chart_timing",
        replace_existing=True, max_instances=1, coalesce=True,
    )
    # 🎓 v135 (2026-08-13 사장님!): 예측 outcome 학습!
    # 예측된 카드 = 실제 시장 변동 학습 → 심볼별 성공률!
    def _prediction_outcome():
        from app.workers.prediction_outcome_worker import run_prediction_outcome
        run_prediction_outcome()
    scheduler.add_job(
        guarded_job("prediction_outcome", 900, _prediction_outcome),
        trigger=IntervalTrigger(hours=1),
        id="prediction_outcome",
        replace_existing=True, max_instances=1, coalesce=True,
    )
    # 🔬 v136 (2026-08-13 사장님!): 시장 관찰!
    # 매 4시간 = 상위 100 심볼 snapshot / 매 1시간 = 관찰 update!
    def _market_obs_snapshot():
        from app.workers.market_observation_worker import run_market_observation_snapshot
        run_market_observation_snapshot()
    scheduler.add_job(
        guarded_job("market_obs_snapshot", 600, _market_obs_snapshot),
        trigger=IntervalTrigger(hours=4),
        id="market_obs_snapshot",
        replace_existing=True, max_instances=1, coalesce=True,
    )
    def _market_obs_update():
        from app.workers.market_observation_worker import run_market_observation_update
        run_market_observation_update()
    scheduler.add_job(
        guarded_job("market_obs_update", 300, _market_obs_update),
        trigger=IntervalTrigger(hours=1),
        id="market_obs_update",
        replace_existing=True, max_instances=1, coalesce=True,
    )
    # 🎓 v136 (2026-08-13 사장님!): Learning Team cycle!
    # 매 4시간 = 메모리 → 분석 → 학습!
    def _learning_team_cycle():
        from app.core.database import SessionLocal
        from app.agents.learning_team.team_lead import LearningTeamLead
        with SessionLocal() as _db:
            LearningTeamLead().run_learning_cycle(_db, days=30)
    scheduler.add_job(
        guarded_job("learning_team_cycle", 600, _learning_team_cycle),
        trigger=IntervalTrigger(hours=4),
        id="learning_team_cycle",
        replace_existing=True, max_instances=1, coalesce=True,
    )
    # ⛔ v224 통합 (2026-08-23 사장님!): auto_bb_breakdown = unified_15m_entry로 대체!
    # 사장님 verbatim: "지금까지 모든 자동매매는 오늘 15분 차트 급등과 급락한 심볼만
    #                  자동매매를 하는걸로 통합해서 운영할수 있게 하나도 통합정리해줘"
    # → 진입 소스는 unified_15m_entry 하나만! (아래 참조!)
    # 롤백 원할 시 = 아래 주석 해제 + unified_entry_enabled=0 세팅!
    # def _auto_bb_breakdown():
    #     from app.workers.auto_bb_breakdown_worker import run_auto_bb_breakdown
    #     run_auto_bb_breakdown()
    # scheduler.add_job(
    #     guarded_job("auto_bb_breakdown", 900, _auto_bb_breakdown),
    #     trigger=IntervalTrigger(hours=1),
    #     id="auto_bb_breakdown",
    #     replace_existing=True, max_instances=1, coalesce=True,
    # )
    # 🎓 v187 (2026-08-20 사장님!): 성공/실패 패턴 학습!
    # "성공과 실패에서 포지션 진입해야 할곳을 분석해서 학습해줘!"
    def _pattern_learning():
        from app.workers.pattern_learning_worker import run_pattern_learning
        run_pattern_learning()
    scheduler.add_job(
        guarded_job("pattern_learning", 300, _pattern_learning),
        trigger=IntervalTrigger(hours=1),
        id="pattern_learning",
        replace_existing=True, max_instances=1, coalesce=True,
    )
    # 🎯 v199 (2026-08-21 사장님!): 실시간 watchlist!
    # "급등후 급락 / 급락후 급등 / 급등 종목 실시간 모니터링!"
    def _realtime_watchlist():
        from app.workers.realtime_watchlist_worker import run_realtime_watchlist
        run_realtime_watchlist()
    scheduler.add_job(
        guarded_job("realtime_watchlist", 600, _realtime_watchlist),
        trigger=IntervalTrigger(minutes=15),  # 매 15분!
        id="realtime_watchlist",
        replace_existing=True, max_instances=1, coalesce=True,
    )
    # 🎯 사장님 사상 (2026-08-21): 실시간 재진입! 매 1분!
    # "포지션 실패한 심볼은 실시간 모니터링에 넣어서 짧은 시간 계속 모니터링!"
    # "익절도 마찬가지 = 상승시 다시 진입 + 하락시 -5% 청산!"
    # = Redis mark_price 조회 = API 부담 X!
    # 사장님 최종: 매 1분! (매우 짧게!)
    def _realtime_reentry():
        from app.workers.realtime_reentry_worker import run_realtime_reentry
        run_realtime_reentry()
    scheduler.add_job(
        guarded_job("realtime_reentry", 25, _realtime_reentry),  # lock TTL 25s (매 30초 실행!)
        trigger=IntervalTrigger(seconds=30),  # 사장님 (2026-08-21): 매 1분 → 매 30초 (빠른 시장!)
        id="realtime_reentry",
        replace_existing=True, max_instances=1, coalesce=True,
    )
    # 🎯 v218 (2026-08-22 사장님 verbatim!): 성공 피라미딩! 매 30초!
    # 사장님: "익절 시작하고 우리 로직으로 강력한 포지션 = 초기 시작금액으로 즉시 진입!
    #         다시 하락하면 -5% 우리 로직에 맞게 청산!"
    # = 활성 익절중 심볼 = 지속 신호 시 = 원 자본 신 strategy 추가!
    def _success_pyramiding():
        from app.workers.success_pyramiding_worker import run_success_pyramiding
        run_success_pyramiding()
    scheduler.add_job(
        guarded_job("success_pyramiding", 25, _success_pyramiding),
        trigger=IntervalTrigger(seconds=30),
        id="success_pyramiding",
        replace_existing=True, max_instances=1, coalesce=True,
    )
    # ⛔ v224 통합 (2026-08-23 사장님!): pending_hc_fast = unified_15m_entry로 대체!
    # 사장님 통합 요구 = 15m 급등/급락 유일 진입! (PENDING_HC 85%+ 소스는 병합됨.)
    # 롤백 시 = 아래 주석 해제 + unified_entry_enabled=0!
    # def _pending_hc_fast():
    #     from app.workers.pending_hc_fast_worker import run_pending_hc_fast
    #     run_pending_hc_fast()
    # scheduler.add_job(
    #     guarded_job("pending_hc_fast", 90, _pending_hc_fast),
    #     trigger=IntervalTrigger(minutes=2),
    #     id="pending_hc_fast",
    #     replace_existing=True, max_instances=1, coalesce=True,
    # )
    # ⛔ v224 통합 (2026-08-23 사장님!): pump_top_detector + auto_short_at_top = unified_15m_entry로 대체!
    # 사장님 verbatim (2026-08-23): "지금까지 모든 자동매매는 오늘 15분 차트 급등과 급락한 심볼만
    #                                자동매매를 하는걸로 통합해서 운영할수 있게 하나도 통합정리해줘"
    # v223 = 15m score + 1h/4h 역방향 검사가 unified_15m_entry 내부에서 실행됨.
    # PumpTopDetector.check_v223_15m_primary()는 여전히 unified 워커 안에서 호출됨.
    # 롤백 시 = 아래 주석 해제 + unified_entry_enabled=0!
    # def _pump_top_detector():
    #     from app.workers.pump_top_detector_worker import run_pump_top_detector
    #     run_pump_top_detector()
    # scheduler.add_job(
    #     guarded_job("pump_top_detector", 240, _pump_top_detector),
    #     trigger=IntervalTrigger(minutes=5),
    #     id="pump_top_detector",
    #     replace_existing=True, max_instances=1, coalesce=True,
    # )
    # def _auto_short_at_top():
    #     from app.workers.auto_short_at_top_worker import run_auto_short_at_top
    #     run_auto_short_at_top()
    # scheduler.add_job(
    #     guarded_job("auto_short_at_top", 25, _auto_short_at_top),
    #     trigger=IntervalTrigger(seconds=30),
    #     id="auto_short_at_top",
    #     replace_existing=True, max_instances=1, coalesce=True,
    # )
    # 🟢 LONG 저점 대칭 워커 (2026-08-24): v219 SHORT 정점 대칭 = LONG 저점 감지 + 자동 진입!
    # long_bottom_detector = 매 5분 = 저점 후보 감지 → Redis sajangnim:bottom_long:* 알람.
    # auto_long_at_bottom = 매 30초 = 24h ticker 스캔 → 조건 충족 시 LONG 자동 진입 + SL -5%.
    # daily_limit / _count_used_slots = auto_bb_breakdown 통합 counter 공유 (단일 진실!).
    # API (long_bottom_alerts / active_longs / monitoring_symbols_long / reentry_watch_long) +
    # UI (v219-monitoring-symbols-long / v219-reentry-watch-long / unified-15m-badge-long) 이미 준비 완료!
    def _long_bottom_detector():
        from app.workers.long_bottom_detector_worker import run_long_bottom_detector
        run_long_bottom_detector()
    # 🚨 Fix 219 (2026-08-30): pump_top_detector(:652) 와 **같은 분에 발화하지 않게** 민다.
    #   둘 다 5분 주기라 프로세스 시작 시각 기준으로 항상 같은 분에 함께 돌았다.
    #   Fix 217 로 감시 대상이 50 → 최대 100 심볼이 되면서 그 분의 weight 가
    #   심볼당 7(pump_top) + 6(long_bottom) 로 겹쳐 몰린다.
    #   150초 오프셋만 주면 피크가 그대로 반으로 갈라진다 — 동작 변화 0, 비용 0.
    #   ⚠️ 이 프로젝트는 2026-08-26 IP ban(418) 이력이 있다. 피크를 낮추는 게 최우선이다.
    scheduler.add_job(
        guarded_job("long_bottom_detector", 240, _long_bottom_detector),
        trigger=IntervalTrigger(
            minutes=5,
            start_date=datetime.now(timezone.utc) + timedelta(seconds=150),
        ),
        id="long_bottom_detector",
        replace_existing=True, max_instances=1, coalesce=True,
    )
    def _auto_long_at_bottom():
        from app.workers.auto_long_at_bottom_worker import run_auto_long_at_bottom
        run_auto_long_at_bottom()
    scheduler.add_job(
        guarded_job("auto_long_at_bottom", 25, _auto_long_at_bottom),
        trigger=IntervalTrigger(seconds=30),
        id="auto_long_at_bottom",
        replace_existing=True, max_instances=1, coalesce=True,
    )
    # 🚨 v220 (2026-08-22 사장님 verbatim!): 자동 증거금 추가!
    # 사장님: "2단계 진입후 손실 30% 넘어가면 초기금액으로 증거금 추가
    #         3단계 진입전에 청산가를 높이고 심볼차트가 하락이 시작하면 3단계 진입
    #         최종청산가는 -80% 손실일때 청산"
    # 매 15초 = ROI < -30% 감지 → add_position_margin 자동 호출!
    # → 이 워커 = 증거금 추가만! 3단계 진입 = stage_trigger / -80% SL = evaluate_stop_loss.
    # Fix 51 (2026-08-24 사장님 감사 지적!): _auto_add_margin 중복 정리 완료 =
    #   원래 아래(orchestra_health 뒤)에 100% 동일한 두 번째 def+add_job 이 있었음
    #   (같은 함수명 + 같은 import + 같은 lock 이름 + 같은 job id + 같은 trigger).
    #   APScheduler replace_existing=True 로 뒤엣것이 앞엣것을 대체 = 실행은 1회였으나
    #   헌법 6번(단일 진실) + 헌법 63번(같은 이름 함수 재정의 금지) 위배 → 두 번째 블록 완전 제거.
    # ═══════════════════════════════════════════════════════════════════
    # ⛔ Fix 340 (2026-09-04 사장님 지시): 자동 증거금 주입 **폐지**.
    #
    #   사장님: "증거금 주입은 필요없는 기능이야. 지금 포지션 진입후 손실이면
    #            10usdt 남기고 부분손절입니다. 그런데 왜 증거금 주입이 필요한가
    #            이기능은 삭제해줘"
    #
    #   🚨 두 사양이 **정면 충돌**한다:
    #     · v220(08-22) 자동 증거금: ROI < -30% 이면 300 USDT 를 더 넣어 청산가를 민다
    #                                = 손실 포지션에 돈을 더 넣고 **버틴다**
    #     · 현행(Fix 304~326) 부분손절: 손실이면 10 USDT 만 남기고 청산 → 다음 단계
    #                                = 손실 포지션을 **줄이고** 좋은 자리에 다시 진입
    #     같은 포지션에 둘 다 걸리면 손절해야 할 것에 300 을 얹고 -80% 까지 끌고 간다.
    #     v220 은 부분손절 사양이 확정되기 **전**에 만들어진 것이라 지금은 사상 위배다.
    #
    #   ⚠️ **수동 증거금 추가는 그대로 남긴다** — 사장님이 직접 넣으시는 것은
    #      사장님 판단이다 (`POST /strategies/{id}/add-margin` → lifecycle.py:60).
    #      단계 진입 시 stage_plan.additional_margin_usdt 도 그대로다.
    #
    #   되돌리려면 이 블록의 주석을 풀면 된다 (git revert 로도 가능).
    # ═══════════════════════════════════════════════════════════════════
    # def _auto_add_margin():
    #     from app.workers.auto_add_margin_worker import run_auto_add_margin
    #     run_auto_add_margin()
    # scheduler.add_job(
    #     guarded_job("auto_add_margin", 12, _auto_add_margin),
    #     trigger=IntervalTrigger(seconds=15),
    #     id="auto_add_margin",
    #     replace_existing=True, max_instances=1, coalesce=True,
    # )
    # 🎼 v206 Phase 4 (2026-08-21 사장님!): 오케스트라 자동 진단 + 자동 fix!
    # "우리 에이전트 팀이 많은데 왜 이런 문제가?
    #  오케스트라 지휘자가 각각의 에이전트팀을 컨트롤!"
    def _orchestra_health():
        from app.workers.orchestra_health_worker import run_orchestra_health
        run_orchestra_health()
    scheduler.add_job(
        guarded_job("orchestra_health", 240, _orchestra_health),
        trigger=IntervalTrigger(minutes=5),  # 매 5분!
        id="orchestra_health",
        replace_existing=True, max_instances=1, coalesce=True,
    )
    # Fix 58 (2026-08-24): 마틴게일 gate 감시! 매 5분!
    # 사장님 사상: 자동 진입 후 → 마틴게일 gate (RSI/OBV/MACD/BB) 정상 동작 검증!
    # gate 오작동 (신호 없이 2단계 진입 or 신호 있어도 진입 X) = 즉시 알림!
    def _martingale_gate_validator():
        from app.workers.martingale_gate_validator_worker import run_martingale_gate_validator
        run_martingale_gate_validator()
    scheduler.add_job(
        guarded_job("martingale_gate_validator", 240, _martingale_gate_validator),
        trigger=IntervalTrigger(minutes=5),
        id="martingale_gate_validator",
        replace_existing=True, max_instances=1, coalesce=True,
    )
    # Fix 64 (2026-08-25): 실패 패턴 분석 (사장님 verbatim!)
    # 실패 데이터 스캔 → 공통 패턴 (심볼/시간대/지표) 추출 → 인사이트 생성!
    # 주기: 30분 (실패 데이터 = 자주 스캔 불필요!)
    def _failure_pattern_analyzer():
        from app.workers.failure_pattern_analyzer_worker import run_failure_pattern_analyzer
        run_failure_pattern_analyzer()
    scheduler.add_job(
        guarded_job("failure_pattern_analyzer", 1800, _failure_pattern_analyzer),
        trigger=IntervalTrigger(minutes=30),
        id="failure_pattern_analyzer",
        replace_existing=True, max_instances=1, coalesce=True,
    )
    # (Fix 51: _auto_add_margin 중복 블록 = 위 v220 블록으로 통합됨! 2026-08-24.)
    # (v219 pump_top_detector + auto_short_at_top = 위에 이미 등록됨! 중복 제거 2026-08-22.)
    # 🌟 v224 (2026-08-23 사장님 통합 요구!): 15m 급등/급락 = 유일한 진입!
    # 사장님 verbatim: "지금까지 모든 자동매매는 오늘 15분 차트 급등과 급락한 심볼만
    #                  자동매매를 하는걸로 통합해서 운영할수 있게 하나도 통합정리해줘"
    # 매 30초 = 상위 심볼 15m 급등/급락 감지 → v223 지표 확인 → 자동 진입!
    # SystemSetting "unified_entry_enabled" = 1 시만 실 진입!
    def _unified_15m_entry():
        from app.workers.unified_15m_entry_worker import run_unified_15m_entry
        run_unified_15m_entry()
    scheduler.add_job(
        guarded_job("unified_15m_entry", 25, _unified_15m_entry),
        trigger=IntervalTrigger(seconds=30),
        id="unified_15m_entry",
        replace_existing=True, max_instances=1, coalesce=True,
    )
    # 📊 v152 (2026-08-16 사장님!): Chart Pattern Learning Team!
    # 매 6시간 = 1달 4H 캔들 → 패턴 감지 → 저장 + outcome tracking!
    def _chart_pattern_scan():
        from app.core.database import SessionLocal
        from app.core.crypto import decrypt_text as _dec
        from app.agents.chart_pattern_learning_team.team_lead import ChartPatternLearningTeamLead
        with SessionLocal() as _db:
            ChartPatternLearningTeamLead().run_full_scan(_db, _dec, top_n=100)
    scheduler.add_job(
        guarded_job("chart_pattern_scan", 1800, _chart_pattern_scan),
        trigger=IntervalTrigger(hours=6),
        id="chart_pattern_scan",
        replace_existing=True, max_instances=1, coalesce=True,
    )
    # 📚 Fix 353 (2026-09-05 사장님): 「상승 50위·하락 50위 차트를 매일 나눠서 학습」
    #   스냅샷 = UTC 00:05·12:05 에 깨어나 설정(chart_learning_snapshot_hours, 기본 "0") 시각만 저장.
    #   라벨링 = 매시간 :20, 스냅샷 36h 지난 행에 결과 봉 144개를 붙인다. 둘 다 chart_learning_enabled 로 끈다.
    def _chart_learning_snapshot():
        from app.workers.chart_learning_worker import run_chart_learning_snapshot_once
        run_chart_learning_snapshot_once(decrypt_text)
    scheduler.add_job(
        guarded_job("chart_learning_snapshot", 1500, _chart_learning_snapshot),
        trigger=CronTrigger(hour="0,12", minute=5),
        id="chart_learning_snapshot",
        replace_existing=True, max_instances=1, coalesce=True,
    )

    def _chart_learning_outcome():
        from app.workers.chart_learning_worker import run_chart_learning_outcome_once
        run_chart_learning_outcome_once(decrypt_text)
    scheduler.add_job(
        guarded_job("chart_learning_outcome", 3000, _chart_learning_outcome),
        trigger=CronTrigger(minute=20),
        id="chart_learning_outcome",
        replace_existing=True, max_instances=1, coalesce=True,
    )
    # 🧪 Fix 361 (2026-09-08 사장님): "가상으로 포지션 진입해서 성공과 실패를 기록저장 학습해서
    #   다시 실시간 운영시작 하면 그때 적용할 수 있게 학습해줘" — 실시간 자동 진입은 꺼둔 채 15분마다
    #   (봉 마감 직후) 감시 대상을 읽기만 해서 가상 진입·관리·기록하고, 사이클 끝에 학습 일지 백필도 이어간다.
    #   paper_trading_enabled 로 끈다. 주문 0건 — get_24hr_ticker/get_klines 읽기만.
    def _paper_trading():
        from app.workers.paper_trading_worker import run_paper_trading_once
        run_paper_trading_once(decrypt_text)
    scheduler.add_job(
        guarded_job("paper_trading", 800, _paper_trading),
        trigger=CronTrigger(minute="1,16,31,46"),
        id="paper_trading",
        replace_existing=True, max_instances=1, coalesce=True,
    )
    # 2026-05-09 (rate limit 178건 사후): 1m → 2m 주기 변경. bulk fetch 최적화와 함께
    # API 호출 부담 ~80% 감소 (5 strategy × 60/m × 1 호출 = 300/h → 1 × 30/h = 30/h).
    # main loop 가 1 호출로 모든 active strategy 의 positionRisk 한 번에 가져옴.
    scheduler.add_job(guarded_job("position_reconcile", 110, lambda: run_position_reconcile_once(decrypt_text)), trigger=IntervalTrigger(minutes=2), id="position_reconcile", replace_existing=True, max_instances=1, coalesce=True)
    # 2026-05-06 fix: lock TTL 20s + Interval 10s 였는데 lock 이 다음 사이클까지 살아있어
    # 실제로는 20s 마다 1번만 실행 (½ 빈도). #103 trailing 자동 발동 지연 원인 추정.
    # lock TTL 8s 로 변경 → Interval 10s 보다 짧아 매 사이클 정상 실행.
    # run_tp_sl_once 자체는 보통 1~5s 소요 (active strategy 수 따라), 8s 충분.
    # 🌟 v171 (2026-08-17): API Ban 재발 방지! interval 10s → 15s (33% 감소!)
    # 사장님 8/17 21:50 UTC = API Ban -1003 여러 번 발생! 근본 = 너무 많은 호출!
    scheduler.add_job(guarded_job("tp_sl", 12, run_tp_sl_once), trigger=IntervalTrigger(seconds=15), id="tp_sl", replace_existing=True, max_instances=1, coalesce=True)
    scheduler.add_job(guarded_job("symbol_sync_daily", 3600, run_symbol_sync_once), trigger=CronTrigger(hour=3, minute=0), id="symbol_sync_daily", replace_existing=True, max_instances=1, coalesce=True)
    # 재진입 자동화 — 매 60초 (v171: 30s → 60s 감소! auto_reentry는 실시간 필요 X)
    scheduler.add_job(guarded_job("auto_reentry", 50, lambda: run_auto_reentry_once(decrypt_text)), trigger=IntervalTrigger(seconds=60), id="auto_reentry", replace_existing=True, max_instances=1, coalesce=True)
    # Stage 2~N 자동 진입 트리거 감시 — 매 15초 (v171: 10s → 15s 감소!)
    scheduler.add_job(guarded_job("stage_trigger", 12, lambda: run_stage_trigger_once(decrypt_text)), trigger=IntervalTrigger(seconds=15), id="stage_trigger", replace_existing=True, max_instances=1, coalesce=True)
    # 🔁 Fix 175 (2026-08-27 사장님): 사다리 전 단계 실패 → 대기 모니터링 → 처음부터 재시작 (최대 2회)
    #   사장님 verbatim: "이렇게까지 실패한 심볼은 대기모니터링헤서 다시 처음부터 포지션에 들어가면 좋겠는데"
    #   5분 주기 = 운영 진입 로직(15m 정점확인)이 15m 봉 기준이라 더 자주 볼 이유가 없다.
    def _ladder_restart():
        from app.workers.ladder_restart_worker import run_ladder_restart_once
        run_ladder_restart_once()
    scheduler.add_job(guarded_job("ladder_restart", 240, _ladder_restart), trigger=IntervalTrigger(seconds=300), id="ladder_restart", replace_existing=True, max_instances=1, coalesce=True)
    # 🧭 Fix 365 (2026-09-09 사장님): 심볼 관리 재진입 — 첫 진입 실패 → 청산 → 명부 → 롱·숏 신호에 10 USDT 재진입(10회) → 성공하면 추가
    def _managed_symbols():
        from app.workers.managed_symbol_worker import run_managed_symbols_once
        run_managed_symbols_once()
    scheduler.add_job(guarded_job("managed_symbols", 50, _managed_symbols), trigger=IntervalTrigger(seconds=60), id="managed_symbols", replace_existing=True, max_instances=1, coalesce=True)
    # 📊 Fix 179 (2026-08-27 사장님): 급등락 심볼 볼밴 이탈 분할 매수 (100/200/300)
    #   사장님 verbatim: "상승중인 심볼은 볼밴 하단 이탈 하면 분할 매수 1-3번 ...
    #                     긴상승에는 중단 이탈시 ... -5% 청산하고 tp1 익절도 5%부터 25%씩"
    #   15분 봉 기준 판정이므로 15분 주기. 기본 OFF (pump_split_enabled=1 로 켠다).
    def _pump_split():
        from app.workers.pump_split_entry_worker import run_pump_split_entry_once
        run_pump_split_entry_once()
    scheduler.add_job(guarded_job("pump_split", 780, _pump_split), trigger=IntervalTrigger(seconds=900), id="pump_split", replace_existing=True, max_instances=1, coalesce=True)

    # 📐 Fix 278 (2026-09-02 사장님): 볼밴 **중단선** 4종 = 별도 전략.
    #   "상승중 볼밴 중단지지와 중단저항 그리고 중단돌파 중단하락돌파에도
    #    우리 시스템로직이 상승과 하락이 판단되면 이것도 포지션에 진입해줘"
    #   "이전략은 15분 차트를 기준이야 1시간과 4시간은 참고용으로"
    #   15분봉 판정이므로 15분 주기. **기본 shadow**(자금 안 나감) — 헌법 161.
    def _bb_mid_line():
        from app.workers.bb_mid_line_worker import run_bb_mid_line_once
        run_bb_mid_line_once()
    scheduler.add_job(guarded_job("bb_mid_line", 780, _bb_mid_line), trigger=IntervalTrigger(seconds=900), id="bb_mid_line", replace_existing=True, max_instances=1, coalesce=True)
    # 📅 Fix 182 (2026-08-27 사장님): 예약 전략 — 조건 맞을 때 시스템이 대신 진입
    #   사장님 verbatim: "예약 전략으로 만들면 시스템이 진입가능할때
    #                     예약해 놓은 전략으로 진행할수 있게 예약기능을 만들어줘"
    #   판정이 15분 봉 기준(confirm_peak)이라 5분 주기면 충분. 기본 OFF.
    def _scheduled_entry():
        from app.workers.scheduled_entry_worker import run_scheduled_entry_once
        run_scheduled_entry_once()
    scheduler.add_job(guarded_job("scheduled_entry", 240, _scheduled_entry), trigger=IntervalTrigger(seconds=300), id="scheduled_entry", replace_existing=True, max_instances=1, coalesce=True)
    # Daily loss limit 체크 — 매 1분 (settings.daily_loss_limit_usdt 미설정 시 no-op).
    # audit 2026-05-04: AccountDailyLossLimiter 가 호출되는 곳 0건이라 안전장치 무력 상태였음.
    scheduler.add_job(guarded_job("daily_loss_check", 50, run_daily_loss_check_once), trigger=IntervalTrigger(minutes=1), id="daily_loss_check", replace_existing=True, max_instances=1, coalesce=True)
    # 2026-06-01 신설 — Binance 공식 API CHANGELOG / WebSocket Change Notice 자동 모니터링.
    # 2026-04-23 WebSocket /ws/ → /private/ws/ 마이그레이션 같은 외부 변경을 우리가 모니터링 안 해
    # mainnet 진입 시 모든 chain 문제 한꺼번에 가시화된 사고 재발 방지. 매 6시간 hash 비교.
    scheduler.add_job(guarded_job("binance_changelog_monitor", 300, run_binance_changelog_monitor_once), trigger=IntervalTrigger(hours=6), id="binance_changelog_monitor", replace_existing=True, max_instances=1, coalesce=True)
    # 2026-06-01 신설 — Endpoint Health (user-stream WebSocket / ORDER 이벤트 수신 / REST ping).
    # silent failure (연결은 되지만 이벤트 0건) 자동 감지. 매 30분.
    scheduler.add_job(guarded_job("endpoint_health_monitor", 300, run_endpoint_health_monitor_once), trigger=IntervalTrigger(minutes=30), id="endpoint_health_monitor", replace_existing=True, max_instances=1, coalesce=True)
    # 2026-06-03 신설 — 일일 운영 요약 (KST 00:00 = UTC 15:00). 사장님 운영 추적 가시화.
    # 어제 신규/종료 strategy + 실현 손익 + SL/크라이시스 + 현재 상태 → 텔레그램.
    scheduler.add_job(guarded_job("daily_summary", 300, run_daily_summary_once), trigger=CronTrigger(hour=15, minute=0), id="daily_summary", replace_existing=True, max_instances=1, coalesce=True)
    # System heartbeat — 24/7 운영 신뢰성 알림 (2026-05-07).
    # settings.heartbeat_interval_hours 양수일 때만 등록. 비활성 default → 스케줄 등록 0.
    from app.core.config import settings as _cfg
    hb_hours = _cfg.heartbeat_interval_hours
    if hb_hours and hb_hours > 0:
        from app.workers.heartbeat_worker import run_heartbeat_once
        scheduler.add_job(
            guarded_job("heartbeat", 60, run_heartbeat_once),
            trigger=IntervalTrigger(hours=hb_hours),
            id="heartbeat", replace_existing=True, max_instances=1, coalesce=True,
        )
    # 일일 운영 보고 — 매일 KST 09:00 (UTC 00:00) 1회 (2026-05-09 Layer 3).
    # 사용자가 health_check 안 돌려도 자동으로 「전일 24h 요약」 텔레그램 받음.
    # settings.daily_report_enabled (default True) — False 면 등록 X.
    if getattr(_cfg, "daily_report_enabled", True):
        from app.workers.daily_report_worker import run_daily_report_once
        scheduler.add_job(
            guarded_job("daily_report", 300, run_daily_report_once),
            trigger=CronTrigger(hour=0, minute=0),  # UTC 00:00 = KST 09:00
            id="daily_report", replace_existing=True, max_instances=1, coalesce=True,
        )

    # ─────────── Fix 29 v228 (2026-08-23): 저항 반전 SHORT 2단계 자동 진입 ───────────
    def _resistance_reversal():
        from app.workers.resistance_reversal_worker import run_resistance_reversal_once
        run_resistance_reversal_once()

    scheduler.add_job(
        guarded_job("resistance_reversal", 25, _resistance_reversal),
        trigger=IntervalTrigger(seconds=30),
        id="resistance_reversal",
        replace_existing=True,
        max_instances=1,
        coalesce=True,
    )

    # Fix 31 v230 (2026-08-23): 4h + 반대 신뢰도 청산!
    # ═══════════════════════════════════════════════════════════════════════
    # 🚨 Fix 198 (2026-08-28): 사장님 결정으로 **명시적으로 끕니다.**
    #
    # 이 워커는 2026-08-23 배포 이후 **한 번도 동작한 적이 없습니다.**
    #   후보 조회에 `started_at.isnot(None)` 이 있는데 StrategyInstance.started_at 은
    #   채우는 코드가 아예 없어 전 1160건 NULL → 항상 0건 → 무로그 return.
    #   = 「등록은 됐는데 조건 때문에 우연히 안 도는」 상태였습니다.
    #
    # 그 상태가 가장 위험합니다 — 학습용으로 started_at 을 채우는 순간
    # 이 워커가 **아무 예고 없이 살아나** 4시간 경과 1단계 포지션을
    # 시장가 전량청산하기 시작합니다 (최대 50건/사이클).
    # 그래서 「기록을 채우는 것」과 「청산을 켜는 것」을 분리했고,
    # 사장님이 「끈다 + 학습용 기록만」을 선택하셨습니다.
    #
    # 다시 켜려면: 이 블록의 주석을 풀기 전에 4시간 규칙이 실제로 성과에
    # 도움이 되는지 데이터로 확인할 것 (지금은 근거가 없습니다).
    # ═══════════════════════════════════════════════════════════════════════
    # def _time_reverse_exit():
    #     from app.workers.time_reverse_exit_worker import run_time_reverse_exit_once
    #     run_time_reverse_exit_once()
    #
    # scheduler.add_job(
    #     guarded_job("time_reverse_exit", 240, _time_reverse_exit),
    #     trigger=IntervalTrigger(minutes=5),
    #     id="time_reverse_exit",
    #     replace_existing=True,
    #     max_instances=1,
    #     coalesce=True,
    # )
    logger.warning(
        "[scheduler] time_reverse_exit = 사장님 결정으로 비활성 (Fix 198). "
        "4시간 시간청산/반대신뢰도 청산은 동작하지 않습니다."
    )

    # Fix 42 (2026-08-23 사장님!): v219 재등록! (auto_short_at_top + pump_top_detector)
    # 위쪽 v224 통합 주석에서 비활성 처리됐던 워커 = 사장님 v219 유지 요구로 재등록.
    def _auto_short_at_top_v219():
        from app.workers.auto_short_at_top_worker import run_auto_short_at_top
        run_auto_short_at_top()
    scheduler.add_job(
        guarded_job("auto_short_at_top", 25, _auto_short_at_top_v219),
        trigger=IntervalTrigger(seconds=30),
        id="auto_short_at_top", replace_existing=True, max_instances=1, coalesce=True,
    )

    # 🎯 Fix 267 (2026-09-01 사장님): 급등 정점 SHORT 사다리 — 이기면 늘리고 지면 다시
    #   사장님: "당일 급등하는 1위 10위까지만 모니터링 ... 최고점에 조정 시작할 심볼에
    #            1단계 500 진입 ... 당연히 첫진입부터 성공해서 포지션 추가를 하고 싶은거야"
    #   🚨 **기본 OFF** (SystemSetting surge_ladder_mode = off|shadow|on).
    #      랭킹 계열 워커 7종에 enable 게이트가 하나도 없어서, 명시하지 않으면
    #      배포 즉시 자금이 나간다. 이 워커는 스스로 모드를 확인하고 off 면 즉시 반환한다.
    #   신고점 추적이 필요하므로 30초 주기 (15m 봉 안에서 극값을 놓치지 않도록).
    def _surge_peak_ladder():
        from app.workers.surge_peak_ladder_worker import run_surge_peak_ladder_once
        run_surge_peak_ladder_once()
    scheduler.add_job(
        guarded_job("surge_peak_ladder", 25, _surge_peak_ladder),
        trigger=IntervalTrigger(seconds=30),
        id="surge_peak_ladder", replace_existing=True, max_instances=1, coalesce=True,
    )

    # 🎯 Fix 368 (2026-09-12 사장님): 외부 전략 2종 — 후지모토 3역 호전 + 마하세븐 속임수 돌파.
    #   기본 **shadow** (신호만 기록, 주문 없음). SystemSetting fujimoto_mode / mach7_mode = off|shadow|on.
    #   15분 완성봉마다 심볼당 1회 판정이라 60초 주기면 충분하다.
    def _external_strategies():
        from app.workers.external_strategies_worker import run_external_strategies_once
        run_external_strategies_once()
    scheduler.add_job(
        guarded_job("external_strategies", 50, _external_strategies),
        trigger=IntervalTrigger(seconds=60),
        id="external_strategies", replace_existing=True, max_instances=1, coalesce=True,
    )

    # 🗄 Fix 428 (2026-10-10 사장님 「5번 진행」): 진입 60일 지난 가상매매 마감 행의 snapshot·adds 비우기 (결과는 남김).
    #   하루 한 번 KST 12:40 — 일봉 마감(09:00)·15분 몰림과 겹치지 않게. 묶음 2,000행 × 최대 50.
    def _paper_retention():
        from app.workers.paper_retention_worker import run_paper_retention_once
        run_paper_retention_once()
    scheduler.add_job(
        guarded_job("paper_retention", 1800, _paper_retention),
        trigger=CronTrigger(hour=12, minute=40, timezone="Asia/Seoul"),  # Fix 460: 시간대 없으면 컨테이너 UTC 로 돈다(9시간 늦음)
        id="paper_retention", replace_existing=True, max_instances=1, coalesce=True,
    )

    # 🗄 Fix 480 (2026-10-22 사장님 「다음으로 진행」): 보관 일수(기본 30일) 지난 포지션 스냅샷 지우기 — 전략별 최신 행은 남김.
    #   하루 한 번 KST 12:50 — Fix 428 정리(12:40) 바로 뒤. 묶음 5,000행 × 최대 60.
    def _position_retention():
        from app.workers.position_retention_worker import run_position_retention_once
        run_position_retention_once()
    scheduler.add_job(
        guarded_job("position_retention", 1800, _position_retention),
        trigger=CronTrigger(hour=12, minute=50, timezone="Asia/Seoul"),
        id="position_retention", replace_existing=True, max_instances=1, coalesce=True,
    )

    # 🧑‍⚖️ Fix 430 (2026-10-10 사장님): 전략 운영팀 성적표 — 가상매매 30일로 규칙 교차 검증·장세별 배치표·전진 검증.
    #   하루 한 번 KST 09:40 (일봉 마감 09:00 + 가상 일봉 판정 창 뒤). 읽기·기록 전용(Redis council:latest + 텔레그램 1통).
    def _strategy_council():
        from app.workers.strategy_council_worker import run_strategy_council_once
        run_strategy_council_once()
    scheduler.add_job(
        guarded_job("strategy_council", 900, _strategy_council),
        trigger=CronTrigger(hour=9, minute=40, timezone="Asia/Seoul"),  # Fix 460: 시간대 없으면 컨테이너 UTC 로 돈다(9시간 늦음)
        id="strategy_council", replace_existing=True, max_instances=1, coalesce=True,
    )

    # 🧭 Fix 488 (2026-11-12 사장님 「… 개발을 완료해줘」 · 전면 개편 v1): 방향 엔진 그림자 — 매일 00:05 UTC 그날 방향 판정 → Redis dir:engine:*.
    #   판정·기록 전용(주문 0). 직전 24h 마감 기준선이 나빴던 쪽(역방향). 사양 docs/spec/direction_engine_v1_spec_2026-11-12.md
    def _direction_engine():
        from app.services.direction_engine import run_once
        run_once()
    scheduler.add_job(
        guarded_job("direction_engine", 300, _direction_engine),
        trigger=CronTrigger(hour=0, minute=5, timezone="UTC"),
        id="direction_engine", replace_existing=True, max_instances=1, coalesce=True,
    )

    # 🗾 Fix 465 (2026-10-18 사장님 「가상매매로 이 전략을 수정해서 승률이 제일 높은 방법을 지속적으로 찾아서 업데이트」):
    #   일목 기준선 변형 72줄 가상 실험실 — 15분마다 새 완성봉(1h·4h·1d)만 처리(주문 0) + 매일 KST 10:30 순위표·챔피언.
    def _ichikijun_lab():
        from app.workers.ichikijun_lab_worker import run_ichikijun_lab_once
        run_ichikijun_lab_once(decrypt_text)
    scheduler.add_job(
        guarded_job("ichikijun_lab", 600, _ichikijun_lab),
        trigger=CronTrigger(minute="3,18,33,48"),
        id="ichikijun_lab", replace_existing=True, max_instances=1, coalesce=True,
    )

    # 🗾 Fix 467 (2026-10-18 사장님 「다음으로 진행해줘」): 일목 예약 인스턴스(_r2kj 변형)의 기준선 재이탈 청산 — 기본 shadow(기록만).
    def _ichikijun_exit():
        from app.workers.ichikijun_exit_worker import run_ichikijun_exit_once
        run_ichikijun_exit_once(decrypt_text)
    scheduler.add_job(
        guarded_job("ichikijun_exit", 600, _ichikijun_exit),
        trigger=CronTrigger(minute="4,19,34,49"),
        id="ichikijun_exit", replace_existing=True, max_instances=1, coalesce=True,
    )

    def _ichikijun_board():
        from app.workers.ichikijun_lab_worker import run_ichikijun_board_once
        run_ichikijun_board_once()
    scheduler.add_job(
        guarded_job("ichikijun_board", 600, _ichikijun_board),
        trigger=CronTrigger(hour=10, minute=30, timezone="Asia/Seoul"),
        id="ichikijun_board", replace_existing=True, max_instances=1, coalesce=True,
        misfire_grace_time=3600,   # 교차 감사: 놓친 날 = 챔피언 연속 일수가 끊긴다 → 1시간 안이면 늦게라도 돈다
    )

    # 🧾 Fix 457 (2026-10-14 사장님 「판정 보고서 자동 실행 진행해줘」): 정해진 날(verdict_auto_schedule) KST 10:20 에
    #   중간 점검(10/17)·통합 판정(10/25) 보고서를 자동 실행 → Redis 원문 + 텔레그램 요약. 읽기·기록 전용.
    def _verdict_report():
        from app.workers.verdict_report_worker import run_verdict_report_once
        run_verdict_report_once()
    scheduler.add_job(
        guarded_job("verdict_report", 900, _verdict_report),
        trigger=CronTrigger(hour=10, minute=20, timezone="Asia/Seoul"),  # Fix 460: 시간대 없으면 컨테이너 UTC 로 돈다(9시간 늦음)
        id="verdict_report", replace_existing=True, max_instances=1, coalesce=True,
    )

    # 🧪 D-148 (2026-12-01 사장님 「검증을 통해서 자동매매가능한 로직을 만들어서 가상매매를 진행」): 급등 정점 SHORT · 돌파 LONG 그림자.
    #   주문 없음 · 15분봉 마감 1분 뒤 · 티커 1회(무게 40) + 무장 종목만 봉 조회. 끄기 = pumpflip_mode=off.
    def _pump_flip():
        from app.workers.pump_flip_worker import run_pump_flip_once
        run_pump_flip_once()
    scheduler.add_job(
        guarded_job("pump_flip", 600, _pump_flip),
        trigger=CronTrigger(minute="1,16,31,46"),
        id="pump_flip", replace_existing=True, max_instances=1, coalesce=True,
    )
    # 🔁 Fix 507 (2026-12-02 사장님 「A, B 둘 다 개발해줘」): 4H 마감 직후 재시도 — :01 회차를 놓친(배포·IP 차단·봉 지연) 종목만
    #   :04 · :08 에 한 번 더 본다. 티커 안 받음 · 이미 처리된 종목은 요청 0. 4H 봉은 UTC 기준이라 시간대를 UTC 로 고정.
    def _pump_flip_retry():
        from app.workers.pump_flip_worker import run_pump_flip_once
        run_pump_flip_once(retry=True)
    scheduler.add_job(
        guarded_job("pump_flip_4h_retry", 150, _pump_flip_retry),
        trigger=CronTrigger(hour="0,4,8,12,16,20", minute="4,8", timezone="UTC"),
        id="pump_flip_4h_retry", replace_existing=True, max_instances=1, coalesce=True,
    )
    # 🧪 Fix 509 (2026-12-03 사장님 「그림자로 1시간봉 일봉 감시 개발해줘」): 급등 정점 1시간봉·일봉 그림자 — 주문 없음.
    #   :06 :21 :36 :51 (4H :01 · 재시도 :04·:08 과 겹치지 않게). 끄기 = pumpflip1h_mode / pumpflip1d_mode = off.
    def _pump_flip_tf():
        from app.workers.pump_flip_tf_worker import run_pump_flip_tf_once
        run_pump_flip_tf_once()
    scheduler.add_job(
        guarded_job("pump_flip_tf", 600, _pump_flip_tf),
        trigger=CronTrigger(minute="6,21,36,51"),
        id="pump_flip_tf", replace_existing=True, max_instances=1, coalesce=True,
    )
    # 🧪 Fix 514 (2026-12-07 사장님 「둘 다 그림자로 만들어줘고 로직을 만들어 준비해줘」): 급등 정점 SHORT 한 번 추가(2~3배) 그림자 — 주문 없음.
    #   :11 :26 :41 :56. 끄기 = pumpflip_add_mode = off. (조건 완화 4H 그림자는 위 pump_flip_tf 의 4hx 가족 · 끄기 pumpflip4hx_mode)
    def _pump_flip_add():
        from app.workers.pump_flip_add_worker import run_pump_flip_add_once
        run_pump_flip_add_once()
    scheduler.add_job(
        guarded_job("pump_flip_add", 300, _pump_flip_add),
        trigger=CronTrigger(minute="11,26,41,56"),
        id="pump_flip_add", replace_existing=True, max_instances=1, coalesce=True,
    )
    # 🧪 Fix 543 (2026-12-14 사장님 「Fix 543 그림자 로직 개발 진행해줘」): 급등 정점 SHORT 「내려온 것을 확인하고 진입」(바로·3%·10% 비교) 그림자 — 주문 없음.
    #   매시 :02 · :13 (1시간봉 마감 뒤 · 다른 급등 정점 잡과 겹치지 않게 · :13 은 첫 실행이 못 본 것 따라잡기). 끄기 = pumpflip_confirm_mode = off.
    # 🎯 Fix 544 (2026-12-14 사장님 「Fix 544 개발 진행해줘」): 이어서 지표 합의 실주문 — pumpflipi4_mode on + 증거금 + 손실 한도가 있고 4H 실주문이 꺼져 있을 때만.
    def _pump_flip_confirm():
        from app.workers.pump_flip_confirm_worker import run_pump_flip_confirm_once
        run_pump_flip_confirm_once()
        from app.workers.pump_flip_i4_live_worker import run_pump_flip_i4_live_once
        run_pump_flip_i4_live_once()
    scheduler.add_job(
        guarded_job("pump_flip_confirm", 600, _pump_flip_confirm),
        trigger=CronTrigger(minute="2,13"),
        id="pump_flip_confirm", replace_existing=True, max_instances=1, coalesce=True,
    )
    # ⏳ Fix 573 (2026-12-20 사장님 「숏신호가 나오고 +7%가 더 상승하면 … 롱신호가 나오고 -7%가 더 하락하면 포지션에 진입으로 수정해줘」): 1분마다 대기 신호의 현재가만 본다
    #   (대기 종목당 무게 1). 끄기 = pumpflip_wait_pct 0 (옛 신호 즉시 진입으로 돌아감).
    def _pump_flip_wait():
        from app.workers.pump_flip_wait_worker import run_pump_flip_wait_once
        run_pump_flip_wait_once()
    scheduler.add_job(guarded_job("pump_flip_wait", 50, _pump_flip_wait), trigger=IntervalTrigger(seconds=60), id="pump_flip_wait", replace_existing=True, max_instances=1, coalesce=True)
    # 🧪 Fix 552 (2026-12-15 사장님 「비트코인 OBV·MACD 약세 숏도 그림자로 만들어줘」): 비트코인 일봉 OBV·MACD 약세 날 「급등 뒤 약한 바닥」 코인 SHORT 그림자 — 주문 없음.
    #   4시간봉 마감 뒤 :19 · :49(따라잡기) UTC. 비트코인이 약세가 아니면 코인 봉 조회 0. 끄기 = btcweak_mode = off.
    def _btc_weak_short():
        from app.workers.btc_weak_short_worker import run_btc_weak_short_once
        run_btc_weak_short_once()
    scheduler.add_job(
        guarded_job("btc_weak_short", 900, _btc_weak_short),
        trigger=CronTrigger(hour="0,4,8,12,16,20", minute="19,49", timezone="UTC"),
        id="btc_weak_short", replace_existing=True, max_instances=1, coalesce=True,
    )
    # 🧪 Fix 558 (2026-12-15 사장님 「그림자 워커 만들어줘」 — Fix 557 극단적 이탈 SHORT): 갈래 xdsA·xdsC 후보 · xdsA0·xdsB 비교 — 주문 없음.
    #   4시간봉 마감 뒤 :23 · :53(따라잡기) UTC. 끄기 = xds_mode = off.
    def _xds_short():
        from app.workers.xds_short_worker import run_xds_short_once
        run_xds_short_once()
    scheduler.add_job(
        guarded_job("xds_short", 900, _xds_short),
        trigger=CronTrigger(hour="0,4,8,12,16,20", minute="23,53", timezone="UTC"),
        id="xds_short", replace_existing=True, max_instances=1, coalesce=True,
    )
    # 🧪 Fix 560 (2026-12-15 사장님 「2Z 거래량 폭발 윗꼬리 SHORT도 그림자로 만들어줘」): 갈래 vsw 후보 · vswc 비교 — 주문 없음.
    #   4시간봉 마감 뒤 :29 · :59(따라잡기) UTC. 끄기 = vsw_mode = off.
    def _vsw_short():
        from app.workers.vsw_short_worker import run_vsw_short_once
        run_vsw_short_once()
    scheduler.add_job(
        guarded_job("vsw_short", 900, _vsw_short),
        trigger=CronTrigger(hour="0,4,8,12,16,20", minute="29,59", timezone="UTC"),
        id="vsw_short", replace_existing=True, max_instances=1, coalesce=True,
    )
    # 🧪 Fix 561 (2026-12-16 사장님 「1H ×30도 그림자로 만들어줘」): 1시간봉 거래량 ×30 윗꼬리 SHORT 갈래 vsh 후보 · vsh15 비교 — 주문 없음.
    #   매시 :12 UTC(따라잡기 없음). 끄기 = vsh_mode = off.
    def _vsh_short():
        from app.workers.vsh_short_worker import run_vsh_short_once
        run_vsh_short_once()
    scheduler.add_job(
        guarded_job("vsh_short", 900, _vsh_short),
        trigger=CronTrigger(minute="12", timezone="UTC"),
        id="vsh_short", replace_existing=True, max_instances=1, coalesce=True,
    )
    # 🔻 Fix 586 (2026-12-21 사장님 「4시간 차트 … 주가가 전고점을 넘는 심볼코인을 모니터링해서 표시해주고」 · 「왼쪽 모니터링 맨위에 표시」):
    #   4시간봉 약세 다이버전스 감시 목록 — 표시만, 주문 없음. scan = 4시간봉 마감 뒤 :14 UTC · board = 15분마다 :10·:25·:40·:55. 끄기 = bdiv_mode = off.
    def _bdiv_scan():
        from app.workers.bdiv_watch_worker import run_bdiv_watch_once
        run_bdiv_watch_once("scan")
    scheduler.add_job(
        guarded_job("bdiv_scan", 900, _bdiv_scan),
        trigger=CronTrigger(hour="0,4,8,12,16,20", minute="14", timezone="UTC"),
        id="bdiv_scan", replace_existing=True, max_instances=1, coalesce=True,
    )

    def _bdiv_board():
        from app.workers.bdiv_watch_worker import run_bdiv_watch_once
        run_bdiv_watch_once("board")
    scheduler.add_job(
        guarded_job("bdiv_board", 300, _bdiv_board),
        trigger=CronTrigger(minute="10,25,40,55", timezone="UTC"),
        id="bdiv_board", replace_existing=True, max_instances=1, coalesce=True,
    )
    # 🧪 Fix 569 (2026-12-19 사장님 「이 꺾임 조건으로 … 우리로직을 수정한 자동매매 로직을 하나 만들어줘」 · 「최소한 선택한 부분에서 진입하는 로직」):
    #   급등 꺾임 SHORT 그림자 4갈래 tpk0·tpk7·tpkA·tpkB — 주문 없음. 매시 :44 UTC(신호는 4시간봉 마감 시간만). 끄기 = turnpk_mode = off.
    def _turn_peak():
        from app.workers.turn_peak_worker import run_turn_peak_once
        run_turn_peak_once()
    scheduler.add_job(
        guarded_job("turn_peak", 900, _turn_peak),
        trigger=CronTrigger(minute="44", timezone="UTC"),
        id="turn_peak", replace_existing=True, max_instances=1, coalesce=True,
    )
    # 🔎 Fix 564 (2026-12-16 사장님 「3단계 개발 진행해줘」): 종목 감시 누락 감사 — 공용 봉 저장소로 1번을 전 종목 판정해 1번 기록과 대조(주문·요청 없음).
    #   실시간 = 4시간봉 마감 뒤 :35 UTC · 하루 감사 = 00:10 UTC(어제). 끄기 = scan_audit_mode = off.
    def _scan_realtime():
        from app.workers.scan_coverage_worker import run_scan_realtime_once
        run_scan_realtime_once()
    scheduler.add_job(
        guarded_job("scan_realtime", 600, _scan_realtime),
        trigger=CronTrigger(hour="0,4,8,12,16,20", minute="35", timezone="UTC"),
        id="scan_realtime", replace_existing=True, max_instances=1, coalesce=True,
    )

    def _scan_audit():
        from app.workers.scan_coverage_worker import run_scan_audit_once
        run_scan_audit_once()
    scheduler.add_job(
        guarded_job("scan_audit", 900, _scan_audit),
        trigger=CronTrigger(hour=0, minute=10, timezone="UTC"),
        id="scan_audit", replace_existing=True, max_instances=1, coalesce=True, misfire_grace_time=1800,
    )
    # 🧪 Fix 551 (2026-12-15 사장님 「1번 3번 그림자 결과 매일 알려줘」): 1번·3번 그림자 하루 결과 텔레그램 — 읽기·알림만.
    #   매일 KST 09:20. 끄기 = pumpflip_shadow_report = 0.
    def _pump_flip_daily_report():
        from app.workers.pump_flip_daily_report_worker import run_pump_flip_daily_report_once
        run_pump_flip_daily_report_once()
    scheduler.add_job(
        guarded_job("pump_flip_daily_report", 120, _pump_flip_daily_report),
        trigger=CronTrigger(hour=9, minute=20, timezone="Asia/Seoul"),
        id="pump_flip_daily_report", replace_existing=True, max_instances=1, coalesce=True, misfire_grace_time=1800,
    )
    # 🧪 Fix 549 (2026-12-14 사장님 「그림자로 개발해서 서버에 배포해줘」): 급등 정점 1번이 손절된 뒤 꼭대기 근처 재진입 그림자 — 주문 없음.
    #   :08 :23 :38 :53 (15분봉 마감 뒤). 끄기 = pumpflip_retry_mode = off.
    def _pump_flip_retry():
        from app.workers.pump_flip_retry_worker import run_pump_flip_retry_once
        run_pump_flip_retry_once()
    scheduler.add_job(
        guarded_job("pump_flip_retry", 600, _pump_flip_retry),
        trigger=CronTrigger(minute="8,23,38,53"),
        id="pump_flip_retry", replace_existing=True, max_instances=1, coalesce=True,
    )
    # 🧪 Fix 515 (2026-12-07 사장님 「그림자 가족으로 개발 진행해줘」): 장기 하락 뒤 급등 초입 LONG 일봉 그림자 — 주문 없음.
    #   :09 :24 :39 :54. 끄기 = prepump_mode = off.
    def _prepump_long():
        from app.workers.prepump_long_worker import run_prepump_long_once
        run_prepump_long_once()
    scheduler.add_job(
        guarded_job("prepump_long", 600, _prepump_long),
        trigger=CronTrigger(minute="9,24,39,54"),
        id="prepump_long", replace_existing=True, max_instances=1, coalesce=True,
    )
    # 🧪 Fix 596 (2026-12-27 사장님 「응, 그림자로 개발하고 시험해줘」): 일봉 돌파 + 따라가는 손절 그림자 — 주문 없음.
    #   :13 :28 :43 :58 에 깨어나 하루 한 번만 일한다. 끄기 = breakout_trail_mode = off.
    def _breakout_trail():
        from app.workers.breakout_trail_worker import run_breakout_trail_once
        run_breakout_trail_once()
    scheduler.add_job(
        guarded_job("breakout_trail", 600, _breakout_trail),
        trigger=CronTrigger(minute="13,28,43,58"),
        id="breakout_trail", replace_existing=True, max_instances=1, coalesce=True,
    )
    # 🧪 Fix 598 (2026-12-27 사장님 「응, SHORT 사다리 그림자로 개발하고 시험해줘」): 새 최고점 사다리 SHORT 100·300·1200·2400 그림자 — 주문 없음.
    #   :07 :22 :37 :52. 끄기 = newpeak_ladder_mode = off.
    def _newpeak_ladder():
        from app.workers.newpeak_ladder_worker import run_newpeak_ladder_once
        run_newpeak_ladder_once()
    scheduler.add_job(
        guarded_job("newpeak_ladder", 600, _newpeak_ladder),
        trigger=CronTrigger(minute="7,22,37,52"),
        id="newpeak_ladder", replace_existing=True, max_instances=1, coalesce=True,
    )
    # 🧪 Fix 606 (2026-12-31 사장님 「응, 극단 급등 LONG 가상매매로 개발하고 시험해줘」): 7일 +200~400% 급등 따라가기 LONG — 주문 없음.
    #   :02 :17 :32 :47 (15분봉 마감 2분 뒤). 끄기 = surge_follow_mode = off.
    def _surge_follow():
        from app.workers.surge_follow_worker import run_surge_follow_once
        run_surge_follow_once()
    scheduler.add_job(
        guarded_job("surge_follow", 600, _surge_follow),
        trigger=CronTrigger(minute="2,17,32,47"),
        id="surge_follow", replace_existing=True, max_instances=1, coalesce=True,
    )
    # 🔄 Fix 607 (2027-01-01 사장님 「LONG 뒤집기 전략 가상매매로 개발하고 시험해줘」): 급등 SHORT → 손절되면 LONG — 주문 없음.
    #   매시 :04 (1시간봉 마감 4분 뒤) · :34 (못 받은 종목 다시). 끄기 = tier_flip_mode = off.
    def _tier_flip():
        from app.workers.tier_flip_worker import run_tier_flip_once
        run_tier_flip_once()
    scheduler.add_job(
        guarded_job("tier_flip", 600, _tier_flip),
        trigger=CronTrigger(minute="4,34"),
        id="tier_flip", replace_existing=True, max_instances=1, coalesce=True,
    )
    # 📐 Fix 609 (2027-01-01 사장님 「차트 모양 2개 가상매매로 개발하고 시험해줘」): 크게 오른 코인의 차트 모양 LONG — 주문 없음.
    #   매시 :06 (Fix 607 이 일봉을 채운 뒤) · :36 (못 받은 종목 다시). 끄기 = shape_follow_mode = off.
    def _shape_follow():
        from app.workers.shape_follow_worker import run_shape_follow_once
        run_shape_follow_once()
    scheduler.add_job(
        guarded_job("shape_follow", 600, _shape_follow),
        trigger=CronTrigger(minute="6,36"),
        id="shape_follow", replace_existing=True, max_instances=1, coalesce=True,
    )

    # 🔢 Fix 610 (2027-01-01 사장님 「3번째·4번째 LONG 가상매매로 개발하고 시험해줘」): SHORT 두·세 번 실패 뒤 LONG — 주문 없음.
    #   매시 :09 (Fix 607 이 일봉을 채운 뒤) · :39 (못 받은 종목 다시). 끄기 = fail_count_long_mode = off.
    def _fail_count_long():
        from app.workers.fail_count_long_worker import run_fail_count_long_once
        run_fail_count_long_once()
    scheduler.add_job(
        guarded_job("fail_count_long", 600, _fail_count_long),
        trigger=CronTrigger(minute="9,39"),
        id="fail_count_long", replace_existing=True, max_instances=1, coalesce=True,
    )

    # 🫴 Fix 611 (2027-01-02 사장님 「1배·손절 없음 LONG 가상매매로 개발하고 시험해줘」): 급등 초입 + Fix 610 자리를 손절 없이 — 주문 없음.
    #   매시 :14 · :44 (Fix 610 이 :09 · :39 에 적은 뒤). 끄기 = hold_long_mode = off.
    def _hold_long():
        from app.workers.hold_long_worker import run_hold_long_once
        run_hold_long_once()
    scheduler.add_job(
        guarded_job("hold_long", 600, _hold_long),
        trigger=CronTrigger(minute="14,44"),
        id="hold_long", replace_existing=True, max_instances=1, coalesce=True,
    )
    # 🪜 Fix 599 (2026-12-27 사장님 「바로 실전 자동매매를 통해서 검증하고 수정할수 있게」): 새 최고점 사다리 실주문 — 1분마다.
    #   끄기 = npl_mode shadow (새 진입만 멈춤 · 연 포지션의 손절·익절은 엔진이 계속). 기본 꺼짐.
    def _newpeak_live():
        from app.workers.newpeak_live_worker import run_newpeak_live_once
        run_newpeak_live_once()
    scheduler.add_job(guarded_job("newpeak_live", 50, _newpeak_live), trigger=IntervalTrigger(seconds=60), id="newpeak_live",
                      replace_existing=True, max_instances=1, coalesce=True)
    # 🧺 Fix 603 (2026-12-30 사장님 「8개 로직 묶음 실매매용으로 개발하고 시험해줘」): 분산 묶음 — 5분마다 깨어나 하루 한 번 주문.
    #   기본 = 가상 성적만(주문 없음). 끄기 = bundle_mode off(실주문 중이면 묶음 포지션을 모두 정리한다).
    def _bundle_live():
        from app.workers.bundle_live_worker import run_bundle_live_once
        run_bundle_live_once()
    scheduler.add_job(guarded_job("bundle_live", 290, _bundle_live), trigger=IntervalTrigger(minutes=5), id="bundle_live",
                      replace_existing=True, max_instances=1, coalesce=True)
    # 🧭 Fix 608 (2027-01-01 사장님 「가상 계좌 하나로 묶어서 개발하고 시험해줘」): 기간별 팀 가상 잔액을 시간마다 한 줄 — 주문·DB 쓰기 없음. 끄기 = team_enabled 0.
    def _horizon_team():
        from app.workers.horizon_team_worker import run_horizon_team_once
        run_horizon_team_once()
    scheduler.add_job(guarded_job("horizon_team", 120, _horizon_team), trigger=CronTrigger(minute="11"), id="horizon_team",
                      replace_existing=True, max_instances=1, coalesce=True)
    # 🐋 Fix 604 (2026-12-30 사장님 「알트코인 상위 지갑도 지금부터 매일 저장해줘」): 상위 100개 지갑을 하루 한 번 파일로(매매 판단에 안 씀 · 바이낸스 호출 없음).
    def _holder_snapshot():
        from app.services.holder_snapshot import run_holder_snapshot_once
        run_holder_snapshot_once()
    scheduler.add_job(guarded_job("holder_snapshot", 590, _holder_snapshot), trigger=IntervalTrigger(minutes=10), id="holder_snapshot",
                      replace_existing=True, max_instances=1, coalesce=True)
    # 🔔 Fix 519 (2026-12-07 사장님 「인스턴스에 추가 계산기 넣고 텔레그램 알림도 만들어줘」): 보유 포지션 상황 변화 알림.
    #   :03 :18 :33 :48 (1H 마감 3분 뒤). 끄기 = posrisk_alert_mode = off. 주문 없음.
    def _posrisk_alert():
        from app.workers.posrisk_alert_worker import run_posrisk_alert_once
        run_posrisk_alert_once()
    scheduler.add_job(
        guarded_job("posrisk_alert", 600, _posrisk_alert),
        trigger=CronTrigger(minute="3,18,33,48"),
        id="posrisk_alert", replace_existing=True, max_instances=1, coalesce=True,
    )
    # 🪁 Fix 520 (2026-12-07 사장님 「그림자로 트레일링 넓히는 규칙 만들어줘」·「그림자 워커 진행해줘」): 트레일링 청산 뒤
    #   「고점 대비 5·10·15·20% 까지 들고 있었다면」 그림자 기록. :07 :22 :37 :52. 끄기 = trailwide_mode = off. 주문 없음.
    def _trail_wide():
        from app.workers.trail_wide_shadow_worker import run_trail_wide_once
        run_trail_wide_once()
    scheduler.add_job(
        guarded_job("trail_wide", 600, _trail_wide),
        trigger=CronTrigger(minute="7,22,37,52"),
        id="trail_wide", replace_existing=True, max_instances=1, coalesce=True,
    )
    # 📉 Fix 527 (2026-12-08 사장님 「거래량 신호 그림자 기록으로 진행해줘」): 급등 정점 그림자 행·실주문 인스턴스에서 TP1 전 손실 중
    #   「거래량 ≥ 20봉 평균×3 + 불리 몸통 ≥2%」 1시간봉이 켜지면 기록 → 끝나면 「그 종가에 끝냈다면」 비교. 매시 :04. 끄기 = volexit_mode = off. 주문 없음.
    def _vol_exit():
        from app.workers.vol_exit_shadow_worker import run_volexit_once
        run_volexit_once()
    scheduler.add_job(
        guarded_job("vol_exit", 600, _vol_exit),
        trigger=CronTrigger(minute="4"),
        id="vol_exit", replace_existing=True, max_instances=1, coalesce=True,
    )

    # 🏔 Fix 475 (2026-10-21 사장님 「a b로 해줘」): 시총·유통 비율 캐시 — 공개 CoinGecko 8쪽(키 없음, 거래소 IP 무게 0)
    #   → Redis coin:mcap:v1 (3일). 정상 추세 눌림 LONG(대형) 이 시총 10억$ 이상만 본다. 매일 KST 08:50 + 시작 90초 뒤 한 번.
    def _coin_mcap():
        from app.core.redis_client import get_redis_client
        from app.services import coin_mcap as CM
        CM.refresh(get_redis_client())
    scheduler.add_job(
        guarded_job("coin_mcap", 600, _coin_mcap),
        trigger=CronTrigger(hour=8, minute=50, timezone="Asia/Seoul"),
        id="coin_mcap", replace_existing=True, max_instances=1, coalesce=True,
        next_run_time=datetime.now(timezone.utc) + timedelta(seconds=90),
    )

    # 🏷 Fix 476 (2026-10-21 사장님 「새전략시 구분 · 전략인스턴스에서도 한눈에」): 종목 세력 그림 표시 갱신 —
    #   코인 무기한 USDT 전부 × 공개 일봉 99개(무게 1) ≈ 하루 500 무게 · 매일 KST 09:15(일봉 마감 뒤) + 시작 2분 뒤. 표시 전용.
    def _pump_profile():
        from sqlalchemy import select
        from app.core.database import SessionLocal
        from app.core.redis_client import get_redis_client
        from app.integrations.binance.client import BinanceClient
        from app.models.symbol import Symbol
        from app.services import pump_profile as PP
        from app.services.ema_pullback import coin_symbols
        s_ = SessionLocal()
        try:
            syms = [x for (x,) in s_.execute(select(Symbol.symbol).where(Symbol.status == "TRADING", Symbol.quote_asset == "USDT"))]
        finally:
            s_.close()
        # 🎰 Fix 477: 같은 일봉으로 세력 펌프·덤프 SHORT 신호 → 그림자 기록 (무게 추가 0 · 실주문은 pds_mode=on + Fix 477 실주문 경로)
        from app.services import pump_dump_short as PDS
        r_ = get_redis_client()
        s2 = SessionLocal()
        try:
            pds_p = PDS.params_from(PDS.settings_get(s2))
        finally:
            s2.close()
        pds_stat: dict = {}
        PP.refresh(r_, BinanceClient(api_key="", api_secret=""), coin_symbols(None, syms),
                   on_kl=PDS.make_daily_hook(r_, pds_p, pds_stat))
        logger.info("[Fix477] 세력 펌프·덤프 SHORT 일봉 판정 — 모드 %s · 신호 %s · 그림자 기록 %s · 실주문 후보 %s",
                    pds_p["mode"], pds_stat.get("signals"), pds_stat.get("recorded"), len(pds_stat.get("candidates") or []))
        if pds_p["mode"] == "on" and pds_stat.get("candidates"):
            from app.services import pump_dump_short_live as PDL
            _pub = BinanceClient(api_key="", api_secret="")

            def _px(sym):
                t = _pub.get_24hr_ticker(symbol=sym)
                t = t[0] if isinstance(t, list) and t else t
                return float((t or {}).get("lastPrice") or 0) or None
            s3 = SessionLocal()
            try:
                PDL.open_positions(s3, pds_stat["candidates"], pds_p, price_of=_px)
            finally:
                s3.close()
    scheduler.add_job(
        guarded_job("pump_profile", 900, _pump_profile),
        trigger=CronTrigger(hour=9, minute=15, timezone="Asia/Seoul"),
        id="pump_profile", replace_existing=True, max_instances=1, coalesce=True,
        next_run_time=datetime.now(timezone.utc) + timedelta(seconds=120),
    )

    # 💰 Fix 479 (2026-10-22 「거래소잔액이 300USDT가 줄었는데 이유를 찾아줘」): 매시간 분 7 계정 숫자 기록(읽기·기록만, 무게 5)
    #   → `python -m app.services.account_snapshot explain --hours 24` 로 지갑·미실현 변화를 나눠 본다.
    def _account_snapshot():
        from app.services import account_snapshot as AS
        st = AS.run_take_once()
        if not st.get("ok"):
            logger.warning("[Fix479] 잔액 기록 실패: %s", st.get("why"))
    scheduler.add_job(
        guarded_job("account_snapshot", 120, _account_snapshot),
        trigger=CronTrigger(minute=7),
        id="account_snapshot", replace_existing=True, max_instances=1, coalesce=True,
    )

    # 🎰 Fix 477: 세력 펌프·덤프 SHORT 열린 포지션 익절(급등분 절반 반납 · 평단 −0.5%)·기한(10일) 정리 — 5분마다, 모드와 관계없이
    #   (손절·단계 추가는 엔진 사다리가 한다 · 열린 pds 포지션이 없으면 DB 조회 1번으로 끝)
    def _pds_exit():
        from app.services import pump_dump_short_live as PDL
        PDL.run_exit_once()
    scheduler.add_job(
        guarded_job("pds_exit", 240, _pds_exit),
        trigger=IntervalTrigger(minutes=5),
        id="pds_exit", replace_existing=True, max_instances=1, coalesce=True,
    )

    # 🗓 Fix 424 (2026-10-09 사장님): EMA 추세 눌림 「진입 준비」·「진입 신호」 알림 — 텔레그램 + 화면. 주문 없음.
    #   일봉 기준이라 15분마다면 충분 (감시 상위 60종목 × 일봉 300개 = 무게 120/회 ≈ 8/분).
    def _emapb_watch():
        from app.workers.emapb_watch_worker import run_emapb_watch_once
        run_emapb_watch_once()
    scheduler.add_job(
        guarded_job("emapb_watch", 600, _emapb_watch),
        trigger=IntervalTrigger(minutes=15),
        id="emapb_watch", replace_existing=True, max_instances=1, coalesce=True,
    )

    # 🌊 볼밴 스윙 (2026-09-14 사장님): 상승중 상단 꺾임+RSI 고점 = SHORT 분할 / 하단 지지 = LONG 분할 / 반대 신호에 전환.
    #   기본 **shadow** (주문 없음). SystemSetting bb_swing_mode = off|shadow|on. 60초 주기지만 15분 완성봉당 1회만 스캔.
    def _bb_swing():
        from app.workers.bb_swing_worker import run_bb_swing_once
        run_bb_swing_once()
    scheduler.add_job(
        guarded_job("bb_swing", 50, _bb_swing),
        trigger=IntervalTrigger(seconds=60),
        id="bb_swing", replace_existing=True, max_instances=1, coalesce=True,
    )

    # 🎯 대기열 3A·3B·3D (2026-09-12 사장님 승인): 가상매매가 채택한 진입 규칙 3가족 — 신호 = 가상매매 실시간 진입 행.
    #   기본 **shadow** (주문 없음). SystemSetting rf_s2_short_mode / rf_bottom_long_mode / rf_surge_long_mode = off|shadow|on.
    def _rule_families():
        from app.workers.rule_family_worker import run_rule_families_once
        run_rule_families_once()
    scheduler.add_job(
        guarded_job("rule_families", 50, _rule_families),
        trigger=IntervalTrigger(seconds=60),
        id="rule_families", replace_existing=True, max_instances=1, coalesce=True,
    )

    def _pump_top_detector_v219():
        from app.workers.pump_top_detector_worker import run_pump_top_detector
        run_pump_top_detector()
    scheduler.add_job(
        guarded_job("pump_top_detector", 240, _pump_top_detector_v219),
        trigger=IntervalTrigger(minutes=5),
        id="pump_top_detector", replace_existing=True, max_instances=1, coalesce=True,
    )

    # Fix 62 (2026-08-24 사장님!): 급등 후 하락 초기 감지!
    # v219 = 완전 정점 (7/7) / Fix 62 = 하락 초기 (5/6) = 사장님 사상!
    def _pump_dump_early_detector():
        from app.workers.pump_dump_early_detector_worker import run_pump_dump_early_detector
        run_pump_dump_early_detector()
    scheduler.add_job(
        guarded_job("pump_dump_early_detector", 240, _pump_dump_early_detector),
        trigger=IntervalTrigger(minutes=5),
        id="pump_dump_early_detector",
        replace_existing=True, max_instances=1, coalesce=True,
    )

    # 🌟 Fix 67 (2026-08-25 사장님 신 사상 v2 = SHORT BB상단돌파 마틴게일!)
    # spec: bb_upper_breakout_short_v1_fix67_2026-08-25
    # 사장님 verbatim: "SHORT은 급등해서 볼밴 상단 돌파했을때 마틴게일 전략!
    #                   (확실한 수익을 낼수 있어!)"
    # = 매 5분 = 상위 심볼 스캔 → BB 상단 돌파 + 마틴게일 3중 지표 (RSI/MACD/볼륨)
    # → Redis alert (pump_top:alert:{symbol}:SHORT, source='bb_upper_breakout')
    # → auto_short_at_top_worker(진입 300 USDT + -5% SL)
    # → realtime_reentry_worker(마틴게일 300/600/1800 + Fix 53 라스트 챈스)
    # Fix 65 (obv_gate SHORT) + Fix 66 P1/P2 통합 (bidirectional_blocklist + pump_dump_regime).
    def _bb_upper_breakout_short():
        from app.workers.bb_upper_breakout_short_worker import run_bb_upper_breakout_short
        run_bb_upper_breakout_short()
    scheduler.add_job(
        guarded_job("bb_upper_breakout_short", 240, _bb_upper_breakout_short),
        trigger=IntervalTrigger(seconds=300),  # 매 5분!
        id="bb_upper_breakout_short",
        replace_existing=True, max_instances=1, coalesce=True,
    )

    # 🌟 Fix 74 (2026-08-25 사장님 헌법 77 = 15m MACD 히스토그램 pivot 반전 감지!)
    # spec: macd_reversal_15m_v1_fix74_2026-08-25
    # 사장님 verbatim: "15분 macd 히스토그램에서 최저점을 찍고 다시 반등하는 시점에서 롱포지션
    #                   진입하고 반대로 상승하다가 최고점을 찍고 다시 하락하는 시점에서 숏 포지션 진입!
    #                   4시간의 움직임도 같은 방향으로 흐를때는 성공률이 아주 높음!"
    # = 매 3분 = 상위 심볼 15m MACD 히스토그램 3봉 pivot 감지
    #   (LONG=hist[-3]>hist[-2]<hist[-1] & hist[-2]<0 = 저점 반등 / SHORT=hist[-3]<hist[-2]>hist[-1] & hist[-2]>0)
    # + 4H MACD 방향 필터 (같은 방향 시 confidence +0.05) + 볼륨 30%+ 증가 확인
    # + 헌법 64 준수 (24h ±15% 극단은 반대매매 방지 skip)
    # + Fix 65 obv_gate + Fix 66 P1 bidirectional_blocklist + P2 pump_dump_regime 통합
    # → Redis alert (SHORT=pump_top:alert:{symbol}:SHORT, LONG=sajangnim:bottom_long:{symbol})
    # → auto_short_at_top_worker / auto_long_at_bottom_worker (매 30초 consumer!)
    def _macd_reversal_15m():
        from app.workers.macd_reversal_15m_worker import run_macd_reversal_15m
        run_macd_reversal_15m()
    scheduler.add_job(
        guarded_job("macd_reversal_15m", 150, _macd_reversal_15m),
        trigger=IntervalTrigger(seconds=180),  # 매 3분!
        id="macd_reversal_15m",
        replace_existing=True, max_instances=1, coalesce=True,
    )

    # Fix 41 (2026-08-23 사장님!): 전고점 돌파 후 반전 마틴게일!
    def _peak_break_reversal():
        from app.workers.peak_break_reversal_worker import run_peak_break_reversal_once
        run_peak_break_reversal_once()
    scheduler.add_job(
        guarded_job("peak_break_reversal", 25, _peak_break_reversal),
        trigger=IntervalTrigger(seconds=30),
        id="peak_break_reversal",
        replace_existing=True, max_instances=1, coalesce=True,
    )

    # Fix 47 LONG 시스템 (long_bottom_detector + auto_long_at_bottom) =
    # 위쪽 (line ~382-399) 에서 이미 등록됨. 중복 등록 방지 = 여기서는 재등록 안 함.

    # 🏢 Fix 459: 다음 실행 시각 스냅샷(가벼움, guarded_job 밖 — sched:last 소음 방지). 리더만 이 프로세스를 돈다.
    # 리더만 쓴다 — 재시작 순간 두 프로세스가 겹치면 대기 쪽 예정 시각(실제로 안 도는)이 덮어쓰지 않게(감사 지적)
    scheduler.add_job(lambda: snapshot_next_runs(scheduler, redis_client) if guard.refresh_leader() else 0,
                      trigger=IntervalTrigger(seconds=60),
                      id="sched_next_snapshot", replace_existing=True, max_instances=1, coalesce=True)

    if not _stopping.is_set():
        try:
            scheduler.start()
        finally:
            if not _stopping.is_set():      # 신호 없이 끝난 경우(예외 등)에도 내 리더 잠금을 남기지 않는다
                _stopping.set()
                _cleanup()
    _cleanup.done.wait(5)               # 정리 스레드(데몬)가 잠금 해제를 마칠 때까지 (SIGKILL 10초 안)
    print("[scheduler] stopped (leader released)")

if __name__ == "__main__":
    start_scheduler()
