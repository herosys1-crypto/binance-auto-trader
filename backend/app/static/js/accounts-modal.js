/**
 * 거래소 계정 관리 모달 (Phase 3 단계 3o, 2026-05-15).
 *
 * - openAccountsModal / closeAccountsModal : 모달 열기/닫기
 * - renderAccountsModalBody                : 화이트리스트 토글 + 계정 테이블 렌더
 * - toggleWhitelist(enabled)               : 심볼 화이트리스트 DB 영속 토글 (즉시 반영)
 * - updateAccountLimit(accountId)          : 일일 손실 한도 인라인 수정 (prompt 기반)
 * - openCredentialsForm(accountId, isT)    : API 키 회전 + testnet ↔ mainnet 전환
 *
 * 외부 의존 (script-scope 공유):
 *   - api, toast (전역 헬퍼)
 *   - _cmWhitelistInfo, _renderWhitelistHint, _validateCurrentSymbol (cm-* 모듈)
 *   - _globalWhitelistInfo (전역 캐시)
 *   - refreshStrategies (strategies-list.js)
 */

// 2026-05-04 (P): 거래소 계정 관리 모달 — daily_loss_limit_usdt 인라인 수정.
async function openAccountsModal() {
  _copyConfirmPending = null;   // Fix 539: 새로 연 창에 지난 확인 화면을 남기지 않는다 (Codex)
  document.getElementById('accounts-modal').classList.remove('hidden');
  await renderAccountsModalBody();
}

function closeAccountsModal() {
  _copyConfirmPending = null;
  document.getElementById('accounts-modal').classList.add('hidden');
}

// 2026-06-03 신규: 모달 안에서 신규 계정 등록 폼 직접 — Swagger UI 대체.
// 사장님 다중 계정 (Sub-Account 최대 10개) 운영 + 등록 편의.
function openAddAccountForm() {
  const html = `
    <div id="add-account-form" class="mb-4 p-3 rounded border-2 border-blue-500 bg-slate-800/60">
      <h3 class="text-sm font-bold mb-2 text-blue-300">➕ 신규 거래소 계정 등록</h3>
      <p class="text-xs text-slate-400 mb-3">
        📌 사전 작업 (사장님 Binance):
        ① Sub-Account 생성 → ② API Management 에서 키 발급
        (Read + Enable Futures, IP whitelist <code class="text-yellow-300">159.65.137.250</code>)
      </p>
      <div class="grid grid-cols-1 gap-2">
        <input type="text" id="new-acc-api-key" placeholder="API Key (앞뒤 공백 X)"
          class="px-2 py-1 bg-slate-900 border border-slate-600 rounded text-white text-sm font-mono" />
        <input type="password" id="new-acc-api-secret" placeholder="API Secret"
          class="px-2 py-1 bg-slate-900 border border-slate-600 rounded text-white text-sm font-mono" />
        <div class="flex items-center gap-3">
          <label class="text-xs cursor-pointer flex items-center gap-1">
            <input type="checkbox" id="new-acc-testnet" />
            <span>testnet (보통 OFF)</span>
          </label>
          <label class="text-xs cursor-pointer flex items-center gap-1">
            <input type="checkbox" id="new-acc-hedge" checked />
            <span>Hedge mode (PR #50: 자동 검증)</span>
          </label>
          <label class="text-xs flex items-center gap-1">
            <span>일일 한도(USDT):</span>
            <input type="number" id="new-acc-daily-limit" placeholder="비움=폴백"
              class="w-20 px-1 py-0.5 bg-slate-900 border border-slate-600 rounded text-white text-xs" />
          </label>
        </div>
        <div class="flex gap-2 mt-2">
          <button onclick="submitNewAccount()" class="btn-success btn text-xs">
            ✅ 등록 (자동 검증)
          </button>
          <button onclick="cancelNewAccount()" class="btn-ghost btn text-xs">
            취소
          </button>
        </div>
        <p class="text-xs text-blue-300 mt-1">
          💡 등록 시 자동 검증 (PR #50): API key 유효성 + IP whitelist + Futures 권한 + Hedge mode 일치.
          실패 시 친절 에러로 원인 안내.
        </p>
      </div>
    </div>
  `;
  const body = document.getElementById('accounts-modal-body');
  if (body) body.insertAdjacentHTML('afterbegin', html);
}

function cancelNewAccount() {
  const form = document.getElementById('add-account-form');
  if (form) form.remove();
}

async function submitNewAccount() {
  const apiKey = document.getElementById('new-acc-api-key').value.trim();
  const apiSecret = document.getElementById('new-acc-api-secret').value.trim();
  const isTestnet = document.getElementById('new-acc-testnet').checked;
  const hedgeMode = document.getElementById('new-acc-hedge').checked;
  const dailyLimitRaw = document.getElementById('new-acc-daily-limit').value.trim();
  const dailyLimit = dailyLimitRaw ? Number(dailyLimitRaw) : null;
  if (!apiKey || apiKey.length < 10) { toast('⚠️ API Key 입력 (최소 10자)', 'error'); return; }
  if (!apiSecret || apiSecret.length < 10) { toast('⚠️ API Secret 입력 (최소 10자)', 'error'); return; }
  const body = {
    exchange_name: 'binance',
    market_type: 'usds_m_futures',
    api_key: apiKey,
    api_secret: apiSecret,
    is_testnet: isTestnet,
    hedge_mode_enabled: hedgeMode,
  };
  if (dailyLimit !== null && dailyLimit >= 0) body.daily_loss_limit_usdt = dailyLimit;
  try {
    const res = await api('/exchange-accounts', { method: 'POST', body });
    toast(`✅ 계정 #${res.id} 등록 완료 (자동 검증 + Hedge mode 동기화). 워커들이 15분 이내 자동 감지.`, 'success');
    cancelNewAccount();
    await renderAccountsModalBody();  // 목록 refresh
  } catch (e) {
    toast('등록 실패: ' + e.message, 'error');
  }
}

async function renderAccountsModalBody() {
  const body = document.getElementById('accounts-modal-body');
  // 2026-05-07 사용자 요청: 화이트리스트 운영 토글 (DB 영속, 즉시 적용)
  let whitelistHtml = '';
  try {
    const wl = await api('/admin/settings/whitelist');
    const allowedList = (wl.allowed_symbols || []).join(', ') || '(env 미설정)';
    const checked = wl.enabled ? 'checked' : '';
    const note = wl.env_configured
      ? `허용: <span class="font-mono text-green-300">${allowedList}</span>`
      : `<span class="text-yellow-400">⚠️ env 의 ALLOWED_SYMBOLS_CSV 가 비어있어 토글 켜도 무의미. .env 에 심볼 채운 후 컨테이너 재기동 필요.</span>`;
    whitelistHtml = `
      <div class="mb-4 p-3 rounded border border-slate-700 bg-slate-800/40">
        <label class="flex items-center gap-2 cursor-pointer">
          <input type="checkbox" id="wl-toggle" ${checked} onchange="toggleWhitelist(this.checked)"
                 class="w-4 h-4 cursor-pointer" />
          <span class="text-sm font-semibold">🔒 심볼 화이트리스트 적용</span>
          <span class="text-xs text-slate-400">— 체크 시 허용 심볼 외 진입 거부</span>
        </label>
        <div class="text-xs mt-1 ml-6">${note}</div>
      </div>`;
  } catch (e) {
    whitelistHtml = `<div class="mb-4 text-xs text-red-400">화이트리스트 상태 조회 실패: ${e.message}</div>`;
  }

  // 2026-06-24 사장님: 손실 한도 강제 청산 (FORCE_SL) — ROI 한도 도달 시 전량 청산 + 종료.
  // 전역 (롱/숏 독립). 롱 기본 ON -10% / 숏 기본 OFF. 기존 SL(-80~90%)과 별개 추가 안전망.
  try {
    const fsl = await api('/admin/settings/force-sl');
    const allowed = fsl.allowed_roi || [5, 10, 15, 20];
    const roiOpts = (cur) => allowed.map(v =>
      `<option value="${v}" ${Number(cur) === Number(v) ? 'selected' : ''}>-${v}%</option>`).join('');
    const sideRow = (side, cfg, emoji, label) => `
      <div class="flex items-center gap-2 mb-1">
        <input type="checkbox" id="fsl-${side}-enabled" ${cfg.enabled ? 'checked' : ''}
               onchange="saveForceSl('${side.toUpperCase()}')" class="w-4 h-4 cursor-pointer" />
        <span class="text-xs w-10">${emoji} ${label}</span>
        <select id="fsl-${side}-roi" onchange="saveForceSl('${side.toUpperCase()}')"
                class="text-xs bg-slate-900 border border-slate-600 rounded px-1 py-0.5">
          ${roiOpts(cfg.roi)}
        </select>
        <span class="text-xs text-slate-400">손실 ROI 도달 시 청산</span>
      </div>`;
    whitelistHtml += `
      <div class="mb-4 p-3 rounded border border-slate-700 bg-slate-800/40">
        <div class="text-sm font-semibold mb-2">🛑 손실 한도 강제 청산
          <span class="text-xs text-slate-400">— ROI 한도 도달 시 전량 자동 청산 + 전략 종료 (재진입 X)</span>
        </div>
        ${sideRow('long', fsl.long, '📈', '롱')}
        ${sideRow('short', fsl.short, '📉', '숏')}
        <div class="text-xs mt-1 text-slate-500">💡 기존 SL(-80~90%)과 별개 추가 안전망 · 아무 단계에서나 발동 · 가격 정보 없으면 청산 안 함.</div>
      </div>`;
  } catch (e) {
    whitelistHtml += `<div class="mb-4 text-xs text-red-400">강제 청산 설정 조회 실패: ${e.message}</div>`;
  }

  try {
    const accounts = await api('/exchange-accounts');
    if (!accounts.length) {
      body.innerHTML = whitelistHtml + `
        <div class="text-center py-8">
          <div class="text-yellow-300 mb-2">⚠️ 등록된 거래소 계정이 없습니다.</div>
          <div class="text-slate-400 text-xs mb-3">
            아래 「➕ 계정 추가」 버튼으로 등록하세요.
          </div>
          <button onclick="openAddAccountForm()" class="btn-success btn text-sm">
            ➕ 계정 추가
          </button>
        </div>`;
      return;
    }
    // 2026-06-03 신규: 각 계정의 balance + 활성 strategy 수 병렬 조회 (사장님 통합 모니터링).
    const balances = await Promise.all(accounts.map(a =>
      api(`/exchange-accounts/${a.id}/balance`).catch(() => null)
    ));
    const rows = accounts.map((a, idx) => {
      const limit = a.daily_loss_limit_usdt;
      const limitText = limit === null || limit === undefined
        ? `<span class="text-slate-400" title="settings.daily_loss_limit_usdt 폴백">global 폴백</span>`
        : Number(limit) === 0
          ? `<span class="text-red-400" title="0 = 한도 비활성">비활성</span>`
          : `<span class="text-green-400">${limit} USDT</span>`;
      const envBadge = a.is_testnet
        ? '<span class="badge badge-yellow">testnet</span>'
        : '<span class="badge badge-red">mainnet</span>';
      const activeBadge = a.is_active
        ? '<span class="badge badge-green">active</span>'
        : '<span class="badge badge-gray">inactive</span>';
      // 2026-06-03 신규: balance 정보 표시 (사장님 통합 모니터링)
      const bal = balances[idx];
      let balText, upnlText, stratText, ratioText;
      if (bal) {
        const wallet = Number(bal.total_wallet_balance || 0);
        const ourAvail = Number(bal.our_available_balance || 0);
        const reserved = Number(bal.reserved_for_strategies || 0);
        const upnl = Number(bal.total_unrealized_pnl || 0);
        const stratCount = Number(bal.active_strategy_count || 0);
        const ratio = Number(bal.margin_ratio_pct || 0);
        const availCls = ourAvail < 0 ? 'text-red-400 font-bold' : 'text-green-300';
        balText = `<span class="${availCls}" title="가용 잔액 = wallet - reserved (5단계 풀 예약 기준)">${ourAvail.toFixed(2)}</span> <span class="text-slate-500">/ ${wallet.toFixed(2)}</span>`;
        const upnlCls = upnl > 0 ? 'text-green-400' : upnl < 0 ? 'text-red-400' : 'text-slate-400';
        upnlText = `<span class="${upnlCls}">${upnl >= 0 ? '+' : ''}${upnl.toFixed(2)}</span>`;
        stratText = `<span class="text-blue-300">${stratCount}건</span> <span class="text-slate-500">(예약 ${reserved.toFixed(0)})</span>`;
        const ratioCls = ratio >= 80 ? 'text-red-400 font-bold' : ratio >= 50 ? 'text-yellow-300' : 'text-slate-400';
        ratioText = `<span class="${ratioCls}">${ratio.toFixed(1)}%</span>`;
      } else {
        balText = '<span class="text-slate-500">조회 실패</span>';
        upnlText = '<span class="text-slate-500">-</span>';
        stratText = '<span class="text-slate-500">-</span>';
        ratioText = '<span class="text-slate-500">-</span>';
      }
      // 👥 다계정 2단계 — 주 계정/서브 표시 + 복제 설정 (실제 복제 주문은 위 「👥 서브계정 복제」 스위치가 켜져야 — Fix 536)
      const roleBadge = a.is_primary
        ? '<span class="badge badge-green" title="자동매매가 주문하는 계정 (실계정 최소 id)">주 계정</span>'
        : (a.is_testnet ? '' : '<span class="badge badge-gray">서브</span>');
      const labelText = a.label ? `<div class="text-slate-300">${escapeHtml(a.label)}</div>` : '';
      return `
        <tr>
          <td class="text-xs">#${a.id} ${roleBadge}${labelText}</td>
          <td class="text-xs">${a.exchange_name}</td>
          <td>${envBadge}</td>
          <td>${activeBadge}</td>
          <td class="text-xs font-mono" title="가용 / wallet (USDT)">${balText}</td>
          <td class="text-xs font-mono">${upnlText}</td>
          <td class="text-xs">${stratText}</td>
          <td class="text-xs">${ratioText}</td>
          <td class="text-xs">${limitText}</td>
          <td class="space-x-1">
            <button class="btn-ghost btn text-xs" style="padding:4px 8px"
                    onclick="updateAccountLimit(${a.id})">✏️ 한도</button>
            <button class="btn-warning btn text-xs" style="padding:4px 8px"
                    onclick="openCredentialsForm(${a.id}, ${a.is_testnet})"
                    title="API 키 회전 + testnet ↔ mainnet 전환">🔑 키 변경</button>
          </td>
        </tr>`;
    }).join('');
    const copyPanel = await renderCopyModePanel(accounts, balances);   // Fix 539: 서브계정 따라 하기 설정은 위 패널 카드에서
    body.innerHTML = whitelistHtml + copyPanel + `
      <div class="mb-2 flex justify-between items-center">
        <span class="text-sm text-slate-300">등록된 계정 ${accounts.length}개 (최대 권장: <strong class="text-yellow-300">10개</strong> — 2vCPU/8GB 안전 한도)</span>
        <button onclick="openAddAccountForm()" class="btn-success btn text-xs">
          ➕ 계정 추가
        </button>
      </div>
      <table class="min-w-full">
        <thead>
          <tr class="text-slate-400 text-xs">
            <th class="text-left p-2">#</th>
            <th class="text-left p-2">거래소</th>
            <th class="text-left p-2">환경</th>
            <th class="text-left p-2">상태</th>
            <th class="text-left p-2" title="가용 잔액 / 전체 wallet (USDT)">잔액 (가용/wallet)</th>
            <th class="text-left p-2" title="미실현 손익 (USDT)">uPnL</th>
            <th class="text-left p-2" title="활성 strategy 수 + 5단계 풀 예약 자본">활성 / 예약</th>
            <th class="text-left p-2" title="마진 비율 (>=80% 청산 위험)">마진 %</th>
            <th class="text-left p-2">일일 손실 한도</th>
            <th class="text-left p-2">액션</th>
          </tr>
        </thead>
        <tbody>${rows}</tbody>
      </table>
      <p class="text-xs text-slate-500 mt-2">💡 잔액 조회 = 30초 캐시 (Binance accountInfo). 모달 열 때마다 갱신.</p>
      <p class="text-xs text-slate-400 mt-1">👥 서브계정 「따라 하기」 설정(비율·이름·한도)은 위 「서브계정」 칸의 계정 카드에서 합니다.</p>`;
  } catch (err) {
    body.innerHTML = whitelistHtml + `<div class="text-red-400 text-sm">계정 조회 실패: ${err.message}</div>`;
  }
}

// 2026-05-07: 화이트리스트 토글 (DB 영속, 즉시 적용)
async function toggleWhitelist(enabled) {
  try {
    const resp = await api('/admin/settings/whitelist', {
      method: 'PATCH',
      body: { enabled: !!enabled },
    });
    const status = resp.enabled ? '✅ 적용' : '⛔ 미적용';
    toast(`화이트리스트 ${status} (즉시 반영)`, 'success');
    // 새 전략 모달의 hint 갱신
    if (typeof _cmWhitelistInfo !== 'undefined') {
      _cmWhitelistInfo = {
        enabled: resp.enabled,
        allowed: new Set((resp.allowed_symbols || []).map(s => s.toUpperCase())),
      };
      if (typeof _renderWhitelistHint === 'function') _renderWhitelistHint();
      if (typeof _validateCurrentSymbol === 'function') _validateCurrentSymbol();
    }
    // 2026-05-08 v3: 전역 캐시 갱신 — 미등재만 위험 표시 정책이라 enforced 불필요
    _globalWhitelistInfo = {
      allowed: new Set((resp.allowed_symbols || []).map(s => s.toUpperCase())),
      envConfigured: resp.allowed_symbols && resp.allowed_symbols.length > 0,
    };
    refreshStrategies();  // 전략 테이블 재렌더 → 새 배지 표시
  } catch (e) {
    toast(`토글 실패: ${e.message}`, 'error');
    // 체크박스 상태 되돌리기 — 다시 렌더
    await renderAccountsModalBody();
  }
}

// 2026-06-24: 손실 한도 강제 청산 설정 저장 (DB 영속, 즉시 적용). side = 'LONG' | 'SHORT'.
async function saveForceSl(side) {
  const key = side.toLowerCase();
  const enabledEl = document.getElementById(`fsl-${key}-enabled`);
  const roiEl = document.getElementById(`fsl-${key}-roi`);
  if (!enabledEl || !roiEl) return;
  const enabled = !!enabledEl.checked;
  const roi = Number(roiEl.value);
  try {
    await api('/admin/settings/force-sl', {
      method: 'PATCH',
      body: { side, enabled, roi },
    });
    const label = side === 'LONG' ? '📈 롱' : '📉 숏';
    toast(`${label} 강제 청산 ${enabled ? `✅ ON (-${roi}%)` : '⛔ OFF'} (즉시 반영)`, 'success');
  } catch (e) {
    toast(`강제 청산 설정 실패: ${e.message}`, 'error');
    await renderAccountsModalBody();  // 상태 되돌리기
  }
}

// 👥 Fix 539 (2026-12-09 사장님 「서브계정 관리가 복잡해 내용을 쉽게 해주고 설명을 자세히 해줘」)
//   서브계정 관리를 한 칸에 모은다: 쉬운 말 한 줄 상태 · 켜기 전 점검 4가지 · 계정 카드(따라 하기·비율·이름·한도) · 자세한 설명.
//   전체 스위치는 브라우저 확인 창(confirm) 대신 화면 안에서 한 번 더 누르게 한다 — 확인 창이 막힌 브라우저에서 조용히 취소되던 일(12/09) 방지.
let _copyConfirmPending = null;   // 'on' | 'off' | null
let _copyConfirmAt = 0;
let _copyConfirmIds = '';         // 확인 화면에 보여 준 「따라 하기 켠 계정」 목록 — 보내기 직전과 다르면 켜지 않는다           // 확인 대기 시작 시각 — 60초 지나면 버린다(오래된 확인 화면으로 켜지지 않게)
const COPY_CONFIRM_MS = 60000;

function _fmtUsdt(x) {
  const n = Number(x);
  return Number.isFinite(n) ? n.toLocaleString('ko-KR', { maximumFractionDigits: 2 }) : '-';
}

function _copyStreamText(a, s) {
  if (!a.copy_enabled) return '<span class="text-slate-500">연결 안 함 (따라 하기 꺼짐)</span>';
  if (!s) return '<span class="text-slate-400">확인 중</span>';
  if (s.stream_connected === true) return '<span class="text-green-400">✅ 연결됨</span>';
  if (s.stream_connected === false) return '<span class="text-red-400">⚠️ 끊김</span> <span class="text-slate-400">— 프로그램이 자동으로 다시 연결합니다 (따라 하기를 막 켰다면 5분 안에 첫 연결)</span>';
  return '<span class="text-slate-400">확인할 수 없음</span>';
}

function _copyCard(a, bal, s, exM, maxRatio) {
  const ratioVal = a.copy_capital_ratio === null || a.copy_capital_ratio === undefined ? '' : Number(a.copy_capital_ratio);
  const ratio = Number(ratioVal);
  const wallet = bal ? _fmtUsdt(bal.total_wallet_balance) : '조회 실패';
  const size = ratio > 0
    ? (exM ? `주 계정 증거금 × ${ratio} — 예: 주 계정 ${_fmtUsdt(exM)} USDT → 이 계정 <b>${_fmtUsdt(exM * ratio)} USDT</b>` : `주 계정 증거금 × ${ratio}`)
    : '<span class="text-slate-500">비율을 넣어야 따라 할 수 있습니다</span>';
  const own = a.daily_loss_limit_usdt;
  const lim = s && s.daily_loss_limit ? `${_fmtUsdt(s.daily_loss_limit)} USDT`
    : (own !== null && own !== undefined && Number(own) > 0 ? `${_fmtUsdt(own)} USDT` : '<span class="text-yellow-300">없음</span>');
  const state = !a.is_active ? '<span class="badge badge-gray">계정 꺼짐</span>'
    : a.copy_enabled ? '<span class="badge badge-green">따라 하기 켬</span>' : '<span class="badge badge-gray">따라 하기 끔</span>';
  const ks = s && s.kill_switch ? ' <span class="badge badge-red">Kill-Switch 켜짐 — 진입 막힘</span>' : '';
  const openN = s ? s.open_children : 0;
  return `
    <div class="p-2 mb-2 rounded border border-slate-700 bg-slate-900/40 text-xs">
      <div class="flex flex-wrap justify-between gap-2 mb-1">
        <div class="text-sm"><b>#${a.id} ${escapeHtml(a.label || '서브계정')}</b> <span class="text-slate-400">· 지갑 ${wallet} USDT</span></div>
        <div>${state}${ks}</div>
      </div>
      <div class="grid gap-1" style="grid-template-columns:auto 1fr">
        <span class="text-slate-400">한 건 크기</span><span>${size}</span>
        <span class="text-slate-400">실시간 연결</span><span>${_copyStreamText(a, s)}</span>
        <span class="text-slate-400">지금 따라 연 포지션</span><span>${openN}건</span>
        <span class="text-slate-400">하루 손실 한도</span>
        <span>${lim} <button class="btn-ghost btn text-xs" style="padding:1px 6px" onclick="updateAccountLimit(${a.id})">✏️ 한도 설정</button>
          <span class="text-slate-500">— 그날 이 계정 손실이 넘으면 이 계정만 새 진입을 막습니다</span></span>
      </div>
      <div class="flex flex-wrap items-center gap-2 mt-2 pt-2 border-t border-slate-700">
        <label><input type="checkbox" id="copy-en-${a.id}" ${a.copy_enabled ? 'checked' : ''}> 주 계정 따라 하기</label>
        <span>비율 <input type="number" id="copy-ratio-${a.id}" value="${ratioVal}" min="0.0001" max="${maxRatio || 1}" step="0.0001"
               placeholder="0.5" style="width:70px;background:#0f172a;color:#e2e8f0;border:1px solid #475569;border-radius:4px;padding:2px 4px" class="text-xs"></span>
        <span class="text-slate-500">(1 = 주 계정과 같은 크기 · 0.5 = 절반 · 최대 ${maxRatio || 1})</span>
        <span>이름 <input type="text" id="copy-label-${a.id}" value="${escapeHtml(a.label || '')}" maxlength="40"
               placeholder="예: 서브1" style="width:90px;background:#0f172a;color:#e2e8f0;border:1px solid #475569;border-radius:4px;padding:2px 4px" class="text-xs"></span>
        <button class="btn-success btn text-xs" style="padding:3px 10px" onclick="saveCopySettings(${a.id})">💾 저장</button>
      </div>
    </div>`;
}

const _COPY_HELP = `
  <details class="mt-2 text-xs">
    <summary class="cursor-pointer text-blue-300">❓ 서브계정 따라 하기 — 자세한 설명 (눌러서 펼치기)</summary>
    <div class="mt-2 space-y-2 text-slate-300 leading-relaxed">
      <div><b>1. 무엇을 따라 하나요?</b><br>
        주 계정에서 프로그램이 <b>자동으로</b> 낸 첫 진입만 따라 합니다. 사람이 화면에서 만든 전략이나 직접 누른 진입은 따라 하지 않습니다.
        자동매매 전면 중단 중에는 중단 예외로 도는 가족(지금은 🔺 급등 정점 SHORT)만 진입하므로 그것만 따라 합니다.</div>
      <div><b>2. 얼마나 크게 들어가나요?</b><br>
        서브계정 증거금 = 주 계정 증거금 × 비율. 예) 주 계정 1,000 USDT · 비율 0.5 → 서브계정 500 USDT.
        단계별 계획 금액도 같은 비율로 줄고, 종목·방향·레버리지·손절·익절 설정은 주 계정과 같습니다.</div>
      <div><b>3. 언제 닫히나요?</b><br>
        서브계정 포지션은 같은 익절·손절 규칙으로 따로 움직입니다(체결가 차이로 닫히는 시점이 조금 다를 수 있음).
        주 계정 포지션이 끝나면 2분 안에 서브계정 쪽도 따라 닫습니다.</div>
      <div><b>4. 손실은 어떻게 막나요?</b><br>
        ① 건별 손절(주 계정과 같음) ② 위 「손실 한도 강제 청산」(모든 계정) ③ 주 계정 가족 손실 차단기 — 주 계정이 멈추면 서브계정의 새 진입도 멈춤
        ④ 계정별 하루 손실 한도(선택 · 카드의 ✏️ 한도 설정) — 넘으면 그 계정만 새 진입 막힘 ⑤ Kill-Switch(수동).</div>
      <div><b>5. 다른 안전장치</b><br>
        주문은 그 서브계정 키로만 나갑니다(다른 계정 키로 나가려 하면 막힘). 서브계정 손익은 주 계정 집계·차단기에 섞이지 않습니다.
        주문 없이 10분 넘게 멈춘 따라 하기가 있으면 텔레그램으로 알립니다.</div>
      <div><b>6. 끄려면?</b><br>
        전체 스위치 끄기 = 새로 따라 하기만 멈춥니다. 이미 열린 포지션은 주 계정 포지션이 끝날 때 따라 닫힙니다.
        계정 하나만 빼려면 그 카드의 「주 계정 따라 하기」 체크를 풀고 💾 저장.</div>
      <div><b>7. 돈은 얼마나 넣어 두나요?</b><br>
        서브계정 선물(USDⓈ-M) 지갑에 「한 건 크기 × 동시에 열릴 수 있는 건수(급등 정점은 최대 3)」 이상 + 손실 여유를 두세요.</div>
    </div>
  </details>`;

async function renderCopyModePanel(accounts, balances) {
  let st;
  try {
    st = await api('/exchange-accounts/copy-mode');
  } catch (e) {
    _copyConfirmPending = null;   // 상태를 못 읽으면 확인 대기도 버린다 (Codex)
    return `<div class="mb-4 text-xs text-red-400">서브계정 상태 조회 실패: ${escapeHtml(e.message)}</div>`;
  }
  if (_copyConfirmPending && Date.now() - _copyConfirmAt > COPY_CONFIRM_MS) _copyConfirmPending = null;
  const on = st.mode === 'on';
  const subs = (accounts || []).map((a, i) => ({ a, bal: balances ? balances[i] : null }))
    .filter(x => !x.a.is_primary && !x.a.is_testnet).sort((p, q) => p.a.id - q.a.id);
  const stById = {};
  (st.accounts || []).forEach(x => { stById[x.id] = x; });
  const exM = st.example_parent_margin ? Number(st.example_parent_margin) : null;
  const copying = subs.filter(x => x.a.copy_enabled && x.a.is_active && Number(x.a.copy_capital_ratio) > 0);
  let headline;
  if (!subs.length) headline = '서브계정이 없습니다 — 아래 「➕ 계정 추가」로 서브계정 키를 등록하세요(시험넷 체크 해제 · 양방향 체크).';
  else if (on && copying.length) headline = `<b class="text-purple-300">켜짐</b> — 주 계정이 자동으로 진입하면 아래 <b>${copying.length}개</b> 서브계정도 같은 종목·같은 방향으로 같이 진입합니다.`;
  else if (on) headline = '<b class="text-yellow-300">켜짐</b> — 하지만 「따라 하기」를 켠 서브계정이 없어 아무것도 따라 하지 않습니다.';
  else headline = '<b class="text-slate-300">꺼짐</b> — 새로 따라 하는 진입은 없습니다. (이미 열려 있는 따라 한 포지션은 주 계정 포지션이 끝날 때 따라 닫힙니다)';
  const streamOk = x => (stById[x.a.id] || {}).stream_connected === true;
  const checks = [
    [subs.length > 0, '① 서브계정 등록 (실계정 · 양방향)'],
    [copying.length > 0, '② 계정 카드에서 「주 계정 따라 하기」 체크 + 비율 → 💾 저장'],
    [copying.length > 0 && copying.every(streamOk), '③ 실시간 체결 연결 (②를 저장하면 5분 안에 자동)'],
    [on, '④ 전체 스위치 켜기 (이때부터 실주문)'],
  ].map(([ok, t]) => `<div>${ok ? '✅' : '⬜'} ${t}</div>`).join('');
  const cards = subs.map(x => _copyCard(x.a, x.bal, stById[x.a.id], exM, st.ratio_max)).join('');
  const notes = (st.warnings || []).filter(w => !w.includes('복제를 켠 서브계정이 없음'))
    .map(w => `<div class="text-xs text-yellow-300">⚠️ ${escapeHtml(w)}</div>`).join('');
  let switchBox;
  if (_copyConfirmPending === 'on') {
    _copyConfirmIds = (st.accounts || []).map(x => x.id).sort((p, q) => p - q).join(',');
    switchBox = `
      <div class="p-2 rounded border border-red-500 bg-red-900/20 text-xs">
        <div class="mb-1"><b>정말 켤까요?</b> 지금부터 주 계정 자동 진입마다 서브계정 <b>${copying.length}개</b>에도 <b>실주문</b>이 나갑니다.</div>
        <button class="btn-success btn text-xs" onclick="confirmCopyMode(true)">예, 켭니다</button>
        <button class="btn-ghost btn text-xs" onclick="confirmCopyMode(false)">취소</button>
      </div>`;
  } else if (_copyConfirmPending === 'off') {
    switchBox = `
      <div class="p-2 rounded border border-yellow-500 bg-yellow-900/20 text-xs">
        <div class="mb-1"><b>끌까요?</b> 새로 따라 하기만 멈추고, 이미 열린 포지션은 주 계정 포지션이 끝날 때 따라 닫힙니다.</div>
        <button class="btn-warning btn text-xs" onclick="confirmCopyMode(true)">예, 끕니다</button>
        <button class="btn-ghost btn text-xs" onclick="confirmCopyMode(false)">취소</button>
      </div>`;
  } else {
    switchBox = `<button class="btn ${on ? 'btn-ghost' : 'btn-success'} text-xs" onclick="toggleCopyMode(${on ? 'false' : 'true'})">${on ? '⏹ 전체 끄기' : '▶ 전체 켜기'}</button>`;
  }
  return `
    <div class="mb-4 p-3 rounded border ${on ? 'border-purple-500 bg-purple-900/20' : 'border-slate-700 bg-slate-800/40'}">
      <div class="flex flex-wrap justify-between items-start gap-2 mb-2">
        <div>
          <div class="text-sm font-semibold">👥 서브계정 — 주 계정 자동매매 따라 하기</div>
          <div class="text-xs mt-1">${headline}</div>
        </div>
        <div>${switchBox}</div>
      </div>
      <div class="text-xs mb-2 p-2 rounded bg-slate-900/40"><div class="text-slate-400 mb-1">시작 순서</div>${checks}</div>
      ${cards}
      ${notes}
      ${_COPY_HELP}
    </div>`;
}

async function toggleCopyMode(turnOn) {
  if (turnOn) {
    try {
      await api('/exchange-accounts/copy-mode');
    } catch (e) {
      // 경고를 못 본 채 실계정 복제를 켜지 않게 — 상태를 못 읽으면 켜지 않는다
      toast(`복제 상태 조회 실패 — 켜지 않았습니다: ${e.message}`, 'error');
      return;
    }
  }
  _copyConfirmPending = turnOn ? 'on' : 'off';
  _copyConfirmAt = Date.now();
  _copyConfirmIds = '';
  await renderAccountsModalBody();
}

async function confirmCopyMode(yes) {
  const want = _copyConfirmPending;
  const want_ids = _copyConfirmIds;
  const fresh = Date.now() - _copyConfirmAt <= COPY_CONFIRM_MS;
  _copyConfirmPending = null;
  if (yes && !fresh) {
    toast('확인 시간이 지났습니다 — 다시 눌러 주세요', 'error');
  } else if (yes && (want === 'on' || want === 'off')) {
    if (want === 'on') {
      try {
        const now = await api('/exchange-accounts/copy-mode');   // 보내기 직전에 한 번 더 — 상태를 못 읽으면 켜지 않는다 (Codex)
        const ids = (now.accounts || []).map(x => x.id).sort((p, q) => p - q).join(',');
        if (ids !== want_ids) {   // 확인 화면에서 본 계정과 지금 계정이 다르면 켜지 않는다 (Codex 2회차)
          toast('따라 하기 계정이 바뀌었습니다 — 화면을 다시 확인하고 눌러 주세요', 'error');
          await renderAccountsModalBody();
          return;
        }
      } catch (e) {
        toast(`복제 상태 조회 실패 — 켜지 않았습니다: ${e.message}`, 'error');
        await renderAccountsModalBody();
        return;
      }
    }
    try {
      await api('/exchange-accounts/copy-mode', { method: 'PUT', body: { mode: want } });
      toast(`✅ 서브계정 따라 하기 전체 ${want === 'on' ? '켬' : '끔'}`, 'success');
    } catch (err) {
      toast(`전체 스위치 실패: ${err.message}`, 'error');
    }
  }
  await renderAccountsModalBody();
}

// 👥 다계정 2단계 — 서브계정 복제 설정 저장 (서버가 주 계정·테스트넷·비율 상한을 다시 검사)
async function saveCopySettings(accountId) {
  const en = document.getElementById(`copy-en-${accountId}`);
  const ratioEl = document.getElementById(`copy-ratio-${accountId}`);
  const labelEl = document.getElementById(`copy-label-${accountId}`);
  if (!en || !ratioEl || !labelEl) return;
  const raw = ratioEl.value.trim();
  const ratio = raw === '' ? null : raw;   // 문자열 그대로 → 서버 Decimal (부동소수 오차 없음)
  if (en.checked && (ratio === null || !(Number(ratio) > 0))) {
    toast('따라 하기를 켜려면 비율을 넣어 주세요 (예: 0.5 = 주 계정의 절반)', 'error');
    return;
  }
  const label = labelEl.value.trim();
  try {
    await api(`/exchange-accounts/${accountId}/copy-settings`, {
      method: 'PATCH',
      body: { copy_enabled: !!en.checked, copy_capital_ratio: ratio, label: label === '' ? null : label },
    });
    toast(`✅ 계정 #${accountId} 저장 — 따라 하기 ${en.checked ? '켬' : '끔'} (실제 주문은 「▶ 전체 켜기」가 켜져 있을 때만)`, 'success');
  } catch (err) {
    toast(`복제 설정 실패: ${err.message}`, 'error');
  }
  await renderAccountsModalBody();
}

async function updateAccountLimit(accountId) {
  const input = prompt(
    `💼 계정 #${accountId} 일일 손실 한도 수정\n\n` +
    `USDT 금액 입력:\n` +
    `  • 양수 (예: 100) → 이 계정 전용 한도 (global 무시)\n` +
    `  • 0 → 비활성 (한도 없음, 위험)\n` +
    `  • 비워두면 global 폴백 (.env DAILY_LOSS_LIMIT_USDT 사용)`,
    ""
  );
  if (input === null) return;  // 취소
  let amount;
  if (input.trim() === "") {
    amount = null;  // global 폴백
  } else {
    amount = parseFloat(input);
    if (isNaN(amount) || amount < 0) {
      toast(`잘못된 값: ${input}. 양수 또는 빈값 (global 폴백) 입력하세요.`, 'error');
      return;
    }
  }
  try {
    await api(`/exchange-accounts/${accountId}/daily-loss-limit`, {
      method: 'PATCH',
      body: { daily_loss_limit_usdt: amount },
    });
    toast(`✅ 계정 #${accountId} 한도 갱신 완료`, 'success');
    await renderAccountsModalBody();  // 모달 다시 렌더
  } catch (err) {
    toast(`한도 갱신 실패: ${err.message}`, 'error');
  }
}

// 2026-05-07: API 키 회전 + testnet ↔ mainnet 전환 (사용자 요청).
// 흐름: 새 키/secret + 옵션으로 환경 전환 → 백엔드가 Binance 호출로 검증 → 저장.
// 환경 전환 시 활성 strategy 가 있으면 백엔드가 거부 (포지션 mismatch 방지).
async function openCredentialsForm(accountId, currentIsTestnet) {
  const apiKey = prompt(
    `🔑 계정 #${accountId} 키 변경 (1/3)\n\n` +
    `새 API key 입력 (10~200자).\n` +
    `취소하면 변경 안 됨.`,
    ""
  );
  if (!apiKey || apiKey.trim() === "") return;

  const apiSecret = prompt(
    `🔑 계정 #${accountId} 키 변경 (2/3)\n\n` +
    `새 API secret 입력 (10~200자).`,
    ""
  );
  if (!apiSecret || apiSecret.trim() === "") return;

  const envChoice = prompt(
    `🔑 계정 #${accountId} 키 변경 (3/3) — 환경\n\n` +
    `현재: ${currentIsTestnet ? 'testnet' : 'mainnet'}\n\n` +
    `다음 중 입력:\n` +
    `  • testnet → testnet 으로 (현재 mainnet 이면 전환)\n` +
    `  • mainnet → mainnet 으로 (현재 testnet 이면 전환)\n` +
    `  • 비워두면 환경 유지 (키만 회전)\n\n` +
    `※ 환경 전환은 활성 strategy 가 0건일 때만 가능.`,
    ""
  );
  if (envChoice === null) return;
  const trimmed = envChoice.trim().toLowerCase();
  let isTestnet = null;  // null = 유지
  if (trimmed === "testnet") isTestnet = true;
  else if (trimmed === "mainnet") isTestnet = false;
  else if (trimmed !== "") {
    toast(`잘못된 환경 값: ${envChoice}. testnet / mainnet / 빈값 중 입력.`, 'error');
    return;
  }

  // 최종 확인 — 환경 전환 시 강한 경고
  const willChangeEnv = isTestnet !== null && isTestnet !== currentIsTestnet;
  const confirmMsg = willChangeEnv
    ? `⚠️ 환경 전환: ${currentIsTestnet ? 'testnet' : 'mainnet'} → ${isTestnet ? 'testnet' : 'mainnet'}\n\n` +
      `백엔드가 활성 strategy 0건 확인 + 새 키로 Binance 인증 검증 후 저장합니다.\n\n진행?`
    : `🔑 키 회전 (환경 ${currentIsTestnet ? 'testnet' : 'mainnet'} 유지)\n\n진행?`;
  if (!confirm(confirmMsg)) return;

  try {
    await api(`/exchange-accounts/${accountId}/credentials`, {
      method: 'PATCH',
      body: {
        api_key: apiKey,
        api_secret: apiSecret,
        is_testnet: isTestnet,
      },
    });
    toast(`✅ 계정 #${accountId} 키 ${willChangeEnv ? '변경 + 환경 전환' : '회전'} 완료. 텔레그램 audit 발송됨.`, 'success');
    await renderAccountsModalBody();
  } catch (err) {
    toast(`키 변경 실패: ${err.message}`, 'error');
  }
}
