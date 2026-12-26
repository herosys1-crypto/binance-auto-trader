/**
 * Create-Modal — submitCreate (전략 시작 액션) (Phase 3 단계 3f, 2026-05-14).
 *
 * 「🚀 전략 시작」 버튼 클릭 시 호출. 단일/수정/다중 모드 모두 처리.
 *
 * 흐름:
 *   1. 다중 심볼 모드 → submitCreateMulti() 위임 (multi-symbol.js)
 *   2. 단일 모드:
 *      a. 수정 모드면 기존 strategy /stop (cancel_only)
 *      b. direct 모드면 _quick_ 자동 template 생성
 *      c. POST /strategies + POST /strategies/{id}/start
 *      d. 모달 닫기 + 목록 갱신
 *
 * 외부 의존성 (script-scope 공유):
 *   - cmState (mutable)
 *   - submitCreateMulti (multi-symbol.js)
 *   - _collectDirectInputs / _collectTpSl / _defaultLeverageForSide (cm-collectors.js)
 *   - closeCreateModal (index.html)
 *   - refreshStrategies / refreshTemplates (index.html)
 *   - api / toast (api.js)
 *   - fmtNum (helpers.js)
 *   - DOM: #cm-symbol, #cm-start-price, #cm-leverage, #cm-submit, #cm-multi-symbol-toggle
 */

// 📅 Fix 182 (2026-08-27 사장님): scheduled=true 면 「예약」 —
//   전략을 만들되 /start 를 부르지 않는다. status=WAITING 으로 남고
//   scheduled_entry_worker 가 운영 진입 로직 조건이 맞을 때 대신 시작한다.
async function submitCreate(scheduled = false) {
  // 2026-05-12 v2 (사용자 UX 개선): 다중 심볼 모드면 batch 처리로 우회.
  // 단일 모드는 기존 로직 그대로.
  const isMulti = document.getElementById('cm-multi-symbol-toggle')?.checked;
  const editingId = cmState.editingStrategyId;
  const _copySubs572 = !scheduled && wantCopySubs();   // 👥 Fix 572: 누른 순간의 체크 상태
  if (isMulti && !editingId) {
    return submitCreateMulti(scheduled);  // 신규 batch 함수 호출 (Fix 367d: 예약 여부 전달 — 전엔 버려져 즉시 발주됐다)
  }
  // 🚨 2026-06-19 사장님 critical fix: 트리거 % 검증! (= SYNUSDT -585 USDT 손실!)
  // 사장님: '전략설정은 완벽해야 해!'
  // 사장님 SYNUSDT = 트리거 +45% = 너무 멀음 = 자동 진입 X = 사장님 자본 손실!
  // = 신 fix: 트리거 > 30% 단계 발견 시 = 사전 위험 알림!
  try {
    // 🎯 Fix 173 (2026-08-27): OBV 모드는 트리거 % 를 쓰지 않는다 →
    //   SYNUSDT 경고(트리거가 멀어 자동 진입 실패)는 이 모드에 해당하지 않는다.
    //   그대로 두면 사장님이 상관없는 경고를 매번 확인해야 한다.
    const _isObvMode = (cmState._triggerMode === 'OBV_REVERSE');
    const _maxSafeTrigger = 30;
    const _warnTriggers = [];
    for (let i = 2; i <= 10; i++) {
      const trgEl = document.getElementById('cm-trg-' + i);
      const capEl = document.getElementById('cm-cap-' + i);
      if (!trgEl || !capEl) continue;
      const trg = Number(trgEl.value);
      const cap = Number(capEl.value);
      if (cap > 0 && trg > _maxSafeTrigger) {
        _warnTriggers.push(`${i}단계: 트리거 ${trg}%`);
      }
    }
    // 마지막 단계 trigger 도 검증!
    const lastTrgEl = document.getElementById('cm-last-stage-trigger-pct');
    if (lastTrgEl) {
      const lastTrg = Number(lastTrgEl.value);
      if (lastTrg > _maxSafeTrigger) {
        _warnTriggers.push(`마지막 단계: 트리거 ${lastTrg}%`);
      }
    }
    if (!_isObvMode && _warnTriggers.length > 0) {   // Fix 173: OBV 모드는 해당 없음
      const proceed = confirm(
        `⚠️ 트리거 % 위험 사전 알림! (= 사장님 SYNUSDT 사건!)\n\n` +
        `🚨 다음 단계 = 트리거 ${_maxSafeTrigger}% 초과:\n` +
        _warnTriggers.map(t => `  • ${t}`).join('\n') + `\n\n` +
        `📊 사장님 SYNUSDT 사건:\n` +
        `  - 트리거 +45% = 너무 멀음!\n` +
        `  - 가격 +14% 도달 = But 자동 진입 X!\n` +
        `  - 사장님 = 「포지션 추가」 수동!\n` +
        `  - 결과 = Liquidation = -585 USDT 손실! 🚨\n\n` +
        `💡 사장님 권장 (= 자율 청산 회피 전략!):\n` +
        `  • 트리거 = 10~20% (= 자동 진입 보장!)\n` +
        `  • 청산가 안 분포 = 모든 단계 도달!\n\n` +
        `✅ 진행할까요? (= 트리거 ${_maxSafeTrigger}% 초과 = 자동 진입 어려움!)`
      );
      if (!proceed) return;
    }
  } catch (e) {
    console.warn('[trigger-check] 검증 실패 (= 무시):', e);
  }
  const symbol = document.getElementById('cm-symbol').value.toUpperCase().trim();
  const startPrice = document.getElementById('cm-start-price').value;

  // 🌟 2026-06-10 v21 사장님 critical (= VELVETUSDT 시작가 silent bug 영구 차단):
  // 사장님 사례: 시작가 0.078745 (옛 strategy 데이터) vs 현재가 0.39131 = 5배 차이!
  // = 옛 시작가 silent bug = 사장님 자본 위험!
  // = 시작가 vs 현재가 차이 > 50% = confirm 강제 (= 사장님 명시 의도 확인)
  try {
    const currentPriceEl = document.getElementById('cm-mkt-price');
    const currentPriceText = currentPriceEl ? currentPriceEl.textContent : '';
    const currentPrice = parseFloat(currentPriceText.replace(/[^0-9.]/g, ''));
    const startPriceNum = parseFloat(startPrice);
    if (currentPrice > 0 && startPriceNum > 0) {
      const ratio = Math.max(currentPrice, startPriceNum) / Math.min(currentPrice, startPriceNum);
      // 🌟 2026-06-10 v22 사장님 critical = BTWUSDT 75만 배 차이 사례!
      // 차이 > 10배 = 무조건 강제 차단 (= confirm 무시 = 사장님 자본 보호 우선)
      if (ratio > 10) {
        alert(
          `🚨🚨🚨 시작가 자동 차단! (silent bug 100%!)\n\n` +
          `📌 시작가 (입력): ${startPriceNum}\n` +
          `📌 현재가 (Binance): ${currentPrice}\n` +
          `📌 차이: ${ratio.toFixed(0)}배!\n\n` +
          `🚨 시작가 vs 현재가 = 10배 이상 차이 = 100% silent bug!\n` +
          `= 사장님 자본 보호 = 무조건 차단!\n\n` +
          `💡 해결:\n` +
          `  • 시작가 옆 「💲 현재가」 버튼 클릭\n` +
          `  • 또는 = 직접 ${currentPrice} 입력`
        );
        document.getElementById('cm-submit').disabled = false;
        document.getElementById('cm-submit').textContent = editingId ? '🔄 종료 후 새로 시작' : '🚀 전략 시작';
        return;  // 강제 차단! (= confirm 무시)
      }
      if (ratio > 1.5) {
        const pctDiff = ((ratio - 1) * 100).toFixed(1);
        const sideLabel = cmState.side === 'SHORT' ? '📉 SHORT' : '📈 LONG';
        const directionHint = cmState.side === 'SHORT'
          ? (startPriceNum < currentPrice ? '⚠️ SHORT + 시작가 < 현재가 = 즉시 손실 진입!' : '⚠️ SHORT + 시작가 >> 현재가 = LIMIT 미체결!')
          : (startPriceNum > currentPrice ? '⚠️ LONG + 시작가 > 현재가 = 즉시 손실 진입!' : '⚠️ LONG + 시작가 << 현재가 = LIMIT 미체결!');
        const proceed = confirm(
          `🚨 시작가 vs 현재가 큰 차이 감지! (silent bug 가능성!)\n\n` +
          `📌 심볼: ${symbol} ${sideLabel}\n` +
          `📌 시작가 (입력): ${startPriceNum}\n` +
          `📌 현재가 (Binance): ${currentPrice}\n` +
          `📌 차이: ${pctDiff}% (= ${ratio.toFixed(2)}배 차이!)\n\n` +
          `${directionHint}\n\n` +
          `🚨 위험:\n` +
          `  • 옛 strategy 시작가 silent 재사용 가능성\n` +
          `  • 트리거 절대 도달 X = 자동 진입 X\n` +
          `  • LIMIT 주문 미체결 위험\n` +
          `  • 사장님 자본 위험!\n\n` +
          `💡 사장님 선택:\n` +
          `  • 「취소」 (추천!) = 시작가 수정 + 「현재가」 버튼 클릭\n` +
          `  • 「확인」 = 의도적 진행 (= 사장님 의도 = 옛 가격 사용)`
        );
        if (!proceed) {
          document.getElementById('cm-submit').disabled = false;
          document.getElementById('cm-submit').textContent = editingId ? '🔄 종료 후 새로 시작' : '🚀 전략 시작';
          return;
        }
      }
    }
  } catch (e) {
    console.warn('[v21] 시작가 검증 실패 (= 진행):', e);
  }

  const confirmMsg = editingId
    ? `🔄 전략 #${editingId} 수정\n\n1. 기존 미체결 주문 자동 취소\n2. 새 설정으로 ${symbol} ${cmState.side==='SHORT'?'📉 숏':'📈 롱'} 전략 시작\n\n시작가: ${fmtNum(startPrice)}\n총 자본: ${fmtNum(cmState.preview.stages.reduce((s,x)=>s+Number(x.planned_capital||0),0))} USDT\n\n진행할까요?`
    : `${symbol} ${cmState.side==='SHORT'?'📉 숏':'📈 롱'} 전략을 시작합니다.\n\n시작가: ${fmtNum(startPrice)}\n총 자본: ${fmtNum(cmState.preview.stages.reduce((s,x)=>s+Number(x.planned_capital||0),0))} USDT\n\n진행할까요? (testnet 거래소면 실거래 발생)`;
  // 📅 Fix 182: 예약은 「지금 주문이 나가지 않는다」는 걸 확인 문구에서 분명히 한다.
  const _finalMsg = scheduled
    ? `📅 ${symbol} ${cmState.side === 'SHORT' ? '📉 숏' : '📈 롱'} 전략을 「예약」합니다.\n\n`
      + `총 자본: ${fmtNum(cmState.preview.stages.reduce((s, x) => s + Number(x.planned_capital || 0), 0))} USDT\n\n`
      + `⚠️ 지금은 주문이 나가지 않습니다.\n`
      + `시스템이 운영 진입 로직(15분 정점·저점 확인 + OBV 게이트)을 감시하다가\n`
      + `조건이 맞으면 그때 1단계를 넣습니다.\n\n`
      + `· 동시보유 상한과 중복 진입은 진입 직전에 다시 확인합니다\n`
      + `· 기본 7일 후 만료되어 자동 보관 처리됩니다\n\n`
      + `예약할까요?`
    : confirmMsg;
  if (!confirm(`🏦 ${accountText(cmState.accountId)}\n\n${_finalMsg}`)) return;   // Fix 595: 어느 계정에서 주문이 나가는지
  try {
    document.getElementById('cm-submit').disabled = true;
    document.getElementById('cm-submit').textContent = editingId ? '⏳ 종료 + 재시작 중...' : '⏳ 생성 중...';

    // 수정 모드 — 기존 전략 먼저 cancel_only 로 정지
    if (editingId) {
      try {
        await api(`/strategies/${editingId}/stop`, {
          method: 'POST',
          body: { mode: 'cancel_only', reason: '수정 모드 — 새 설정으로 재시작' },
        });
        toast(`전략 #${editingId} 미체결 주문 취소 완료`, 'success');
      } catch (e) {
        // 이미 종료됐거나 주문 없으면 무시하고 계속
        console.warn('Cancel old strategy:', e.message);
      }
    }

    // 직접 입력 모드 — 이 시점에만 템플릿 1번 생성
    let templateId = cmState.templateId;
    // UX #18: 레버리지는 입력 필드에서 가져옴. 비었으면 사이드 기본값.
    const lvInpEl = document.getElementById('cm-leverage');
    const leverageFromInput = lvInpEl && lvInpEl.value ? Number(lvInpEl.value) : _defaultLeverageForSide(cmState.side);
    if (cmState.mode === 'direct') {
      const ts = new Date().toISOString().replace(/[^0-9]/g, '').slice(0, 14);
      const leverage = leverageFromInput;
      // Fix 367d (2차 반박 검증): 미리보기 때 캡처한 캐시를 보내면 그 뒤 칸에서 고친 TP1 청산 % 가 버려진다 → 제출 시 DOM 을 다시 읽는다
      const inp = (typeof _collectDirectInputs === 'function') ? _collectDirectInputs() : cmState._directInputs;
      const tpsl = (typeof _collectTpSl === 'function') ? _collectTpSl() : cmState._directTpsl;
      // 2026-05-06 사용자 보고 fix: 이전엔 TP1~5 만 전송 → 신규 strategy 의 template 에
      // TP6~10 NULL 저장됨. _collectTpSl 는 TP1~10 수집하지만 여기서 안 보내서 누락.
      // dict comprehension 으로 TP1~10 모두 동적 전송 (TP4~10 NULL 이면 그대로 NULL).
      const _tpFields = {};
      for (let n = 1; n <= 10; n++) {
        _tpFields[`tp${n}_percent`] = tpsl[`tp${n}_percent`];
        _tpFields[`tp${n}_qty_ratio`] = tpsl[`tp${n}_qty_ratio`];
      }
      const tplCreated = await api('/admin/strategy-templates', {
        method: 'POST',
        body: {
          name: `_quick_${ts}`,
          strategy_type: cmState.side === 'SHORT' ? 'DYNAMIC_SHORT' : 'DYNAMIC_LONG',
          side: cmState.side,
          leverage,
          capitals: inp.capitals,
          trigger_percents: inp.trigger_percents,
          additional_margins: inp.additional_margins,
          last_stage_trigger_percent: inp.last_stage_trigger_percent,
          ..._tpFields,  // TP1~10 모두 (TP4~10 NULL 가능)
          stop_loss_percent_of_capital: tpsl.stop_loss_percent_of_capital,
          crisis_max_loss_threshold: tpsl.crisis_max_loss_threshold,
          reentry_policy: 'manual_ready',
          // 🌟 2026-08-06 v130: cmState._triggerMode 전달 (구/OBV 구분!)
          trigger_mode: cmState._triggerMode || 'PRICE_DOWN_PCT',
        },
      });
      templateId = tplCreated.id;
    }

    // 🌟 v131 신 옵션 = 청산 후 재진입 트리거 (사장님 2026-08-09!)
    // = Backend Phase 2-B 실 로직 완성!
    // = 자본 관리 = 항상 'fixed' (세팅 그대로!) = 사장님 자율 130% 경고만!
    // = 단계별 개별 트리거 (하이브리드 = 사장님 시장 분석!)
    let _retryAfterLiqEnabled = false;
    let _retryTriggerPct = 10;
    const _capitalMgmtMode = scheduled ? 'scheduled' : 'fixed';  // Fix 182: 예약 마커
    let _retryStagePcts = {};  // 단계별 개별 override!
    try {
      const _retryEl = document.getElementById('cm-retry-after-liq-enabled');
      const _trgEl = document.getElementById('cm-retry-trigger-pct');
      if (_retryEl) _retryAfterLiqEnabled = _retryEl.checked;
      if (_trgEl) _retryTriggerPct = Number(_trgEl.value) || 10;
      // 🌟 v131 하이브리드: 단계별 개별 트리거 수집 (2~10단계!)
      for (let n = 2; n <= 10; n++) {
        const _stageEl = document.getElementById('cm-retry-trg-' + n);
        if (_stageEl && _stageEl.value && _stageEl.value.trim() !== '') {
          const _v = Number(_stageEl.value);
          if (!isNaN(_v) && _v >= 0 && _v <= 100) {
            _retryStagePcts[String(n)] = _v;
          }
        }
      }
    } catch (_e) {
      console.warn('[v131] retry-after-liq 옵션 수집 실패:', _e);
    }

    // 🔀 Fix 369 (2026-09-13): 두 「+ 새 전략」 버튼이 어느 가족을 원하는지 명시적으로 보낸다 —
    //   서버(crud.py)가 고른 템플릿의 trigger_mode 와 일치하는지 검증하고, 안 맞으면 400.
    const _familyToSend369 = (cmState._triggerMode === 'OBV_REVERSE') ? 'obv_auto' : 'legacy_manual';
    // 🗾 Fix 466: 예약일 때만 「진입 신호」를 보낸다 (예약이 아니면 서버가 400)
    const _entrySig466 = scheduled ? ((document.getElementById('cm-entry-signal') || {}).value || '') : '';
    const created = await api('/strategies', {
      method: 'POST',
      body: {
        ...(scheduled && _entrySig466 ? { entry_signal: _entrySig466 } : {}),
        exchange_account_id: cmState.accountId,
        strategy_template_id: templateId,
        symbol, side: cmState.side, start_price: startPrice,
        // UX #18: 레버리지 override (템플릿 기본값을 덮어씀)
        leverage_override: leverageFromInput,
        // 🌟 v131 신 옵션 (Backend 완성!)
        retry_after_liquidation_enabled: _retryAfterLiqEnabled,
        retry_trigger_pct: _retryTriggerPct,
        capital_management_mode: _capitalMgmtMode,
        retry_stage_trigger_pcts: _retryStagePcts,  // 하이브리드!
        family: _familyToSend369,
      },
    });
    // 🌟 v130: trigger_mode 명시 표시 = 사장님 어떤 방식인지 즉시 확인!
    // 🎯 Fix 367 (2026-09-11 사장님): 기존 방식 = 처음 방식 (TP1 +25% · 강제손절 없음) — 서버가 정한 값을 응답에서 그대로 보여준다
    const _tp367 = (created && created.tp1_pct_override != null) ? `TP1 +${Number(created.tp1_pct_override)}%` : '';
    const _fx367 = (created && created.force_sl_enabled_override === false)
      ? '강제손절 없음'
      : ((created && created.force_sl_roi_override != null) ? `강제손절 -${Number(created.force_sl_roi_override)}%` : '');
    // 🔀 Fix 369: cmState._triggerMode(요청 의도) 대신 서버가 실제로 만든 가족(created.family)을
    //   보여준다 — 감사 지적: "토스트는 OBV 라고 말하는데 실제론 기존 방식" 사고를 화면에서도 막는다.
    const _actualFamily369 = created && created.family;
    const _modeLabel = (_actualFamily369 === 'obv_auto' || (!_actualFamily369 && cmState._triggerMode === 'OBV_REVERSE'))
      ? '📊 OBV 자동 재진입'
      : `➕ 기존 방식 (처음 방식: ${[_tp367, _fx367].filter(Boolean).join(' · ') || '서버 기본'})`;
    // 🌟 v131: 청산 후 재진입 옵션 = 사장님 안내
    let _retryLabel = '';
    if (_retryAfterLiqEnabled) {
      const _stageCount = Object.keys(_retryStagePcts).length;
      const _overrides = _stageCount > 0 ? ` + ${_stageCount}단계 개별!` : '';
      _retryLabel = ` + 🔄 청산 후 재진입 (기본 ${_retryTriggerPct}%${_overrides})`;
    }
    // 📅 Fix 182: 예약이면 여기서 끝. /start 를 부르지 않아 status=WAITING 으로 남고,
    //   scheduled_entry_worker 가 운영 진입 로직 조건이 맞을 때 대신 시작한다.
    if (scheduled) {
      toast(
        `📅 전략 #${created.id} 예약 완료 — 조건 충족 시 시스템이 자동 진입합니다.`,
        'success',
      );
      closeCreateModal();
      try { refreshStrategies(); } catch (_e) {}
      return;
    }
    toast(`✅ 전략 #${created.id} 생성됨! [${_modeLabel}${_retryLabel}] 1단계 주문 발송 중...`, 'success');
    try {
      const _started = await api('/strategies/' + created.id + '/start', startOptions(_copySubs572));   // 👥 Fix 572
      toast('🚀 전략 #' + created.id + ' 시작 완료. 1단계 주문 발송됨.' + copyResultText(_started), copyResultText(_started).includes('실패') || copyResultText(_started).includes('확인 필요') ? 'warning' : 'success');
    } catch (startErr) {
      // 🌟 2026-06-09 사장님 -4412 친절화: Binance 에러 코드별 명확 안내
      const errMsg = String(startErr.message || startErr);
      let friendlyMsg = '';
      if (errMsg.includes('-4412')) {
        friendlyMsg = `🌍 Binance 지역 제한 (= 사장님 행동 X 가능)\n\n` +
          `심볼: ${symbol} | ${cmState.side}\n\n` +
          `이유 (3가지 중 1):\n` +
          `  ① 이 심볼이 사장님 지역에서 거래 차단\n` +
          `  ② VPS IP (159.65.137.250) 가 제한 지역 인식\n` +
          `  ③ API 키 futures 권한 갱신 필요\n\n` +
          `해결책:\n` +
          `  ✅ 다른 메인 심볼 시도 (BTCUSDT, ETHUSDT, SOLUSDT)\n` +
          `  ✅ Binance 웹사이트에서 = 이 심볼 거래 가능 확인\n` +
          `  ✅ 전략 #${created.id} 는 보관 처리 권장 (=⛔ 진입 실패)`;
      } else if (errMsg.includes('-2010') || errMsg.includes('-2019')) {
        friendlyMsg = `💰 잔액/마진 부족\n전략 #${created.id} = 진입 실패. 잔액 확인 후 재시도.`;
      } else if (errMsg.includes('-4061')) {
        friendlyMsg = `🔄 Position mode 불일치 (Hedge vs One-way)\n전략 #${created.id} = 진입 실패. 계정 설정 확인.`;
      } else {
        friendlyMsg = `전략 #${created.id} 생성됐지만 시작 실패\n에러: ${errMsg}\n수동으로 다시 시도하거나 보관 처리하세요.`;
      }
      toast(friendlyMsg, 'warning');
      console.error('[strategy start failed]', startErr);
    }
    closeCreateModal();
    refreshStrategies();
    refreshTemplates();
    // 🌟 2026-06-09 사장님 요청: 전략 생성 시 = 즉시 잔액 갱신 (5초 polling 기다리지 X)
    if (typeof loadBalance === 'function') loadBalance();
  } catch (e) {
    toast('전략 생성 실패: '+e.message, 'error');
    document.getElementById('cm-submit').disabled = false;
    document.getElementById('cm-submit').textContent = '🚀 전략 시작';
  }
}
