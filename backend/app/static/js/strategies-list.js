/**
 * Strategies list panel — refresh + archive toggle + restore (Phase 3 단계 3m, 2026-05-15).
 *
 * 「🎯 전략 인스턴스」 panel 의 모든 액션 + state.
 *
 * 함수:
 *   - toggleShowArchivedStrategies()    : localStorage 저장 + 목록 갱신
 *   - _initArchiveToggleFromStorage()    : 페이지 진입 시 체크박스 복원
 *   - restoreStrategy(id)                : archived 전략 UI 목록에 다시 표시
 *   - refreshStrategies()                : 메인 전략 목록 fetch + 카드 렌더 (~244줄)
 *   - refreshExchangeAccounts()          : (legacy no-op, 별도 카드 없음)
 *
 * State (이 모듈 소유):
 *   - _showArchivedStrategies : 「📦 보관 보기」 체크박스 상태 (localStorage 동기화)
 *
 * 외부 의존성 (script-scope 공유):
 *   - api / toast (api.js)
 *   - statusInfo / sideBadge / fmtNum / fmtQty / fmtPnL / escapeHtml /
 *     renderStageBar / renderTpBar / setMetric (helpers.js)
 *   - renderWhitelistBadge (dashboard-refresh.js)
 *   - selectStrategy / triggerNextStage / addMargin / addPosition / stopStrategy /
 *     emergencyStop / deleteStrategy / editStrategy / restartStrategy (index.html)
 *   - _computeIsolatedLiqPrice (indicators.js)
 *   - DOM: #strategies-tbody, #show-archived, #metric-active*, #metric-active-symbols
 */

// refreshExchangeAccounts — legacy no-op (별도 카드 없음, 시스템 카드 detail 표시).
async function refreshExchangeAccounts() {
  try {
    await api('/exchange-accounts');
  } catch (err) { /* 무시 */ }
}

// 2026-06-01 (사장님 요구): 전략 인스턴스 행 아래 Binance 실데이터 인라인 비교 표시.
// account_id 별 snapshot 캐시 — refreshStrategies() 가 동시 fetch 후 _binanceCompareRow 가 읽음.
// Backend 30초 캐시 + Frontend in-memory cache → API 부담 최소화.
let _binancePositionsCache = {};  // { [accountId]: { fetched_at, positions, positions_by_side } }

// 🚨 Fix 397 (2026-09-23): 헤지 모드에서 **방향까지** 맞춰 거래소 포지션을 찾는다.
//   사장님 화면(#4564 AGTUSDT LONG, 실제 증거금 610)이 「10/1700 · ROI +148%」로 나왔다.
//   같은 종목 S4 SHORT(#4549, 증거금 10.23)가 종목 키를 덮어써 분모가 10 이 된 것.
//   백엔드가 주는 positions_by_side("SYM|SIDE")를 먼저 보고, 옛 종목 키는 방향이 같을 때만 쓴다.
function _bnPosFor(s) {
  const acct = _binancePositionsCache[s.exchange_account_id];
  if (!acct) return null;
  const sym = (s.symbol || '').toUpperCase();
  const side = (s.side || '').toUpperCase();
  const bySide = acct.positions_by_side || {};
  if (bySide[sym + '|' + side]) return bySide[sym + '|' + side];
  const legacy = (acct.positions || {})[sym];
  if (!legacy) return null;
  const legacySide = (legacy.position_side || legacy.side || '').toUpperCase();
  if (side && legacySide && legacySide !== side) return null;   // 반대 다리 = 없는 것으로 본다
  return legacy;
}

async function _fetchBinancePositionsForAccounts(accountIds) {
  if (!accountIds || accountIds.length === 0) return;
  const uniqueIds = [...new Set(accountIds)];
  // 2026-06-05 사장님 진단: Binance 비교 행이 사장님 화면에 안 보이는 문제.
  // 로깅 강화 — fetch 성공/실패/포지션 수 모두 console 에 기록.
  console.log(`[binance-compare] fetch accounts:`, uniqueIds);
  await Promise.all(uniqueIds.map(async (id) => {
    try {
      const data = await api(`/exchange-accounts/${id}/binance-positions`);
      _binancePositionsCache[id] = data;
      const posCount = Object.keys(data.positions || {}).length;
      console.log(`[binance-compare] account=${id} ✅ fetched ${posCount} positions, fetched_at=${data.fetched_at}`);
    } catch (e) {
      console.warn(`[binance-compare] account=${id} ❌ fetch fail:`, e.message || e);
    }
  }));
}

// 우리 행 1줄 + 그 아래 Binance 비교 1줄 (colspan=9). Binance UI 컬럼명 동일.
// 2026-06-02 보강: 우리 DB vs Binance 차이 자동 감지 → 차이 발견 시 빨강 배경 + ⚠ 강조.
// 임계 = sync_health_monitor 와 동일 (수량 1%, 진입가 0.1%, uPnL 1 USDT).
function _binanceCompareRow(s) {
  const acctData = _binancePositionsCache[s.exchange_account_id];
  if (!acctData) {
    // 2026-06-05 사장님 진단: cache 비어 있는 이유 명확 표시 (단순 "로딩 중..." 보다 진단 도움)
    return `<tr class="bg-yellow-900/30 border-l-4 border-yellow-500"><td colspan="9" class="text-xs text-yellow-300 py-0 px-3">📊 Binance 비교: ⏳ 데이터 로딩 중 또는 API 호출 실패 (account=${s.exchange_account_id}) — F12 Console 확인</td></tr>`;
  }
  const bp = _bnPosFor(s);          // 🚨 Fix 397 방향까지 일치
  const ts = acctData.fetched_at
    ? new Date(acctData.fetched_at).toLocaleTimeString('ko-KR', { hour: '2-digit', minute: '2-digit', second: '2-digit', hour12: false })
    : '-';
  // CASE A: Binance 에 포지션 없음 — 우리 DB 와 큰 차이 (가장 위험)
  if (!bp) {
    return `<tr class="bg-red-900/40 border-l-4 border-red-500">
      <td colspan="9" class="text-xs py-0 px-3 font-mono">
        <span class="text-red-300 font-bold">📊 Binance: ⚠ 거래소에 포지션 없음 — 큰 차이!</span>
        <span class="text-slate-400 ml-3">(우리 DB 만 있음 — 청산됐거나 다른 계정)</span>
        <span class="text-slate-500 ml-3">⏱ ${ts}</span>
      </td>
    </tr>`;
  }
  // CASE B: 양쪽 다 있음 — 필드별 차이 계산
  const ourQty = Number(s.current_position_qty || 0);
  const ourEntry = Number(s.avg_entry_price || 0);
  const ourUpnl = Number(s.unrealized_pnl || 0);
  const bnQty = Number(bp.size);
  const bnEntry = Number(bp.entry_price);
  const bnUpnl = Number(bp.unrealized_pnl);

  // sync_health_monitor 와 동일 임계
  const qtyDiffPct = ourQty !== 0 ? Math.abs((ourQty - bnQty) / ourQty * 100) : (bnQty !== 0 ? 100 : 0);
  const entryDiffPct = ourEntry > 0 ? Math.abs((ourEntry - bnEntry) / ourEntry * 100) : 0;
  const upnlDiff = Math.abs(ourUpnl - bnUpnl);
  const qtyMismatch = qtyDiffPct > 1.0;       // 수량 1% 이상 차이
  const entryMismatch = entryDiffPct > 0.1;   // 진입가 0.1% 이상 차이
  const upnlMismatch = upnlDiff > 1.0;        // 미실현 1 USDT 이상 차이
  const mismatchCount = (qtyMismatch?1:0) + (entryMismatch?1:0) + (upnlMismatch?1:0);
  const hasAnyMismatch = mismatchCount > 0;

  const roi = Number(bp.roi_pct);
  const upnl = Number(bp.unrealized_pnl);
  const roiCls = roi > 0 ? 'pos' : roi < 0 ? 'neg' : 'text-slate-400';
  const upnlSign = upnl >= 0 ? '+' : '';
  const roiSign = roi >= 0 ? '+' : '';
  const marginDisp = bp.margin ? `${Number(bp.margin).toFixed(2)} USDT` : '-';

  // 배경 + 헤더 — 차이 있으면 빨강, 없으면 회색 + ✓
  const rowBg = hasAnyMismatch ? 'bg-red-900/30 border-l-4 border-red-500' : 'bg-slate-900/40';
  const header = hasAnyMismatch
    ? `<span class="text-red-400 font-bold" title="차이 ${mismatchCount}건 — 호버로 우리 DB 값 확인">📊 Binance: ⚠ 차이 ${mismatchCount}건</span>`
    : `<span class="text-cyan-400 font-semibold">📊 Binance:</span> <span class="text-green-400 text-xs">✓ 일치</span>`;

  // 필드별 강조 — 차이 있는 필드만 빨강 + ⚠ + tooltip 으로 우리 DB 값
  const sizeCls = qtyMismatch ? 'text-red-400 font-bold' : (upnl>=0?'pos':'neg');
  const sizeWarn = qtyMismatch ? `<span class="text-red-400 ml-1" title="우리 DB: ${ourQty} (차이 ${qtyDiffPct.toFixed(1)}%)">⚠</span>` : '';
  const entryCls = entryMismatch ? 'text-red-400 font-bold' : 'text-slate-200';
  const entryWarn = entryMismatch ? `<span class="text-red-400 ml-1" title="우리 DB: ${ourEntry} (차이 ${entryDiffPct.toFixed(3)}%)">⚠</span>` : '';
  const pnlCls = upnlMismatch ? 'text-red-400 font-bold' : roiCls;
  const pnlWarn = upnlMismatch ? `<span class="text-red-400 ml-1" title="우리 DB: ${ourUpnl.toFixed(2)} USDT (차이 ${upnlDiff.toFixed(2)} USDT)">⚠</span>` : '';

  // 🌟 2026-08-25 Fix 76 초 컴팩트 (사장님 「한 화면 나오게」!):
  // 정상 (mismatchCount=0) 시 = 별도 행 렌더 skip! → 우리 행 PnL 셀 ✓ 초록 칩 (getBinanceHealthChip) 로 대체!
  // mismatch 시에만 = 옛 4열 상세 렌더 (빨강/노랑 배경 유지 = 사장님 경고 즉시 인지!)
  if (!hasAnyMismatch) return '';
  // 2026-06-08 revert (사장님): PR #141/#142 의 white-space:normal 제거.
  // 사장님 = "세로는 기존방식으로 그냥둬 지금보다 기존ui가 좋아" = 한 줄 UI 복원.
  return `<tr class="${rowBg}">
    <td colspan="9" class="text-xs text-slate-300 py-0 px-3 font-mono">
      ${header}
      <span class="text-slate-500 ml-2">Size</span> <span class="${sizeCls}">${bp.size}</span>${sizeWarn}
      <span class="text-slate-600">|</span>
      <span class="text-slate-500">Entry</span> <span class="${entryCls}">${bp.entry_price}</span>${entryWarn}
      <span class="text-slate-600">|</span>
      <span class="text-slate-500">BE</span> ${bp.break_even_price}
      <span class="text-slate-600">|</span>
      <span class="text-slate-500">Mark</span> ${bp.mark_price}
      <span class="text-slate-600">|</span>
      <span class="text-slate-500">Margin</span> ${marginDisp} <span class="text-slate-500" style="font-size:var(--font-sm)">(${bp.margin_mode})</span>
      <span class="text-slate-600">|</span>
      <span class="text-slate-500">PNL</span> <span class="${pnlCls}">${upnlSign}${upnl.toFixed(2)} USDT</span>${pnlWarn}
      <span class="${roiCls}">(${roiSign}${roi.toFixed(2)}%)</span>
      <span class="text-slate-500 ml-3" title="Binance 호출 시각 (30초 캐시)">⏱ ${ts}</span>
    </td>
  </tr>`;
}

// 🌟 2026-08-25 Fix 76 초 컴팩트 (사장님 「한 화면 나오게」!):
// _binanceCompareRow 가 healthy 시 skip = 우리 행 PnL 셀에 ✓/⚠ 칩만 노출.
// mismatch = 여전히 아래 상세 행 렌더 (빨강 유지!) + 여기 ⚠ 칩 = 이중 경고.
function _binanceHealthChip(s) {
  const acctData = _binancePositionsCache[s.exchange_account_id];
  if (!acctData) return '';
  const bp = _bnPosFor(s);          // 🚨 Fix 397 방향까지 일치
  if (!bp) {
    // 우리 DB만 있음 = 큰 차이 = 빨강 ⚠
    return ` <span title="⚠ Binance 거래소에 포지션 없음 — 큰 차이! (아래 빨강 상세 행 확인)" style="display:inline-block;background:#7f1d1d;color:#fecaca;padding:0 4px;border-radius:3px;font-size:9px;margin-left:3px;vertical-align:middle">⚠</span>`;
  }
  const ourQty = Number(s.current_position_qty || 0);
  const ourEntry = Number(s.avg_entry_price || 0);
  const ourUpnl = Number(s.unrealized_pnl || 0);
  const bnQty = Number(bp.size);
  const bnEntry = Number(bp.entry_price);
  const bnUpnl = Number(bp.unrealized_pnl);
  const qtyDiffPct = ourQty !== 0 ? Math.abs((ourQty - bnQty) / ourQty * 100) : (bnQty !== 0 ? 100 : 0);
  const entryDiffPct = ourEntry > 0 ? Math.abs((ourEntry - bnEntry) / ourEntry * 100) : 0;
  const upnlDiff = Math.abs(ourUpnl - bnUpnl);
  const mismatchCount = (qtyDiffPct > 1.0 ? 1 : 0) + (entryDiffPct > 0.1 ? 1 : 0) + (upnlDiff > 1.0 ? 1 : 0);
  const ts = acctData.fetched_at
    ? new Date(acctData.fetched_at).toLocaleTimeString('ko-KR', { hour: '2-digit', minute: '2-digit', second: '2-digit', hour12: false })
    : '-';
  if (mismatchCount === 0) {
    return ` <span title="✓ Binance 일치 (⏱ ${ts})" style="display:inline-block;background:#064e3b;color:#6ee7b7;padding:0 3px;border-radius:3px;font-size:9px;margin-left:3px;vertical-align:middle">✓</span>`;
  }
  return ` <span title="⚠ Binance 차이 ${mismatchCount}건 — 아래 빨강 상세 행 확인 (⏱ ${ts})" style="display:inline-block;background:#7f1d1d;color:#fecaca;padding:0 4px;border-radius:3px;font-size:9px;margin-left:3px;vertical-align:middle">⚠${mismatchCount}</span>`;
}

// 2026-05-06 (C-full Step 3): archived 보기 토글. localStorage 저장.
let _showArchivedStrategies = localStorage.getItem('show_archived_strategies') === 'true';

// 🩹 Fix 395 (2026-09-23): 「종료 숨김」을 끄면 화면이 멈추던 것.
//   사장님 화면: 전체 1,816건. 끄면 그 전부를 `tbody.innerHTML` 한 번에 그려서
//   (행마다 배지·셀렉트·버튼 여러 개) 브라우저가 「페이지가 응답하지 않음」으로 갔다.
//   해법 = 한 번에 그리는 행 수를 끊고 「더 보기」로 늘린다. 진행 중(49건)은 그대로 다 보인다.
const STRATEGY_ROW_LIMIT = 200;        // 한 번에 그릴 최대 행 (Claude가 정함)
let _strategyRowLimit = STRATEGY_ROW_LIMIT;

function showMoreStrategies(step) {
  _strategyRowLimit = step ? _strategyRowLimit + step : Number.MAX_SAFE_INTEGER;
  refreshStrategies();
}

function onHideTerminatedChange() {
  _strategyRowLimit = STRATEGY_ROW_LIMIT;   // 토글할 때마다 상한을 되돌린다 (다시 멈추지 않게)
  refreshStrategies();
}

function toggleShowArchivedStrategies() {
  // 체크박스 직접 클릭 (DOM 이벤트) 시 호출 — 체크박스 state 가 source of truth.
  const cb = document.getElementById('show-archived');
  _showArchivedStrategies = cb ? cb.checked : !_showArchivedStrategies;
  localStorage.setItem('show_archived_strategies', _showArchivedStrategies ? 'true' : 'false');
  refreshStrategies();
}

// 페이지 로드 시 체크박스 상태 복원 (showDashboard 후 호출).
function _initArchiveToggleFromStorage() {
  const cb = document.getElementById('show-archived');
  if (cb) cb.checked = _showArchivedStrategies;
}

async function restoreStrategy(id) {
  if (!confirm(`↻ 전략 #${id} 복원\n\narchive 상태 → UI 목록에 다시 표시.\nstatus 그대로 유지 (여전히 종료 상태).\n\n진행할까요?`)) return;
  try {
    const r = await api(`/strategies/${id}/restore`, { method: 'POST' });
    toast(r.message || `전략 #${id} 복원 완료`, 'success');
    refreshStrategies();
  } catch (e) { toast('복원 실패: ' + e.message, 'error'); }
}

// 2026-06-03 신규: 정렬 dropdown 변경 시 호출 — localStorage 저장 + 즉시 재정렬
function onStrategiesSortChange() {
  const sel = document.getElementById('strategies-sort-by');
  if (sel) {
    localStorage.setItem('strategies_sort_by', sel.value);
    refreshStrategies();  // 즉시 재정렬 표시
  }
}

// 2026-06-03 신규: 계정별 필터 dropdown 변경 시 호출 — 다중 Sub-Account 운영 시
function onStrategiesAccountFilterChange() {
  const sel = document.getElementById('strategies-account-filter');
  if (sel) {
    localStorage.setItem('strategies_account_filter', sel.value);
    refreshStrategies();
  }
}

// 2026-06-03 신규: 전역 strategies 인덱스 (id → strategy) — 「최근 활동」 카드의 계정 필터용.
// refreshStrategies 가 매번 갱신. 다른 모듈 (dashboard-refresh) 이 활용.
window._strategiesById = {};

async function refreshStrategies() {
  try {
    const url = '/strategies' + (_showArchivedStrategies ? '?include_archived=true' : '');
    const data = await api(url);
    // 🚨 Fix 201 (2026-08-28 사장님): 「가격은 넘었는데 왜 안 들어가지?」를 화면에서 보이게.
    //   차단 사유는 Redis 와 로그에 정확히 남고 있었는데 화면에 없어서,
    //   사장님이 물어보셔야만 알 수 있었다 (#1637 AKEUSDT 실사례).
    //   목록과 **별도 호출**이라 실패해도 목록은 그대로 뜬다 (fail-safe).
    try {
      const br = await api('/strategies/block-reasons');
      window.__BLOCK_REASONS = (br && br.items) || {};
    } catch (_e) {
      window.__BLOCK_REASONS = window.__BLOCK_REASONS || {};
    }

    // 🌟 Fix 301: 재진입 대기 목록 — 이것도 **별도 호출**이라 실패해도 목록은 뜬다
    refreshReentryWatchlist();
    // 인덱스 갱신 (activity 필터용)
    window._strategiesById = {};
    for (const s of data) {
      window._strategiesById[s.id] = s;
    }
    const active = data.filter(s => !TERMINAL_STATUSES.includes((s.status || '').toUpperCase()) && !s.is_archived);
    let totalUnrealized = 0;
    let totalRealized = 0;    // 🚨 Fix 306
    let totalMarginUsed = 0;  // 마진 합 = sum(capital / leverage) — 사용자 실제 사용 자본
    active.forEach(s => {
      const pnl = Number(s.unrealized_pnl || 0);
      const cap = Number(s.total_capital || 0);
      const lev = Number(s.leverage || 1) || 1;
      totalUnrealized += pnl;
      totalRealized += Number(s.realized_pnl || 0);
      if (cap > 0 && lev > 0) totalMarginUsed += cap / lev;
    });
    // ═══════════════════════════════════════════════════════════════════
    // 🚨 Fix 306 (2026-09-03 사장님 「손실 그래도 계산되어야 하는거 아닌가?」)
    //
    //   여기는 **미실현만** 합산하고 있었다. Fix 304(단계마다 10 USDT 남기고
    //   청산)를 켜면 단계가 넘어갈 때마다 손실이 **실현**되는데, 새 단계의
    //   미실현은 0 에서 다시 시작한다.
    //   → 이미 잃은 돈이 화면에서 사라져 「손실이 없다」로 보인다.
    //
    //   실현 + 미실현을 합쳐야 그 전략에서 실제로 얼마를 잃었는지가 보인다.
    //   `realized_pnl` 은 API 응답에 이미 있었는데(strategy 스키마) 화면이
    //   한 번도 읽지 않았다.
    // ═══════════════════════════════════════════════════════════════════
    const totalNetPnl = totalRealized + totalUnrealized;
    // 전체 ROI % = 총 USD 손익 / 총 마진 x 100 (사용자 실제 자본 대비 수익률)
    const overallRoiPct = totalMarginUsed > 0 ? (totalNetPnl / totalMarginUsed * 100) : 0;

    setMetric('active', active.length + '건',
      active.length === 0 ? '진행 중인 전략 없음' : `전체 ${data.length}건 중`,
      active.length === 0 ? 'gray' : 'green');

    // 🌟 2026-06-09 v3: 전략 활성률 진행바 (active/total)
    const activeBar = document.getElementById('active-progress-bar');
    if (activeBar) {
      const ratio = data.length > 0 ? (active.length / data.length * 100) : 0;
      activeBar.style.width = ratio + '%';
    }

    // 2026-06-08 사장님 요구: 「🎯 전략 인스턴스」 헤더 옆에 활성 건수 표시
    const _activeCountEl = document.getElementById('strategies-active-count');
    if (_activeCountEl) _activeCountEl.textContent = `(${active.length}건)`;

    // Fix 306: 표시 기준을 「실현 + 미실현」으로 바꾼다.
    //   미실현만 보면, 단계 청산으로 확정된 손실이 화면에서 사라진다.
    const pnlSig = totalNetPnl > 0 ? 'green' : totalNetPnl < 0 ? 'red' : 'gray';
    const pnlEl = document.getElementById('metric-pnl');
    const roiSign = overallRoiPct > 0 ? '+' : '';
    // 실현분이 있으면 내역을 함께 보여준다 (얼마가 이미 확정됐는지)
    const _realizedNote = Math.abs(totalRealized) >= 0.01
      ? ` <span class="text-xs font-normal text-slate-400">실현 ${fmtPnL(totalRealized)} + 미실현 ${fmtPnL(totalUnrealized)}</span>`
      : '';
    pnlEl.innerHTML = `${fmtPnL(totalNetPnl)} USDT <span class="text-xs font-normal">(${roiSign}${overallRoiPct.toFixed(2)}%)</span>${_realizedNote}`;
    pnlEl.className = 'card-metric-value card-metric-value-xl ' + (totalNetPnl > 0 ? 'pos' : totalNetPnl < 0 ? 'neg' : '');
    setSignal('card-pnl', pnlSig);

    // 🌟 2026-06-09 v3: PNL 카드 = 의미 색상 border 동적 적용 (pos/neg/neutral)
    const pnlCard = document.getElementById('card-pnl');
    if (pnlCard) {
      pnlCard.classList.remove('card-pnl-pos','card-pnl-neg','card-pnl-neutral');
      pnlCard.classList.add(totalNetPnl > 0 ? 'card-pnl-pos' : totalNetPnl < 0 ? 'card-pnl-neg' : 'card-pnl-neutral');
    }

    const tbody = document.getElementById('strategies-tbody');
    if (data.length === 0) {
      tbody.innerHTML = '<tr><td colspan="9" class="text-center text-slate-500 py-3 text-xs">전략 없음</td></tr>';
      return;
    }

    // 위험 신호 감지 (청산 임박, 손절 종료, 크라이시스 모드, STOPPING 갇힘, 수동 청산 요청)
    const danger = data.find(s => ['LIQUIDATION_IMMINENT', 'KILL_SWITCH_TRIGGERED'].includes((s.status || '').toUpperCase()));
    const crisisActive = data.find(s => s.crisis_mode_triggered_at && !TERMINAL_STATUSES.includes((s.status || '').toUpperCase()));
    // 2026-05-21 Phase 2: MANUAL_CLEANUP_REQUIRED — 사장님 명시적 처리 대기 (최고 우선순위).
    const manualCleanup = data.find(s => (s.status || '').toUpperCase() === 'MANUAL_CLEANUP_REQUIRED');
    // 2026-05-21 Phase 1: STOPPING 갇힘 감지 (#77/#78 재발 방지) — 5분 초과 시 표시.
    const stuckStopping = data.find(s => {
      if ((s.status || '').toUpperCase() !== 'STOPPING') return false;
      if (!s.updated_at) return false;
      const ageMs = Date.now() - new Date(s.updated_at).getTime();
      return ageMs >= STOPPING_STUCK_THRESHOLD_MS;
    });
    if (danger) {
      showAlert(`전략 #${danger.id} ${danger.symbol} ${danger.side} — 즉시 확인 필요`, statusInfo(danger.status).ko);
    } else if (manualCleanup) {
      showAlert(
        `🆘 수동 청산 요청: 전략 #${manualCleanup.id} ${manualCleanup.symbol} ${manualCleanup.side}`,
        `시스템이 자동 청산하지 못해 사장님 직접 처리 대기 중. 거래소 UI 에서 직접 청산 후 「✅ 처리 완료」 클릭 필요. TP/SL 평가 차단됨.`
      );
    } else if (stuckStopping) {
      const ageMin = Math.floor((Date.now() - new Date(stuckStopping.updated_at).getTime()) / 60000);
      showAlert(
        `🔴 종료 갇힘: 전략 #${stuckStopping.id} ${stuckStopping.symbol} ${stuckStopping.side} — ${ageMin}분째 STOPPING`,
        `emergency_close 실패 후 정지 — 곧 MANUAL_CLEANUP_REQUIRED 전환됨. 「🛑 긴급 종료」 재시도 또는 거래소 UI 직접 청산.`
      );
    } else if (crisisActive) {
      const stage2 = !!crisisActive.crisis_first_tp_done_at;
      const detail = stage2
        ? `Stage 2 보호 활성 — 트레일링 -5% + 빠른 손절 -1% 동작 중. 최대 손실: ${fmtNum(crisisActive.max_loss_pct)}% / 피크 후 PnL 추적 중.`
        : `Stage 1 — TP1 임계 +5% 활성. 최대 손실: ${fmtNum(crisisActive.max_loss_pct)}% 도달했으니 회복 시 빠른 익절 예정.`;
      showAlert(`🚨 크라이시스 모드 활성 — 전략 #${crisisActive.id} ${crisisActive.symbol} ${crisisActive.side}`, detail);
    } else {
      hideAlert();
    }

    // 2026-06-03 신규: 계정별 dropdown 동적 채움 + localStorage 복원
    const accountFilter = localStorage.getItem('strategies_account_filter') || 'all';
    const accSelEl = document.getElementById('strategies-account-filter');
    if (accSelEl) {
      const uniqAccIds = [...new Set(data.map(s => s.exchange_account_id).filter(Boolean))].sort((a,b)=>a-b);
      // 옵션 재구성 (전체 + 각 계정)
      const curVal = accSelEl.value || accountFilter;
      accSelEl.innerHTML = `<option value="all">전체 (${data.length}건)</option>` +
        uniqAccIds.map(id => {
          const cnt = data.filter(s => s.exchange_account_id === id).length;
          return `<option value="${id}">${escapeHtml(accountText(id))} (${cnt}건)</option>`;
        }).join('');
      // 선택값 복원
      accSelEl.value = uniqAccIds.includes(Number(curVal)) || curVal === 'all' ? curVal : 'all';
    }
    // 계정 필터 적용
    let filteredByAccount = data;
    if (accountFilter !== 'all') {
      filteredByAccount = data.filter(s => String(s.exchange_account_id) === String(accountFilter));
    }

    // 종료된 전략 숨김 토글
    const hideTerm = document.getElementById('hide-terminated')?.checked;
    let visible = filteredByAccount;
    if (hideTerm) visible = filteredByAccount.filter(s => !TERMINAL_STATUSES.includes((s.status || '').toUpperCase()));
    const hiddenCount = filteredByAccount.length - visible.length;
    if (visible.length === 0 && hiddenCount > 0) {
      tbody.innerHTML = `<tr><td colspan="9" class="text-center text-slate-500 py-3 text-xs">진행 중인 전략 없음 (종료 ${hiddenCount}건 숨김)</td></tr>`;
      return;
    }

    // 2026-06-03 신규: 사장님 정렬 옵션 — localStorage 저장. 위험 strategy 우선 확인 가능.
    const sortBy = localStorage.getItem('strategies_sort_by') || 'default';
    const _selSort = document.getElementById('strategies-sort-by');
    if (_selSort && _selSort.value !== sortBy) _selSort.value = sortBy;
    const _slProgress = (s) => {
      const cap = Number(s.total_capital || 0);
      const slPct = Number(s.stop_loss_percent_of_capital || 0);
      const pnl = Number(s.unrealized_pnl || 0);
      const slThr = (cap > 0 && slPct > 0) ? cap * slPct / 100 : 0;
      return (slThr > 0 && pnl < 0) ? (Math.abs(pnl) / slThr * 100) : 0;
    };
    // 🌟 2026-06-09 v12-7 사장님 「마진율순 + 실투입 합계 정렬」 신 옵션
    // 🚨 2026-07-17 v96 사장님 critical fix: Binance 실 margin 우선!
    // 옛 silent bug: 계산 (qty × avg / lev) = initial margin = 「증거금 추가」 반영 X!
    // 신 v96: Binance API isolatedMargin 우선 = 사장님 「증거금 추가」 자동 반영!
    const _positionMargin = (s) => {
      const _bnPos = _bnPosFor(s);     // 🚨 Fix 397 방향까지 일치
      const _bnMargin = _bnPos ? Number(_bnPos.margin || 0) : 0;
      if (_bnMargin > 0) return _bnMargin;  // Binance 실 = 우선!
      // fallback = initial margin (Binance 데이터 없을 때!)
      const qty = Math.abs(Number(s.current_position_qty || 0));
      const avg = Number(s.last_avg_entry_price || s.avg_entry_price || 0);
      const lev = Number(s.leverage || 1);
      return (qty > 0 && avg > 0 && lev > 0) ? (qty * avg / lev) : 0;
    };
    const _marginRatio = (s) => {
      const cap = Number(s.total_capital || 0);
      const lev = Number(s.leverage || 1);
      const planned = (cap > 0 && lev > 0) ? cap / lev : 0;
      const position = _positionMargin(s);
      return planned > 0 ? (position / planned * 100) : 0;
    };
    // 🎨 2026-06-10 v32 사장님 critical fix: ROI 정렬 client-side 직접 계산
    // 옛 v31 silent bug: backend roi_pct NULL = 모두 0 정렬 = ID 순서 = 이상!
    // 신 v32: positionRoi = pnl / positionMargin x 100 (= 사장님 사진 ROI 와 동일!)
    const _positionRoi = (s) => {
      const pnl = Number(s.unrealized_pnl || 0);
      const pmargin = _positionMargin(s);
      // position 없으면 = 0 (= 정렬 가장 아래로)
      return pmargin > 0 ? (pnl / pmargin * 100) : 0;
    };
    const sorted = [...visible].sort((a, b) => {
      const aTerm = TERMINAL_STATUSES.includes((a.status || '').toUpperCase()) ? 1 : 0;
      const bTerm = TERMINAL_STATUSES.includes((b.status || '').toUpperCase()) ? 1 : 0;
      // 활성 우선 (항상)
      if (aTerm !== bTerm) return aTerm - bTerm;
      // 사장님 선택 정렬
      switch (sortBy) {
        case 'sl_progress_desc': return _slProgress(b) - _slProgress(a);  // 🚨 SL 임박
        case 'pnl_asc': return Number(a.unrealized_pnl || 0) - Number(b.unrealized_pnl || 0);  // 📉 손실 큰 순 (USDT)
        case 'pnl_desc': return Number(b.unrealized_pnl || 0) - Number(a.unrealized_pnl || 0);  // 📈 이익 큰 순 (USDT)
        // 🎨 2026-06-10 v32 fix: ROI 정렬 = client-side _positionRoi 사용 (= 사장님 사진과 동일!)
        case 'roi_asc': return _positionRoi(a) - _positionRoi(b);  // 📉 손실율 큰 순 (%)
        case 'roi_desc': return _positionRoi(b) - _positionRoi(a);  // 📈 이익율 큰 순 (%)
        case 'margin_ratio_desc': return _marginRatio(b) - _marginRatio(a);  // 💯 마진율 (= 진입률 %) 큰 순
        case 'position_margin_desc': return _positionMargin(b) - _positionMargin(a);  // 🔒 실 투입 USDT 큰 순
        case 'stage_desc': return (b.current_stage || 0) - (a.current_stage || 0);  // 📊 단계 많은 순
        case 'created_desc': return new Date(b.created_at || 0) - new Date(a.created_at || 0);
        case 'created_asc': return new Date(a.created_at || 0) - new Date(b.created_at || 0);
        default: return b.id - a.id;  // 기본
      }
    });

    // 2026-06-01 (사장님 요구): 비활성 종료 행은 Binance 비교 X. active 만 fetch.
    // 표시될 strategies 중 active 의 account_id 모음 → 병렬 fetch (Backend 30초 캐시).
    const activeAccountIds = sorted
      .filter(s => !TERMINAL_STATUSES.includes((s.status || '').toUpperCase()))
      .map(s => s.exchange_account_id)
      .filter(Boolean);
    await _fetchBinancePositionsForAccounts(activeAccountIds);

    // 🩹 Fix 395: 상한까지만 그린다 (나머지는 「더 보기」).
    const _totalRows = sorted.length;
    const _rows = _totalRows > _strategyRowLimit ? sorted.slice(0, _strategyRowLimit) : sorted;
    const _hiddenByCap = _totalRows - _rows.length;
    tbody.innerHTML = _rows.map(s => {
      const info = statusInfo(s.status);
      // 단계 진행도 + TP 진행도 두 줄 stack — 분모는 template 의 활성 단계/TP 수 (동적).
      // backend 응답의 total_active_stages / total_active_tps 사용. 옛 backend 호환: fallback 4.
      const totalStages = s.total_active_stages || 4;
      const totalTps = s.total_active_tps || 4;
      // 2026-05-03 fix: backend 의 실제 발동 카운트 (tp_triggered_count) 우선 사용.
      // 옛 backend 면 status 추론 fallback. 종료 사유 (last_close_reason) 도 표시.
      const tpCount = (s.tp_triggered_count !== undefined && s.tp_triggered_count !== null)
        ? s.tp_triggered_count
        : _tpCountFromStatus(s, totalTps);
      const closeReason = s.last_close_reason || 'NONE';
      const stageBar = s.current_stage > 0 ? renderStageBar(s.current_stage, totalStages) : '<span class="text-slate-500">대기</span>';
      const tpBar = renderTpBar(tpCount, totalTps, closeReason);
      // 🌟 2026-06-10 v30 사장님 TP1 임계 옵션 드롭다운 (Crisis 폐기 후!)
      // 사장님 결정: Crisis = 영구 비활성, 사장님 옵션 = 항상 우선!
      // 사장님 = 상황에 따라 = 즉시 선택 = 즉시 적용!
      // 활성 strategy 만 노출 (= TERMINAL X)
      // 🌟 2026-08-14 v147 사장님 지시: default 25 → **15%** ("tp1 단계 시작도 15%로")
      //    backend risk_constants.TP1_PCT_DEFAULT 와 반드시 일치해야 함 (헌법 6번)!
      const _tp1Pct = (s.tp1_pct_override != null) ? Number(s.tp1_pct_override) : 15;
      const _isActiveForTp1 = !TERMINAL_STATUSES.includes((s.status || '').toUpperCase());
      const tp1ThresholdSelect = _isActiveForTp1
        ? `<select onclick="event.stopPropagation()"
                  onmousedown="event.stopPropagation()"
                  onchange="event.stopPropagation(); updateTp1Threshold(${s.id}, this.value)"
                  class="bg-slate-800 border border-slate-600 rounded text-slate-300"
                  style="font-size:var(--font-sm);padding:2px 3px;margin-left:2px;cursor:pointer"
                  title="🌟 TP1 임계 옵션 (사장님 자율) — 10/15/20/25 즉시 선택 + 즉시 적용! Crisis 모드 = 영구 비활성 (v30). 사장님 상황 인지 = 임의 조정.">
            ${[0,10,15,20,25,30,35,40,45,50,100,200,300].includes(_tp1Pct) ? '' : `<option value="${_tp1Pct}" selected>TP1 +${_tp1Pct}% (직접 설정)</option>`}
            <option value="0" ${_tp1Pct===0 ? 'selected':''}>🚫 TP 끔 (수동!)</option>
            <option value="10" ${_tp1Pct===10 ? 'selected':''}>TP1 +10%</option>
            <option value="15" ${_tp1Pct===15 ? 'selected':''}>TP1 +15%</option>
            <option value="20" ${_tp1Pct===20 ? 'selected':''}>TP1 +20%</option>
            <option value="25" ${_tp1Pct===25 ? 'selected':''}>TP1 +25%</option>
            <option value="30" ${_tp1Pct===30 ? 'selected':''}>TP1 +30%</option>
            <option value="35" ${_tp1Pct===35 ? 'selected':''}>TP1 +35%</option>
            <option value="40" ${_tp1Pct===40 ? 'selected':''}>TP1 +40%</option>
            <option value="45" ${_tp1Pct===45 ? 'selected':''}>TP1 +45%</option>
            <option value="50" ${_tp1Pct===50 ? 'selected':''}>TP1 +50%</option>
            <option value="100" ${_tp1Pct===100 ? 'selected':''}>TP1 +100%</option>
            <option value="200" ${_tp1Pct===200 ? 'selected':''}>TP1 +200%</option>
            <option value="300" ${_tp1Pct===300 ? 'selected':''}>TP1 +300%</option>
          </select>`
        : '';
      // 🌟 2026-06-24 사장님: 손실 한도 강제 청산 전략별 override 드롭다운.
      // 전역 설정(「💼 계정」) 이 모든 전략 기본 + 전략별 선택 우선 (= 전역/끔/-5~-20%).
      // NULL,NULL=전역 상속 / enabled=false=끔 / enabled=true=이 전략 우선(-roi%).
      // 🌟 v166 사장님 신 default (2026-08-16): 강제 -15% → **-5%!**
      // (기존 v130 = -15%였는데, 사장님 = 「손실 최소화!」 우선 → -5%!)
      let _fslSel = 'on:5';  // default = -5% (사장님 v166!)
      if (s.force_sl_enabled_override === false) _fslSel = 'off';
      else if (s.force_sl_enabled_override === true) _fslSel = 'on:' + (s.force_sl_roi_override != null ? Number(s.force_sl_roi_override) : 5);
      const forceSlSelect = _isActiveForTp1
        ? `<select onclick="event.stopPropagation()"
                  onmousedown="event.stopPropagation()"
                  onchange="event.stopPropagation(); updateForceSl(${s.id}, this.value)"
                  class="bg-slate-800 border border-slate-600 rounded text-slate-300"
                  style="font-size:var(--font-sm);padding:2px 3px;margin-left:2px;cursor:pointer"
                  title="🛑 손실 한도 강제 청산 (전략별 우선) — 전역=「💼 계정」 설정 따름 / 끔 / -5~-20% 이 전략만. ROI 도달 시 전량 청산 + 종료.">
            <option value="inherit" ${_fslSel==='inherit'?'selected':''}>강제:전역</option>
            <option value="off"     ${_fslSel==='off'?'selected':''}>강제:끔</option>
            <option value="on:5"    ${_fslSel==='on:5'?'selected':''}>강제 -5%</option>
            <option value="on:10"   ${_fslSel==='on:10'?'selected':''}>강제 -10%</option>
            <option value="on:15"   ${_fslSel==='on:15'?'selected':''}>강제 -15%</option>
            <option value="on:20"   ${_fslSel==='on:20'?'selected':''}>강제 -20%</option>
            <option value="on:25"   ${_fslSel==='on:25'?'selected':''}>강제 -25%</option>
            <option value="on:30"   ${_fslSel==='on:30'?'selected':''}>강제 -30%</option>
            <option value="on:35"   ${_fslSel==='on:35'?'selected':''}>강제 -35%</option>
            <option value="on:40"   ${_fslSel==='on:40'?'selected':''}>강제 -40%</option>
            <option value="on:45"   ${_fslSel==='on:45'?'selected':''}>강제 -45%</option>
            <option value="on:50"   ${_fslSel==='on:50'?'selected':''}>강제 -50%</option>
            <option value="on:60"   ${_fslSel==='on:60'?'selected':''}>강제 -60%</option>
            <option value="on:70"   ${_fslSel==='on:70'?'selected':''}>강제 -70%</option>
            <option value="on:80"   ${_fslSel==='on:80'?'selected':''}>강제 -80%</option>
            <option value="on:90"   ${_fslSel==='on:90'?'selected':''}>강제 -90%</option>
            <option value="on:100"  ${_fslSel==='on:100'?'selected':''}>강제 -100%</option>
          </select>`
        : '';
      // 🌟 2026-06-09 사장님 신 기능: 단계 클릭 = 단계별 상세 popup (진입예정가 + 자본)
      // 🌟 2026-08-25 Fix 96 (사장님 「2줄로!」): 진입+익절 1줄 통합 + 셀렉트 2줄!
      //   1줄: 진입 [bar] 익절 [bar] 📋
      //   2줄: TP1 select + 강제 select
      const stage = `<div class="text-xs" onclick="event.stopPropagation(); openStageDetailModal(${s.id}, '${s.symbol}', '${s.side}')" style="cursor:pointer;line-height:1.4" title="클릭 = 단계별 진입예정가 + 자본 확인">
        <div><span class="text-slate-400" style="font-size:var(--font-md)">진입</span> ${stageBar} <span class="text-slate-400 ml-2" style="font-size:var(--font-md)">익절</span> ${tpBar} <span class="text-blue-300" style="font-size:var(--font-xs)">📋</span></div>
        <div style="margin-top:2px">${tp1ThresholdSelect}${forceSlSelect}</div>
      </div>`;
      const pnlNum = Number(s.unrealized_pnl || 0);
      const sCap = Number(s.total_capital || 0);
      const sLev = Number(s.leverage || 1) || 1;
      const sQtyNum = Number(s.current_position_qty || 0);
      const sQtyAbs = Math.abs(sQtyNum);
      const sAvg = Number(s.avg_entry_price || 0);
      const hasPosition = sQtyAbs > 0 && sAvg > 0;
      // 🚨 2026-07-24 v127 HIGH fix: Binance 실시간 mark_price 우선!
      //   옛 silent bug: DB unrealized_pnl 로 역산 → stream 지연 시 stale = 사장님 「청산 임박」 인지 지연!
      //   fix: _binancePositionsCache 의 실시간 mark_price 우선, fallback = 계산!
      let sMark = 0;
      if (hasPosition) {
        // v127: Binance 실시간 우선.
        // 🩹 Fix 397: 옛 코드는 캐시 키를 'acctId:SYMBOL' 로 찾았는데 캐시는 accountId 로만
        //   묶여 있어 **항상 못 찾았다**(=마크가격이 늘 역산 폴백이었다). 방향까지 맞는 조회로 바꾼다.
        const _bp = _bnPosFor(s);
        const _bpMark = _bp && Number(_bp.mark_price || _bp.markPrice || 0) > 0
          ? Number(_bp.mark_price || _bp.markPrice) : 0;
        if (_bpMark > 0) {
          sMark = _bpMark;
        } else {
          // fallback = 옛 공식 (avg + pnl/qty)
          sMark = s.side === 'LONG' ? sAvg + pnlNum/sQtyAbs : sAvg - pnlNum/sQtyAbs;
        }
      }
      // 청산예정가 = isolated 계산 (체결 평단 기반)
      const MMR = 0.005;
      // 🚨 2026-06-11 v37 사장님 critical fix: 청산가 = backend liquidation_price 우선 사용!
      // 옛 silent bug: sAvg x (1 + 1/sLev - MMR) = 증거금 추가 무시!
      // 사장님 BEATUSDT: DB liquidation_price = 11.24 (= 정확) 인데 = 화면 = 8.98 (= 옛 공식!)
      // 신 v37: backend liquidation_price (= 정확) 우선 → 없으면 fallback
      const sLiqDb = Number(s.liquidation_price || 0);
      const sLiq = sLiqDb > 0
        ? sLiqDb
        : (hasPosition && sLev > 0 ? (s.side === 'SHORT' ? sAvg * (1 + 1/sLev - MMR) : sAvg * (1 - 1/sLev + MMR)) : 0);

      // 2026-05-04 v3 (Binance ROI 일치): 두 가지 ROI 분리.
      //   포지션 ROI = pnl / 현재_사용_마진 x 100  ← Binance UI 와 일치 (실제 진입한 부분만).
      //   전략 ROI   = pnl x leverage / total_capital x 100  ← 전체 전략 자본 대비.
      // 🚨 2026-07-17 v96 사장님 critical fix: Binance 실 margin 우선!
      // 사장님 report: 대시보드 마진 5547 vs Binance 실 10673 = 5126 차이!
      // 원인: 옛 positionMargin = notional / leverage = initial margin!
      //       사장님 「증거금 추가」 5500 USDT = 반영 X!
      // fix: bp.margin (Binance API isolatedMargin) 우선 = 사장님 「증거금 추가」 자동 반영!
      const _bnPos = _bnPosFor(s);     // 🚨 Fix 397 방향까지 일치
      const _bnMargin = _bnPos ? Number(_bnPos.margin || 0) : 0;
      const positionNotional = hasPosition ? sQtyAbs * sAvg : 0;
      const _initialMargin = positionNotional > 0 && sLev > 0 ? positionNotional / sLev : 0;
      // Binance 실 margin > 0 이면 우선 (= 사장님 「증거금 추가」 반영!)
      // fallback = initial margin (Binance 데이터 없을 때!)
      const positionMargin = _bnMargin > 0 ? _bnMargin : _initialMargin;
      const positionRoi = positionMargin > 0 ? (pnlNum / positionMargin * 100) : 0;
      // 🎯 Fix 363: 분모 = 실제 투입 증거금(invested_capital_computed, Fix 333-b). 계획 자본(10/300/600 합)으로 나누면 91배 과소.
      const _investedCap = Number(s.invested_capital_computed || 0);
      const _roiBase = _investedCap > 0 ? _investedCap : sCap;
      const strategyRoi = _roiBase > 0 ? (pnlNum * sLev / _roiBase * 100) : 0;
      // 2026-06-05 옵션 A (사장님 사상 정확 반영):
      // total_capital = 사장님 입력 「자본」 = 마진 단위 (PR #57 SL 계산식 확정)
      //   = "투자금 대비 손실 %" 의 기준 (index.html L826 사장님 사상 명시)
      //   예: 자본 200 + 증거금 50 + 포지션 100 → total_capital = 350 → SL = 350x80% = -280 USDT
      // 「계획 마진」 = total_capital (그대로) — 사장님이 입력한 자본 = 거래소 lock 목표
      // 「거래 규모 (notional)」 = total_capital x leverage — 사장님 강조 "자본 2000 + 2x = 4000"
      // 이전: plannedMargin = sCap / sLev (잘못 — ÷ leverage 가 사장님 사상 위반)
      const plannedMargin = sCap > 0 ? sCap : 0;
      const plannedNotional = sCap > 0 && sLev > 0 ? sCap * sLev : 0;

      // 평단/마크/청산 — 3줄 (사장님 Fix 95: 완전 분리!)
      // 1줄: E (평단!) / 2줄: M (마크!) / 3줄: L (청산!)
      // 🌟 2026-08-25 Fix 95 (사장님 「3줄로 해줘」!):
      //   Fix 79 (2줄) → 3줄 완전 분리 = 각 값 명확 시각!
      const priceStack = hasPosition
        ? `<div class="leading-none" style="font-size:var(--font-md);line-height:1.35">
            <div><span class="text-slate-300" title="평단가 (Entry)">E ${fmtNum(sAvg)}</span></div>
            <div><span class="text-cyan-300" title="마크가 (Mark)">M ${fmtNum(sMark)}</span></div>
            <div><span class="text-red-300" title="청산예정 (Liq)">L ${fmtNum(sLiq)}</span></div>
          </div>`
        : '<span class="text-slate-500">-</span>';
      // 수량/마진 — 2 줄 stack + 「💰 증거금 추가」 버튼 (포지션 보유 시).
      // 마진은 「현재 사용 마진 / 계획 총 마진」 형식.
      // 1단계만 진입한 다단계 전략은 둘이 다름 (e.g. 10.58 / 3275 USDT).
      // 2026-05-04 (사용자 요청): 증거금 추가 버튼을 가시성 높은 위치 + 명확한 라벨로
      // 마진 옆에 직접 노출 (이전 액션 컬럼의 🛡 아이콘만 — 발견 어려움 개선).
      // 🌟 2026-08-25 Fix 76 초 컴팩트 (사장님 「한 화면 나오게」!): 버튼 padding 2/4→1/3, font 11→10, line 1.2→1
      const addMarginBtnInQty = hasPosition
        ? `<button onclick="event.stopPropagation(); addMargin(${s.id}, '${s.symbol}', '${s.side}')"
                  class="btn-warning btn text-xs"
                  style="padding:2px 4px;font-size:var(--font-sm);line-height:1.2;min-height:0"
                  title="💰 증거금 추가 — ISOLATED 모드 포지션의 청산가 완화 (CROSS 면 거래소 거절)">💰</button>`
        : '';
      // 2026-05-04 (사용자 요청): 「💉 포지션 추가」 — ad-hoc 자유 금액 시장가/지정가 진입.
      // isTerminal 이 아직 정의 전이라 (line 1581) inline 으로 status 체크.
      const _activeForAddPos = !TERMINAL_STATUSES.includes((s.status || '').toUpperCase());
      // 🚨 v127 (2026-07-24): exchangeAccountId 전달 = 계정별 여유 정확 표시 (-2019 재발 방지)!
      const addPositionBtn = _activeForAddPos
        ? `<button onclick="event.stopPropagation(); openAddPositionModal(${s.id}, '${s.symbol}', '${s.side}', ${s.leverage || 1}, ${s.exchange_account_id || 'null'})"
                  class="btn-primary btn text-xs ml-1"
                  style="padding:2px 4px;font-size:var(--font-sm);line-height:1.2;min-height:0"
                  title="💉 포지션 추가 (ad-hoc) — 자유 금액 시장가/지정가 즉시 진입. qty + 평단 갱신, stage 진행 X. v4 안전망: 사용 시 max_loss 임계 도달하면 Crisis 발동 (stage 미완료라도)">💉</button>`
        : '';
      // 2026-06-06 evening 재활성화 — 사장님 Sub-Account 운영 + Binance UI 직접 청산 불가
      // 발견: PR #87 비활성화 후 = audit log silent bug (close_order.get → AttributeError) 진짜 원인 확정.
      // PR (manual-tp audit fix) 머지 후 = backend v3 검증 완료 = UI 버튼 즉시 재활성화.
      // 사장님 = Sub-Account 포지션 = Binance 메인 웹 UI 에서 직접 청산 불가 = 수동 익절 = 유일 청산 수단.
      // 응답 message 에 = Binance #orderId + status + 체결가 직접 표시 (사장님 즉시 검증 가능).
      const manualTpBtn = (_activeForAddPos && hasPosition)
        ? `<button onclick="event.stopPropagation(); openManualTPModal(${s.id}, '${s.symbol}', '${s.side}', ${sQtyAbs}, ${sAvg}, ${sLev})"
                  class="btn-success btn text-xs ml-1"
                  style="padding:2px 4px;font-size:var(--font-sm);line-height:1.2;min-height:0;background:#16a34a;color:white"
                  title="💰 수동 익절 — 현재 보유 포지션 의 N% 시장가 청산 (25%/50%/75%/100% 빠른 선택 또는 직접 입력). Sub-Account 청산 유일 수단.">📤</button>`
        : '';
      // 2026-06-05 바이낸스 UI 스타일 단순화 (사장님 요구):
      // 바이낸스 = Size / Margin / PNL 단순 — 「계획」 같은 거 없음.
      // 우리도 단순화: 수량 + 마진 (자본 중 X%) 만. 거래 규모는 tooltip 으로만.
      const entryPct = plannedMargin > 0 ? (positionMargin / plannedMargin * 100) : 0;
      const entryColor = entryPct >= 95 ? 'text-green-400' : entryPct >= 50 ? 'text-yellow-400' : 'text-slate-300';
      // tooltip = 자세 설명 (사장님이 필요 시 hover 로 확인)
      const _bnMarginLabel = _bnMargin > 0 ? '✅ Binance 실 lock (「증거금 추가」 반영!)' : '⚠ Binance 데이터 X = 계산 fallback';
      const planTooltip = `💼 사장님 자본: ${plannedMargin.toFixed(2)} USDT (= 마진 lock 목표, SL 기준)\n📊 거래 규모: ${plannedNotional.toFixed(2)} USDT (= 자본 x ${sLev}x)\n🔒 현재 마진: ${positionMargin.toFixed(2)} USDT (${_bnMarginLabel})\n📈 진입률: ${entryPct.toFixed(1)}% (모든 단계 진입까지 ${(100-entryPct).toFixed(1)}% 남음)`;
      // 2026-06-08 사장님 v4 요구: qty/마진 stack 2줄 → 1줄 압축 (가로 줄수 축소).
      // 2026-06-09 사장님 v5 요구: 수량 = 큰 폰트 (눈에 들어오게) + 음수 부호 제거 (= 절대값 + side 아이콘)
      // Binance positionAmt: SHORT=음수, LONG=양수 → 사장님 SHORT 운영 시 모든 수량이 음수 표시 = 시각 부담
      //   → 절대값 + ⬇/⬆ 아이콘 + 빨강/초록 색 = 직관 (= 손실 오인 차단)
      const qtySideIcon = s.side === 'SHORT' ? '⬇' : '⬆';
      const qtyColor = s.side === 'SHORT' ? 'text-red-400' : 'text-green-400';
      const qtyTooltip = `포지션 수량 = ${sQtyAbs.toLocaleString('en-US', {maximumFractionDigits: 8})} (${s.side})\n\n` +
        `참고: Binance API positionAmt 는 SHORT 일 때 음수 (-${sQtyAbs}), LONG 일 때 양수 입니다.\n` +
        `여기서는 직관 위해 절대값 + 방향 아이콘 (${qtySideIcon}) 표시합니다.`;
      // 🚨 v105 사장님 신 요구: notional (레버리지 미적용) 자본 두 값 표시!
      const positionNotionalDisp = positionMargin * sLev;
      const plannedNotionalDisp = plannedMargin * sLev;
      // 🌟 2026-08-25 Fix 76 초 컴팩트 (사장님 「한 화면 나오게」!):
      //   옛 4줄 (qty + margin + notional + 버튼) → 신 2줄 (qty · margin/plan% + 버튼)
      //   notional 별줄 = 완전 삭제 → planTooltip hover 로 확인 (정보 손실 X)
      //   margin 폰트 14→12, qty 10→9, 세로 30px+ 절감/행
      // 🧾 Fix 341 (2026-09-04): 「사다리」와 「피라미딩」을 가른다.
      //   #2116: 「진입 1/3」 옆에 「702/1500」 — 1/3 은 사다리 단계, 702 는 피라미딩 포함 총 증거금.
      //   서로 다른 축이 나란히 있어 "1단계 100인데 왜 702?" 로 읽혔다 (사장님: "표기가 완전 엉망").
      //   백엔드(helpers.apply_capital_split)가 ladder_capital / pyramid_capital 을 따로 준다.
      //   🚨 계산 불가 = null → 이 줄 자체를 안 그린다 (0 으로 채우면 그게 거짓 표시다).
      const _ladderCap = (s.ladder_capital === null || s.ladder_capital === undefined) ? null : Number(s.ladder_capital);
      const _pyrCap = (s.pyramid_capital === null || s.pyramid_capital === undefined) ? 0 : Number(s.pyramid_capital);
      const _ladderN = s.ladder_stage_count || s.total_active_stages || '?';
      const ladderTag = (hasPosition && _ladderCap !== null && Number.isFinite(_ladderCap))
        ? `<div class="text-slate-400" style="font-size:var(--font-sm);white-space:normal" title="사다리 계획 ${_ladderCap.toFixed(0)} USDT (${_ladderN}단계)${_pyrCap > 0 ? `\n피라미딩(수익중 추가) +${_pyrCap.toFixed(0)} USDT → 계획 자본 ${plannedMargin.toFixed(0)}` : ''}\n실제 증거금 ${positionMargin.toFixed(0)} = 체결 수량 × 평단 ÷ ${sLev}x">사다리 ${s.current_stage}/${_ladderN} 계획 ${_ladderCap.toFixed(0)}${_pyrCap > 0 ? ` · 피라미딩 +${_pyrCap.toFixed(0)}` : ''}</div>`
        : '';
      const qtyStack = hasPosition
        ? `<div class="leading-none" style="white-space:nowrap">
            <span class="${qtyColor}" style="font-size:var(--font-sm)" title="${qtyTooltip}\n\n📊 notional = 마진 × ${sLev}x = ${positionNotionalDisp.toFixed(0)}/${plannedNotionalDisp.toFixed(0)} USDT">${qtySideIcon} ${fmtQty(sQtyAbs)}</span>
            <span class="text-slate-100 font-bold" title="${planTooltip}" style="font-size:var(--font-xl)"> ${positionMargin.toFixed(0)}/${plannedMargin.toFixed(0)} <span class="${entryColor}">${entryPct.toFixed(0)}%</span></span>
            ${ladderTag}
            <div style="margin-top:1px;line-height:1">${addMarginBtnInQty}${addPositionBtn}${manualTpBtn}</div>
          </div>`
        : `<div class="leading-none" style="white-space:nowrap">
            <span class="text-slate-500" style="font-size:var(--font-sm)">- (미진입)</span>
            <span class="text-slate-400" style="font-size:var(--font-sm)" title="${planTooltip}\n\n📊 notional = 마진 × ${sLev}x = ${plannedNotionalDisp > 0 ? plannedNotionalDisp.toFixed(0)+' USDT' : '-'}"> 자본 ${plannedMargin > 0 ? plannedMargin.toFixed(0)+' USDT' : '-'}</span>
            ${addPositionBtn ? '<div style="margin-top:1px;line-height:1">'+addPositionBtn+'</div>' : ''}
          </div>`;
      // PnL/ROI — 4 줄 stack: PnL + 포지션 ROI + 전략 ROI + 🆕 SL 한도 시각 (2026-06-03)
      const posSign = positionRoi > 0 ? '+' : '';
      const stratSign = strategyRoi > 0 ? '+' : '';
      const posTooltip = `포지션 ROI = pnl ÷ 현재 사용 마진 x 100 (Binance UI 와 일치). 마진=${positionMargin.toFixed(2)} USDT`;
      const stratTooltip = `전략 ROI = pnl x 레버리지 ÷ 전체 전략 자본 x 100 (전체 단계 모두 진입 시 = 포지션 ROI). 자본=${sCap.toFixed(2)} USDT, lev=${sLev}x`;
      // 2026-06-03 SL 한도 시각화 (사장님 사상 PR #57: 레버리지 무관, 투자금 x sl_pct / 100)
      // 사장님이 SL 발동까지 얼마나 남았는지 즉시 인지 — 운영 안전 핵심.
      const slPctNum = Number(s.stop_loss_percent_of_capital || 0);
      const slThreshold = (sCap > 0 && slPctNum > 0) ? sCap * slPctNum / 100 : 0;
      // SL 까지 진행률 (0% = 안전, 100% = 발동 직전, > 100% = 한도 초과 발동 임박)
      const slProgressPct = (slThreshold > 0 && pnlNum < 0) ? (Math.abs(pnlNum) / slThreshold * 100) : 0;
      const slRemainingUsd = slThreshold + pnlNum;  // pnlNum 음수면 작아짐
      let slClass = 'text-slate-500';
      let slIcon = '';
      if (slProgressPct >= 80) { slClass = 'text-red-400 font-bold'; slIcon = '🚨 '; }
      else if (slProgressPct >= 50) { slClass = 'text-orange-400'; slIcon = '⚠ '; }
      else if (slProgressPct >= 30) { slClass = 'text-yellow-400'; }
      else if (slProgressPct > 0) { slClass = 'text-slate-400'; }
      const slTooltip = slThreshold > 0
        ? `SL 한도: -${slThreshold.toFixed(2)} USDT (투자금 ${sCap.toFixed(2)} x ${slPctNum}%, 레버리지 무관 — 사장님 사상 PR #57). 진행률 ${slProgressPct.toFixed(1)}% (남은 ${slRemainingUsd.toFixed(2)} USDT). 모든 단계 진입 후 발동.`
        : 'SL 정보 없음';
      // 2026-06-08 사장님 v4 요구: PnL stack 4줄 → 2줄 압축 (가로 줄수 최대 축소).
      // 1줄: PnL +0.68 (+1.37%)   ← 메인 (font-semibold)
      // 2줄: 전략 +0.14% · SL 0% (-800) ← 보조 (12px)
      // 🌟 2026-08-25 Fix 76 초 컴팩트: SL inline 12→10px
      const slInline = slThreshold > 0
        ? ` <span class="${slClass}" style="font-size:var(--font-sm)" title="${slTooltip}">· ${slIcon}SL ${slProgressPct.toFixed(0)}% (-${slThreshold.toFixed(0)})</span>`
        : '';
      // 🌟 2026-06-08 사장님 trailing retrace 옵션 드롭다운 (Phase 3 — spec).
      // 활성 strategy 만 노출 (= TERMINAL X). 변경 즉시 PATCH = 다음 risk cycle 적용.
      // 🌟 2026-08-14 v147 사장님 지시: default 10 → **5** (「PNL / ROI 액션」 기본 -5%)
      //    backend risk_constants.TRAILING_RETRACE_PCT 와 반드시 일치해야 함 (헌법 6번)!
      const _trailingRetracePct = (s.trailing_retrace_pct != null) ? Number(s.trailing_retrace_pct) : 5;
      // 🚨 2026-06-08 fix: 드롭다운 클릭 시 = parent <tr onclick="selectStrategy()"> bubble → 다른 페이지 이동
      // = onclick + onmousedown + onchange 모두 = event.stopPropagation() 필수
      const trailingRetraceSelect = (!TERMINAL_STATUSES.includes((s.status || '').toUpperCase()) && hasPosition)
        ? `<select onclick="event.stopPropagation()"
                  onmousedown="event.stopPropagation()"
                  onchange="event.stopPropagation(); updateTrailingRetrace(${s.id}, this.value)"
                  class="bg-slate-800 border border-slate-600 rounded text-slate-300"
                  style="font-size:var(--font-sm);padding:2px 3px;margin-left:2px;cursor:pointer"
                  title="Trailing retrace 옵션 — peak 대비 -X% 회귀 시 전량 청산. 운영 중 변경 즉시 적용. spec: TRAILING_RETRACE_POLICY_SPEC_2026-06-08.md">
            <option value="5"  ${_trailingRetracePct===5  ? 'selected':''}>-5%</option>
            <option value="10" ${_trailingRetracePct===10 ? 'selected':''}>-10%</option>
            <option value="15" ${_trailingRetracePct===15 ? 'selected':''}>-15%</option>
            <option value="20" ${_trailingRetracePct===20 ? 'selected':''}>-20%</option>
          </select>`
        : '';
      // 🎨 2026-06-10 사장님 요구 v27: 포지션 ROI = 15px (= 더 크게, 가독성 강조)
      // 🌟 2026-08-25 Fix 76 초 컴팩트: pos ROI 15→13px, 전략 ROI 13→11px, SL 12→10px + Binance ✓/⚠ 칩 인라인!
      // showBinanceCompare 는 이 시점 미정의 = _isActiveForTp1 (= !isTerminal) + exchange_account_id 로 대체
      const _showBinCompareInline = _isActiveForTp1 && s.exchange_account_id;
      const binHealthChip = _showBinCompareInline ? _binanceHealthChip(s) : '';
      const pnl = hasPosition
        ? `<div class="leading-none" style="white-space:nowrap">
            <span class="${pnlNum>0?'pos':pnlNum<0?'neg':''} font-semibold" style="font-size:var(--font-xl)" title="미실현 손익 (USDT)">${fmtPnL(pnlNum)}</span>
            <span class="text-slate-300 font-semibold" style="font-size:var(--font-lg)" title="${posTooltip}">(${posSign}${positionRoi.toFixed(2)}%)</span>${binHealthChip}
            <div style="line-height:1.1;white-space:normal">
              <span class="text-slate-300" style="font-size:var(--font-sm); opacity:0.85" title="${stratTooltip}">전략 ${stratSign}${strategyRoi.toFixed(2)}%</span>${slInline}${trailingRetraceSelect}
            </div>
          </div>`
        : `<span class="text-slate-500">-${binHealthChip}</span>`;

      // 호환용 alias (기존 변수 사용 위치 보존)
      const entry = priceStack;
      const qty = qtyStack;
      const isTerminal = TERMINAL_STATUSES.includes((s.status || '').toUpperCase());
      // UX #17 (2026-04-29): 종료 상태이고 한번도 체결 안 된 전략 (대기 단계) 에는 삭제 버튼 노출
      const neverEntered = (s.current_stage || 0) === 0 && (!s.avg_entry_price || Number(s.avg_entry_price) === 0);
      // 2026-05-04 v2 (재진입 UX): 1단계 이상 체결됐던 종료 전략 (COMPLETED/REENTRY_READY/STOPPED 등)
      // 에는 "🔄 다시 시작" 버튼 노출 — 같은 설정으로 새 전략 즉시 생성. (이전엔 「🟢 새 전략 시작」
      // 모달 → "이전 전략 불러오기" 탭 → 선택 3단계 — 너무 번거로움)
      // 2026-05-04: 증거금 추가 버튼은 수량/마진 column 으로 이동 (위 addMarginBtnInQty).
      // 「▶ 다음 단계 즉시 진입」 — 활성 strategy + 다음 단계 미발동 시. trigger_price 무시, planned_capital 그대로.
      // 2026-05-04 (사용자 피드백): 액션 버튼 컴팩트화 — 아이콘만 + nowrap + flex inline.
      // 🌟 2026-08-06 v130 사장님 fix:
      //   옛: current_stage < totalStagesForBtn (세팅 단계까지만!) = 1단계만 세팅 시 = 표시 X!
      //   신: 활성 strategy면 = 언제든 표시 (사장님 자율 = 강제 진입!)
      //       미체결 상황 or 세팅 없는 단계도 = 사장님이 「▶」 클릭 가능!
      //   최대 20단계까지 (v118 확장 반영)!
      const totalStagesForBtn = 20;
      const canTriggerNext = !isTerminal && (s.current_stage || 0) >= 1 && (s.current_stage || 0) < totalStagesForBtn;
      // 🌟 2026-08-25 Fix 76 초 컴팩트 (사장님 「한 화면 나오게」!): padding 2/5→1/3, font 11→10, line 1.3→1
      const btnStyle = "padding:2px 5px;font-size:var(--font-sm);white-space:nowrap;line-height:1.2;min-height:0";
      const triggerNextBtn = canTriggerNext
        ? `<button onclick="event.stopPropagation(); triggerNextStage(${s.id})" class="btn-ghost btn text-xs" style="${btnStyle}" title="▶ 다음 단계 즉시 강제 진입! (미체결 시 재시도, 세팅 없어도 마지막 자본으로 진입)">▶</button>`
        : '';
      // 2026-06-08 사장님 UI 단순화 결정:
      // 🔄 (recalcUntriggeredFromCurrent) + ➕ (openAddUntriggeredStagesModal) 버튼 = 제거.
      // 사장님 의도: "수정 모드 모달에서 수정 — 전략 인스턴스 카드는 깔끔하게"
      // = endpoint (POST /strategies/{id}/recalc-untriggered-from-current +
      //   POST /strategies/{id}/add-untriggered-stages) 는 유지 = 향후 「수정 모드」 모달 통합.
      // function recalcUntriggeredFromCurrent / openAddUntriggeredStagesModal = strategy-actions.js 에 보존.
      // 2026-05-06 (C-full Step 3): archived row 는 「↻ 복원」 단독 표시.
      // 2026-05-21 Phase 2: MANUAL_CLEANUP_REQUIRED 는 「✅ 수동 청산 처리 완료」 + 긴급종료 재시도.
      const isManualCleanup = (s.status || '').toUpperCase() === 'MANUAL_CLEANUP_REQUIRED';
      let stopBtn;
      if (s.is_archived) {
        stopBtn = `<button onclick="event.stopPropagation(); restoreStrategy(${s.id})" class="btn-ghost btn text-xs" style="${btnStyle}" title="archive 해제 — UI 목록에 다시 표시 (status 그대로)">↻ 복원</button>`;
      } else if (isManualCleanup) {
        // 사장님이 거래소에서 직접 청산 후 ack 하는 흐름. 「긴급 종료」 재시도도 함께 노출.
        stopBtn = `<div class="flex flex-wrap gap-1" style="max-width:140px">
            <button onclick="event.stopPropagation(); emergencyStop(${s.id})" class="btn-danger btn text-xs" style="${btnStyle}" title="긴급 종료 재시도 (시장가 청산 — 거래소 거절 시 status 유지)">🛑 재시도</button>
            <button onclick="event.stopPropagation(); acknowledgeManualCleanup(${s.id})" class="btn-success btn text-xs" style="${btnStyle};background:#16a34a;color:white" title="거래소에서 직접 청산 완료 — STOPPED 전환 (감사 로그 기록)">✅ 처리 완료</button>
          </div>`;
      } else if (isTerminal) {
        stopBtn = neverEntered
          ? `<button onclick="event.stopPropagation(); deleteStrategy(${s.id})" class="btn-danger btn text-xs" style="${btnStyle}" title="전략 보관 (archive — DB row 보존, UI 숨김, 손익 통계 유지)">🗑</button>`
          : `<div class="flex flex-wrap gap-1" style="max-width:110px">
              <button onclick="event.stopPropagation(); restartStrategy(${s.id})" class="btn-ghost btn text-xs" style="${btnStyle}" title="같은 설정으로 새 전략 시작 (이 전략은 그대로 보존)">🔄</button>
              <button onclick="event.stopPropagation(); deleteStrategy(${s.id})" class="btn-danger btn text-xs" style="${btnStyle}" title="전략 보관 (archive — DB row 보존, UI 숨김, 손익 통계 유지)">🗑</button>
            </div>`;
      } else {
        // 🌟 2026-06-08 사장님 신 기능: 미체결 LIMIT 주문 시각 + 개별 취소
        // 🚨 2026-07-16 사장님 v89 critical fix (사장님 AKEUSDT 사건!):
        // 옛 silent bug: canTriggerNext = false (= 마지막 단계 완료!) → 📋 아이콘 X!
        // = But = 사장님 = 「💉 포지션 추가」 LIMIT 미체결 = 관리 불가!
        // 신: 항상 표시 = 활성 strategy = 「💉 포지션 추가」 LIMIT 확인 가능!
        const openOrdersBtn = `<button onclick="event.stopPropagation(); openOpenOrdersModal(${s.id}, '${s.symbol}', '${s.side}')" class="btn-ghost btn text-xs" style="${btnStyle}" title="미체결 주문 보기 (= 자동 단계 LIMIT + 💉 포지션 추가 LIMIT). 개별 취소 가능.">📋</button>`;
        // 🚨 v103 사장님 CRITICAL fix: STOPPING 갈힘 → 「⚡ 강제 정리」 버튼!
        // 사장님 AKEUSDT #468 case: 65분 STOPPING = MANUAL_CLEANUP_REQUIRED 전환도 안 됨!
        // → force-stop endpoint 원클릭 = DB 강제 STOPPED!
        let forceStopBtn = '';
        if ((s.status || '').toUpperCase() === 'STOPPING' && s.updated_at) {
          const ageMs = Date.now() - new Date(s.updated_at).getTime();
          if (ageMs >= STOPPING_STUCK_THRESHOLD_MS) {
            forceStopBtn = `<button onclick="event.stopPropagation(); forceStopStrategy(${s.id}, '${s.symbol}')" class="btn-danger btn text-xs" style="${btnStyle};background:#dc2626;color:white" title="⚡ 강제 정리 = DB 강제 STOPPED 마킹 (거래소 호출 X!). 사장님이 이미 Binance UI 에서 청산 완료 시 원클릭!">⚡ 강제</button>`;
          }
        }
        // 🌟 v124 사장님 요구: ⏸ + 🛑 = ✏️ 수정 버튼 아래 2번째 줄로!
        //   1줄: ✏️ 수정 + triggerNext + 📋 미체결 조회
        //   2줄: ⏸ 미체결 취소 + 🛑 긴급 + ⚡ 강제
        stopBtn = `<div style="display:flex;flex-direction:column;gap:2px;max-width:110px">
            <div class="flex gap-1">
              <button onclick="event.stopPropagation(); editStrategy(${s.id})" class="btn-ghost btn text-xs" style="${btnStyle}" title="설정 수정 (in-place 또는 종료+재시작) — 미진입 단계 재계산은 「수정 모드」 모달 → 「현재가」 버튼 사용">✏️</button>
              ${triggerNextBtn}
              ${openOrdersBtn}
            </div>
            <div class="flex gap-1">
              <button onclick="event.stopPropagation(); stopStrategy(${s.id})" class="btn-warning btn text-xs" style="${btnStyle}" title="미체결 주문만 취소 (포지션 유지)">⏸</button>
              <button onclick="event.stopPropagation(); emergencyStop(${s.id})" class="btn-danger btn text-xs" style="${btnStyle}" title="긴급 종료 (포지션 시장가 청산)">🛑</button>
              ${forceStopBtn}
            </div>
          </div>`;
      }
      // 👥 Fix 541: 주문이 거절된 서브계정 복제 — 주 계정이 1단계 그대로 보유 중일 때만 「다시 따라 넣기」 (최종 판정은 서버)
      if (s.copy_parent_id && !s.is_archived && neverEntered && ['FAILED', 'STOPPED'].includes((s.status || '').toUpperCase())
          && data.some(p => p.id === s.copy_parent_id && (p.status || '').toUpperCase() === 'STAGE1_OPEN')) {
        stopBtn = `<button onclick="event.stopPropagation(); retryCopy(${s.id})" class="btn-success btn text-xs" style="${btnStyle};margin-bottom:2px" title="거절된 서브계정 주문을 다시 넣기 — 누르면 포지션·미체결 주문을 먼저 확인하고 금액을 보여 줍니다">👥 다시 따라 넣기</button>` + stopBtn;
      }
      const startPx = s.start_price && Number(s.start_price) > 0
        ? `<span class="text-yellow-400" title="운영자가 입력한 1단계 LIMIT 가격">${fmtNum(s.start_price)}</span>`
        : '<span class="text-slate-500">-</span>';

      // 크라이시스 모드 배지 (2026-06-03 보강: 정확한 의미 + 임계값 표시)
      // Stage1 = max_loss_pct 임계 (default -50%) 도달 → TP 임계 자동 낮춤 (10/15/20/30 → 5/10/15/20)
      // Stage2 = TP1 발동 후 → 트레일링 -5% + 빠른 손절 -1% (보호 강화)
      // SL (사용자 -80%) 과 독립적 — 크라이시스는 청산 X (TP 임계만 조정)
      let modeBadge;
      if (s.crisis_mode_triggered_at) {
        if (s.crisis_first_tp_done_at) {
          modeBadge = '<span class="badge badge-red" title="크라이시스 Stage 2 — TP1 익절 후 보호 강화 활성. 트레일링 -5% + 빠른 손절 -1%. SL(사용자 설정)과 독립적">🛡 크라이시스 Stage 2 (보호)</span>';
        } else {
          modeBadge = '<span class="badge badge-yellow" title="크라이시스 Stage 1 — max_loss_pct 임계 도달 → TP 임계 자동 낮춤 (5/10/15/20%). 손절(SL) 미발동, TP 만 빠르게 회복 익절 시도">🚨 크라이시스 Stage 1 (TP 임계↓)</span>';
        }
      } else {
        modeBadge = '<span class="badge badge-gray" title="정상 모드 — 사용자 설정 TP + SL 그대로 작동">정상</span>';
      }

      // 최대 손실/이익
      const maxLoss = s.max_loss_pct !== null && s.max_loss_pct !== undefined
        ? `<span class="text-red-400">${fmtNum(s.max_loss_pct)}%</span>`
        : '<span class="text-slate-500">-</span>';
      const maxProfit = s.max_profit_pct !== null && s.max_profit_pct !== undefined
        ? `<span class="text-green-400">+${fmtNum(s.max_profit_pct)}%</span>`
        : '<span class="text-slate-500">-</span>';
      const maxCell = `<div class="text-xs leading-none">${maxLoss}<br>${maxProfit}</div>`;

      // 2026-05-21 STOPPING 갇힘 배지 — updated_at 5분 초과면 「⚠️ 갇힘 N분」 표시.
      // reconcile 이 자동 정리 못 하는 케이스 (포지션 잔재) — 사장님이 인지해야 함.
      let stuckBadge = '';
      if ((s.status || '').toUpperCase() === 'STOPPING' && s.updated_at) {
        const ageMs = Date.now() - new Date(s.updated_at).getTime();
        if (ageMs >= STOPPING_STUCK_THRESHOLD_MS) {
          const ageMin = Math.floor(ageMs / 60000);
          stuckBadge = `<span class="badge badge-red" title="STOPPING 상태가 ${ageMin}분째 지속 — emergency_close 실패. TP/SL 평가도 차단됨. 「🛑 긴급 종료」 재시도 또는 거래소 UI 에서 직접 청산.">⚠️ 갇힘 ${ageMin}분</span>`;
        }
      }
      // 상태 셀에 모드 배지 + 최대손익 tooltip 까지 합쳐 9 컬럼으로 압축.
      const stateCell = `
        <div class="flex flex-col gap-1" title="모드: ${modeBadge.replace(/<[^>]+>/g,'').trim()} / 진입요청가: ${s.start_price ? fmtNum(s.start_price) : '-'} / 최대 손실: ${s.max_loss_pct !== null && s.max_loss_pct !== undefined ? fmtNum(s.max_loss_pct)+'%' : '-'} / 최대 이익: ${s.max_profit_pct !== null && s.max_profit_pct !== undefined ? '+'+fmtNum(s.max_profit_pct)+'%' : '-'}">
          <span class="badge badge-${info.sig}" style="line-height:1.2">${info.icon} ${(info.ko || '').replace(/(\d단계) /, '$1<br>')}</span>
          ${stuckBadge}
          ${s.crisis_mode_triggered_at ? modeBadge : ''}
        </div>`;
      // 진입일시 (created_at) — 짧게 MM/DD HH:MM 형식
      const createdShort = s.created_at ? (() => {
        const d = new Date(s.created_at);
        const pad = (n) => String(n).padStart(2, '0');
        return `${pad(d.getMonth()+1)}/${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`;
      })() : '-';
      // 2026-06-01 (사장님 요구): 활성 전략만 Binance 비교 행 표시 (종료된 전략 비교 무의미).
      const showBinanceCompare = !isTerminal && s.exchange_account_id;
      // 🌟 2026-07-01 사장님 요구: LONG = 다른 바탕색 (한눈 구분!)
      // = LONG = 초록 계열 배경 + border-left 초록!
      // = SHORT = 옛 배경 그대로 (= border-left 빨강!)
      const sideRowClass = (s.side === 'LONG')
        ? 'strategy-row-long'
        : 'strategy-row-short';
      return `<tr class="row-clickable ${sideRowClass}" onclick="selectStrategy(${s.id})">
        <td>#${s.id}</td>
        <td class="font-mono">
          <div class="text-xs leading-none">
            <a href="https://www.binance.com/en/futures/${s.symbol}" target="_blank" rel="noopener"
               onclick="event.stopPropagation()"
               class="text-blue-300 hover:text-blue-100 hover:underline"
               title="🔗 ${s.symbol} — 바이낸스 선물 차트 새 탭 열기">${s.symbol}</a>${renderWhitelistBadge(s.symbol)}${typeof pumpBadgeHtml === 'function' ? pumpBadgeHtml(s.symbol) : ''}
            <button onclick="event.stopPropagation(); if(window.openSymbolTradingModal) window.openSymbolTradingModal('${s.symbol}');"
                    title="📊 ${s.symbol} 차트 + Order Book (내장 모달)"
                    style="background:#1e3a5f;color:#7dd3fc;border:0;border-radius:3px;padding:1px 5px;font-size:var(--font-badge);cursor:pointer;margin-left:3px;">📊</button>
            ${s.auto_label
              // 🗓 2026-09-15 사장님 「포지션에 들어가면 구분할수있게 확실하게」: 자동 전략 가족 이름 + 몇 차까지 들어갔는지
              ? `<span style="display:inline-block;background:linear-gradient(135deg,#0f766e,#0891b2);color:#fff;padding:2px 6px;border-radius:4px;font-size:var(--font-badge);font-weight:bold;margin-left:4px" title="🤖 자동 전략: ${escapeHtml(s.auto_label)} (가족 ${escapeHtml(s.auto_family || '')})">🤖 ${escapeHtml(s.auto_label)}${s.current_stage ? ' · ' + s.current_stage + '차' : ''}</span>`
              : ''}${s.copy_parent_id
              // 👥 Fix 536: 서브계정 복제 자식 — 어느 부모를 어느 계정에 복제했는지
              ? `<span style="display:inline-block;background:#6d28d9;color:#fff;padding:2px 6px;border-radius:4px;font-size:var(--font-badge);font-weight:bold;margin-left:4px" title="👥 서브계정 복제: 부모 #${s.copy_parent_id} → 계정 #${s.exchange_account_id} (부모가 끝나면 따라 닫힘)">👥 복제 #${s.copy_parent_id}→계정${s.exchange_account_id}</span>`
              : accountBadgeHtml(s.exchange_account_id)}${parseMartingaleBadge(s)
            // 🔀 Fix 369 (2026-09-13 감사 #8): 배지가 template 값(trigger_mode/strategy_type)만 보면
            //   가족 표식이 없는 관리 재진입·auto_bb·사다리·볼밴 분할 전략에도 "➕ 기존" 이 붙었다.
            //   s.family(app.services.strategy_family.family_of, 서버 계산)를 우선 쓰고, 구 API 응답
            //   (family 미포함)이면 옛 판정으로 fallback 한다.
            }${(s.family ? s.family === 'obv_auto' : s.trigger_mode === 'OBV_REVERSE')
              ? '<span style="display:inline-block;background:linear-gradient(135deg,#7c3aed,#3b82f6);color:#fff;padding:2px 6px;border-radius:4px;font-size:var(--font-badge);font-weight:bold;margin-left:4px;box-shadow:0 0 6px rgba(124,58,237,0.6)" title="📊 신 OBV 자동 재진입 전략! (기존과 다른 자동 재진입 로직!)">📊 OBV</span>'
              : ((s.family ? s.family === 'legacy_manual' : (s.strategy_type !== 'auto_bb_break' && s.trigger_mode !== 'OBV_REVERSE'))
                  ? '<span style="display:inline-block;background:#475569;color:#cbd5e1;padding:2px 6px;border-radius:4px;font-size:var(--font-badge);margin-left:4px" title="기존 방식 = 가격 도달 시 진입">➕ 기존</span>' : '')
            }${s.retry_after_liquidation_enabled
              ? `<span style="display:inline-block;background:linear-gradient(135deg,#f59e0b,#a855f7);color:#fff;padding:2px 6px;border-radius:4px;font-size:var(--font-badge);font-weight:bold;margin-left:4px;box-shadow:0 0 8px rgba(245,158,11,0.6)" title="🔄 청산 후 자동 재진입 활성! (트리거 ${s.retry_trigger_pct || 10}%) — 손절 후 = 다음 단계 자동 대기 + 트리거 도달 시 자동 진입!">🔄 재진입 ${s.retry_trigger_pct || 10}%</span>`
              : ''
            }${scheduledBadge(s)}<br><!-- 2026-09-05 사장님 「줄바꿈해서 가로 줄여줘」: ⏸ 대기 사유 배지는 상태 열로 (아래 stateCell) -->
            <span class="text-slate-500" style="font-size:var(--font-badge)" title="전략 생성 일시">${createdShort}</span>
          </div>
        </td>
        <td>${sideBadge(s.side, s.leverage)}${s.strategy_type === 'auto_bb_break' ? (s.side === 'LONG' ? '<br><span style="display:inline-block;background:linear-gradient(135deg,#22c55e,#16a34a);color:#fff;padding:1px 5px;border-radius:3px;font-size:9px;font-weight:bold;margin-top:1px" title="🤖 v174 BB 자동 진입 LONG!">🤖</span>' : '<br><span style="display:inline-block;background:linear-gradient(135deg,#dc2626,#f97316);color:#fff;padding:1px 5px;border-radius:3px;font-size:9px;font-weight:bold;margin-top:1px" title="🤖 v174 BB 자동 진입 SHORT!">🤖</span>') : ''}</td><!-- 🌟 2026-08-25 UI 컴팩트: OBV/재진입 배지 = 심볼 col 과 중복 → 방향 col 에서 제거 (사장님 「가로 너무 길어」!). 자동LONG/SHORT = side 반복 = 아이콘만 -->
        <td>${stateCell}${blockBadge(s)}</td><!-- 2026-09-05: ⏸ 대기 사유 = 「상태」 — 심볼 열이 한 줄로 늘어나 표가 화면을 넘던 원인 -->
        <td>${stage}</td>
        <td class="num">${entry}</td>
        <td class="num">${qty}</td>
        <td class="num">${pnl}</td>
        <td>${stopBtn}</td>
      </tr>${showBinanceCompare ? _binanceCompareRow(s) : ''}${(!isTerminal && typeof activityRowHtml === 'function') ? activityRowHtml(s) : ''}`;
    }).join('');
    // 📨 Fix 517: 인스턴스 줄 아래 최근 텔레그램·진행 (60초에 한 번 조회, 다시 그릴 땐 마지막 값)
    if (typeof loadStrategyActivity === 'function') loadStrategyActivity();
    // 🩹 Fix 395: 상한에 걸린 나머지는 버튼으로 (한 번에 다 그리면 브라우저가 멈춘다).
    if (_hiddenByCap > 0) {
      tbody.insertAdjacentHTML('beforeend',
        `<tr><td colspan="9" class="text-center text-xs py-2 bg-slate-900/60">
          <span class="text-slate-400">${_totalRows}건 중 ${_rows.length}건 표시 · 나머지 ${_hiddenByCap}건 숨김</span>
          <button onclick="showMoreStrategies(${STRATEGY_ROW_LIMIT})" class="btn-ghost btn ml-2" style="padding:2px 8px">
            +${STRATEGY_ROW_LIMIT} 더 보기</button>
          <button onclick="showMoreStrategies(0)" class="btn-ghost btn ml-1" style="padding:2px 8px"
            title="⚠ 수천 건이면 브라우저가 몇 초 멈출 수 있습니다">전부 표시</button>
        </td></tr>`);
    }
  } catch (err) { toast('전략 조회 실패: ' + err.message, 'error'); }
}

// 2026-06-05 신규: 💰 수동 익절 모달 — 사장님 보유 포지션 의 N% 시장가 청산.
// 빠른 선택 (25/50/75/100%) + 직접 입력 + 미리보기 + 확인 (실수 방지).
function openManualTPModal(strategyId, symbol, side, currentQty, avgEntry, leverage) {
  // 기존 모달 있으면 제거 (중복 방지)
  const existing = document.getElementById('manual-tp-modal');
  if (existing) existing.remove();

  const sideEmoji = side === 'SHORT' ? '📉' : '📈';
  const modal = document.createElement('div');
  modal.id = 'manual-tp-modal';
  modal.style.cssText = 'position:fixed; inset:0; background:rgba(0,0,0,0.7); z-index:9999; display:flex; align-items:center; justify-content:center;';
  modal.innerHTML = `
    <div style="background:#1e293b; padding:24px; border-radius:8px; max-width:480px; width:90%; border:2px solid #16a34a; box-shadow:0 0 20px rgba(22,163,74,0.5);">
      <h3 style="color:#86efac; font-size:18px; margin:0 0 12px; font-weight:bold">
        💰 수동 익절 — ${sideEmoji} ${symbol} ${side}
      </h3>
      <div style="background:#0f172a; padding:12px; border-radius:4px; margin-bottom:16px; font-family:monospace; font-size:var(--font-md); color:#cbd5e1">
        <div>📦 현재 보유: <span style="color:#fbbf24">${currentQty.toFixed(4)} qty</span></div>
        <div>💵 평단가: <span style="color:#94a3b8">${avgEntry.toFixed(6)} USDT</span></div>
        <div>⚡ 레버리지: <span style="color:#94a3b8">${leverage}x</span></div>
      </div>
      <label style="color:#cbd5e1; font-size:var(--font-md); display:block; margin-bottom:8px">
        ⚡ 빠른 선택 (보유 포지션 의 N%):
      </label>
      <!-- 🚨 Fix 279 (2026-09-02 사장님): "5% 10% 15% 이렇게 100%까지" +
           "선택하면 선택한게 반전되어야 하는데" — 옛 코드는 25% 버튼에만 초록색이
           **HTML 에 박혀 있어서** 다른 버튼을 눌러도 하이라이트가 움직이지 않았다
           (파란 테두리는 브라우저 포커스링일 뿐, 선택 표시가 아니었다).
           → 버튼을 배열에서 생성하고, 선택 표시는 _syncManualTPButtons 한 곳에서만 칠한다. -->
      <div id="manual-tp-quick"
           style="display:grid; grid-template-columns:repeat(5, 1fr); gap:5px; margin-bottom:12px">
        ${_MTP_STEPS.map(p => `
        <button type="button" data-mtp="${p}" aria-pressed="false"
                onclick="_setManualTPPercent(${p}, ${currentQty})"
                class="btn btn-ghost mtp-quick"
                style="padding:6px 4px; font-size:var(--font-md)">${p === 100 ? '100% 전체' : p + '%'}</button>`).join('')}
      </div>
      <label style="color:#cbd5e1; font-size:var(--font-md); display:block; margin-bottom:4px">
        🎯 또는 직접 입력 (1~100%):
      </label>
      <input type="number" id="manual-tp-percent" min="1" max="100" step="1" value="25"
             oninput="_updateManualTPPreview(${currentQty})"
             style="width:100%; padding:8px; background:#0f172a; border:1px solid #475569; border-radius:4px; color:#fff; font-family:monospace; font-size:var(--font-lg); margin-bottom:12px"/>
      <div id="manual-tp-preview" style="background:#0f172a; padding:12px; border-radius:4px; margin-bottom:16px; border-left:3px solid #16a34a">
        <div style="color:#86efac; font-size:var(--font-md); margin-bottom:4px">📊 청산 미리보기:</div>
        <div id="manual-tp-preview-content" style="color:#fbbf24; font-family:monospace; font-size:var(--font-lg)">
          ${(currentQty * 0.25).toFixed(4)} qty (= ${currentQty.toFixed(4)} x 25%)
        </div>
        <div id="manual-tp-preview-remaining" style="color:#94a3b8; font-family:monospace; font-size:var(--font-sm); margin-top:4px">
          남은 수량: ${(currentQty * 0.75).toFixed(4)} qty
        </div>
      </div>
      <div style="display:flex; gap:8px; justify-content:flex-end">
        <button onclick="_closeManualTPModal()" class="btn btn-ghost" style="padding:8px 16px">취소</button>
        <button onclick="_confirmManualTP(${strategyId}, '${symbol}', '${side}', ${currentQty})"
                class="btn btn-success"
                style="padding:8px 16px; background:#16a34a; color:white; font-weight:bold">
          💰 시장가 청산
        </button>
      </div>
      <p style="color:#fca5a5; font-size:var(--font-sm); margin-top:12px; text-align:center">
        ⚠️ 시장가 즉시 체결 — 취소 불가. 신중히 진행.
      </p>
    </div>
  `;
  document.body.appendChild(modal);
  _syncManualTPButtons(25);             // Fix 279: 초기 선택 표시
}

// Fix 279 사장님: "5% 10% 15% 이렇게 100%까지"
const _MTP_STEPS = Array.from({ length: 20 }, (_, i) => (i + 1) * 5);

function _setManualTPPercent(percent, currentQty) {
  document.getElementById('manual-tp-percent').value = percent;
  _updateManualTPPreview(currentQty);   // 선택 반전은 여기 한 곳에서만 (단일 진실)
}

// 🚨 Fix 279: 선택된 버튼 **하나만** 칠한다. 직접 입력해도 같은 함수가 돌므로
//   버튼과 입력칸이 항상 같은 값을 가리킨다 (옛 버그 = 25% 가 계속 초록).
function _syncManualTPButtons(percent) {
  const p0 = Number(percent);
  document.querySelectorAll('#manual-tp-quick .mtp-quick').forEach(b => {
    const p = Number(b.dataset.mtp);
    const on = p === p0;
    const full = p === 100;
    b.style.background = on ? (full ? '#dc2626' : '#16a34a')
                            : (full ? 'rgba(220,38,38,0.22)' : '');
    b.style.color = on ? '#ffffff' : (full ? '#fca5a5' : '');
    b.style.fontWeight = on ? 'bold' : '';
    b.style.boxShadow = on ? '0 0 0 2px #86efac inset' : '';
    b.setAttribute('aria-pressed', on ? 'true' : 'false');
  });
}

function _updateManualTPPreview(currentQty) {
  const percent = Number(document.getElementById('manual-tp-percent').value || 0);
  _syncManualTPButtons(percent);        // Fix 279: 버튼 선택 표시를 값에 맞춘다
  const target = currentQty * percent / 100;
  const remaining = currentQty - target;
  document.getElementById('manual-tp-preview-content').textContent =
    `${target.toFixed(4)} qty (= ${currentQty.toFixed(4)} x ${percent}%)`;
  document.getElementById('manual-tp-preview-remaining').textContent =
    `남은 수량: ${remaining.toFixed(4)} qty`;
}

function _closeManualTPModal() {
  const modal = document.getElementById('manual-tp-modal');
  if (modal) modal.remove();
}

async function _confirmManualTP(strategyId, symbol, side, currentQty) {
  const percent = Number(document.getElementById('manual-tp-percent').value || 0);
  if (percent <= 0 || percent > 100) {
    toast('⚠️ 비율 1~100% 사이로 입력하세요', 'error');
    return;
  }
  const target = (currentQty * percent / 100).toFixed(4);
  if (!confirm(`💰 수동 익절 확인\n\n${symbol} ${side} 의 ${percent}% (${target} qty) 시장가 청산 진행할까요?\n\n⚠️ 즉시 체결 — 취소 불가.`)) {
    return;
  }
  try {
    // 2026-06-05 fix: api() 가 자동 JSON.stringify + Content-Type 설정
    // → body 는 object 그대로 전달 (수동 stringify X = double encoding 422 에러 방지)
    const r = await api(`/strategies/${strategyId}/manual-tp`, {
      method: 'POST',
      body: {percent: percent},
    });
    toast(`✅ ${r.message || '수동 익절 완료'}`, 'success');
    _closeManualTPModal();
    // 즉시 새로고침
    refreshStrategies();
    if (typeof loadBalance === 'function') loadBalance();  // 🌟 즉시 잔액 갱신 (수동 익절 = margin release)
  } catch (e) {
    toast(`❌ 수동 익절 실패: ${e.message || e}`, 'error');
  }
}


// 🌟 2026-06-08 사장님 trailing retrace 옵션 (Phase 3)
// spec: TRAILING_RETRACE_POLICY_SPEC_2026-06-08.md
// 드롭다운 변경 즉시 PATCH = 다음 risk evaluation cycle 부터 적용 (= 새로고침 X)
async function updateTrailingRetrace(strategyId, pctStr) {
  const pct = Number(pctStr);
  if (![5, 10, 15, 20].includes(pct)) {
    toast(`❌ 옵션 오류: ${pctStr}`, 'error');
    return;
  }
  try {
    await api(`/strategies/${strategyId}/trailing-retrace`, {
      method: 'PATCH',
      body: { pct: pct },
    });
    toast(`✅ Trailing retrace -${pct}% 적용 (다음 cycle 부터)`, 'success');
    // 즉시 새로고침 = UI 의 selected 값 확인
    refreshStrategies();
  } catch (e) {
    toast(`❌ 변경 실패: ${e.message || e}`, 'error');
  }
}

// 🌟 2026-06-08 사장님 TP1 임계 옵션 (Phase 3)
// 🌟 2026-06-10 v30 사장님 결정: Crisis 폐기 + 사장님 옵션 = 항상 우선!
// 사장님 명시: "TP1 단계 시작을 전략에 세팅을 상황에 따라 선택하면 바로 적용되어야 해"
// = 사장님 선택 = 즉시 PATCH + 즉시 적용 (= 다음 10초 risk cycle)
async function updateTp1Threshold(strategyId, pctStr) {
  const pct = Number(pctStr);
  // 🚨 v116 fix: 신 옵션 (0=끔, 30~300) 추가!
  if (![0, 10, 15, 20, 25, 30, 35, 40, 45, 50, 100, 200, 300].includes(pct)) {
    toast(`❌ 옵션 오류: ${pctStr}`, 'error');
    return;
  }
  // 🌟 2026-07-02 사장님 옵션 A (헌법 갱신!): TP1 dropdown 변경 시 = confirm 모달!
  // 🚨 v116: 「끔」(0) 선택 시 = 신 메시지!
  const confirmMsg = pct === 0
    ? `🚫 TP 완전 끔!\n\n` +
      `📌 전략 #${strategyId} = TP 자동 발동 X!\n\n` +
      `⚠️ 사장님 100% 수동 관리:\n` +
      `   • 자동 TP 청산 = 안 됨!\n` +
      `   • 사장님 = 「💰 수동 익절」 직접!\n` +
      `   • SL = 여전히 작동 (별도)!\n\n` +
      `✅ 진행하시겠습니까?`
    : `🚨 TP1 옵션 변경 = TP1 +${pct}%!\n\n` +
      `📌 사장님 선택:\n` +
      `   전략 #${strategyId} = TP1 = +${pct}% ROI 도달 시 익절!\n\n` +
      `⚠️ 인지 필요:\n` +
      `   • 10~25% = 빠른/표준/큰 익절\n` +
      `   • 30~50% = 큰 익절 목표!\n` +
      `   • 100~300% = 매우 큰 익절! (사장님 자율!)\n\n` +
      `✅ 진행하시겠습니까?`;
  if (!confirm(confirmMsg)) {
    // 사장님 취소 = dropdown 원위치 복원!
    refreshStrategies();
    return;
  }
  try {
    await api(`/strategies/${strategyId}/tp1-threshold`, {
      method: 'PATCH',
      body: { pct: pct },
    });
    toast(`✅ TP1 +${pct}% 즉시 적용 (사장님 자율)`, 'success');
    refreshStrategies();
  } catch (e) {
    toast(`❌ 변경 실패: ${e.message || e}`, 'error');
  }
}

// 🛑 2026-06-24 사장님: 손실 한도 강제 청산 전략별 override (전역 우선).
// value = "inherit" | "off" | "on:5|10|15|20". 즉시 PATCH = 다음 risk cycle 적용.
// spec: FORCE_SL_LOSS_LIMIT_SPEC_2026-06-24.md
async function updateForceSl(strategyId, value) {
  let body, label;
  if (value === 'inherit') {
    body = { mode: 'inherit' }; label = '전역 설정 따름';
  } else if (value === 'off') {
    body = { mode: 'off' }; label = '이 전략 끔';
  } else if (value.startsWith('on:')) {
    const roi = Number(value.slice(3));
    // 🌟 v131 사장님 (2026-08-09): 강제 SL 옵션 확장 = 0 (끔) + 5~100 (16개!)
    // 옛 [5, 10, 15, 20] = JS 검증 = v131 신 값 옵션 오류!
    // 신: 0/5/10/15/20/25/30/35/40/45/50/60/70/80/90/100 = 모두 허용!
    const _ALLOWED = [0, 5, 10, 15, 20, 25, 30, 35, 40, 45, 50, 60, 70, 80, 90, 100];
    if (!_ALLOWED.includes(roi)) { toast(`❌ 옵션 오류: ${value}`, 'error'); return; }
    body = { mode: 'on', roi }; label = `이 전략 -${roi}%`;
  } else {
    toast(`❌ 옵션 오류: ${value}`, 'error'); return;
  }
  try {
    await api(`/strategies/${strategyId}/force-sl`, { method: 'PATCH', body });
    toast(`✅ 강제 청산 ${label} (다음 cycle 부터)`, 'success');
    refreshStrategies();
  } catch (e) {
    toast(`❌ 변경 실패: ${e.message || e}`, 'error');
  }
}

// 🌟 2026-06-09 사장님 신 기능: 단계별 진입예정가 + 자본 popup
// 호출: 「단계」 컬럼 클릭 = 진입한 단계 + 미진입 단계 + 진입예정가 + 자본 + 청산가 모두 표시
async function openStageDetailModal(strategyId, symbol, side) {
  const existing = document.getElementById('stage-detail-modal');
  if (existing) existing.remove();

  const sideIcon = side === 'SHORT' ? '📉' : '📈';
  const sideColor = side === 'SHORT' ? 'text-red-400' : 'text-green-400';

  const modal = document.createElement('div');
  modal.id = 'stage-detail-modal';
  modal.style.cssText = 'position:fixed;inset:0;background:rgba(0,0,0,0.7);z-index:9999;display:flex;align-items:center;justify-content:center;padding:20px';
  modal.innerHTML = `
    <div class="card rounded-xl p-4" style="max-width:900px;width:90vw;max-height:90vh;overflow-y:auto;background:#0f172a;border:1px solid #475569">
      <div class="flex justify-between items-center mb-3">
        <h2 class="text-lg font-bold">📋 전략 #${strategyId} ${sideIcon} ${symbol} <span class="${sideColor}">${side}</span> — 단계별 상세</h2>
        <button onclick="document.getElementById('stage-detail-modal').remove()" class="text-slate-400 hover:text-white text-xl">✕</button>
      </div>
      <div id="stage-detail-content" class="text-center text-slate-500 py-8">로딩 중...</div>
    </div>
  `;
  document.body.appendChild(modal);
  modal.addEventListener('click', (e) => { if (e.target === modal) modal.remove(); });

  try {
    const [stagePlans, strategy] = await Promise.all([
      api(`/strategies/${strategyId}/stage-plans`),
      api(`/strategies/${strategyId}`),
    ]);
    const sLev = Number(strategy.leverage || 1) || 1;
    const sAvg = Number(strategy.avg_entry_price || 0);
    const startPrice = Number(strategy.start_price || 0);
    const MMR = 0.005;
    let cumQty = 0, cumNotional = 0;
    if (sAvg > 0 && strategy.current_position_qty) {
      cumQty = Math.abs(Number(strategy.current_position_qty));
      cumNotional = cumQty * sAvg;
    }
    const rows = stagePlans.map(p => {
      const stageNo = p.stage_no;
      const cap = Number(p.planned_capital || 0);
      const triggerPrice = Number(p.trigger_price || 0);
      const triggered = p.is_triggered;
      const triggerPct = p.trigger_percent ? Number(p.trigger_percent).toFixed(1) + '%' : '-';
      const expectedQty = (cap > 0 && triggerPrice > 0 && sLev > 0) ? (cap * sLev / triggerPrice) : 0;
      let avgPriceForStage = 0;
      let liqPriceForStage = 0;
      if (triggered) {
        avgPriceForStage = sAvg;
      } else if (triggerPrice > 0 && expectedQty > 0) {
        const newCumQty = cumQty + expectedQty;
        const newCumNotional = cumNotional + (expectedQty * triggerPrice);
        avgPriceForStage = newCumQty > 0 ? newCumNotional / newCumQty : 0;
      }
      if (avgPriceForStage > 0 && sLev > 0) {
        liqPriceForStage = side === 'SHORT'
          ? avgPriceForStage * (1 + 1/sLev - MMR)
          : avgPriceForStage * (1 - 1/sLev + MMR);
      }
      const status = triggered
        ? '<span class="text-emerald-400">✅ 진입</span>'
        : '<span class="text-slate-500">⏳ 대기</span>';
      const stageColor = triggered ? 'text-emerald-300' : 'text-slate-300';
      return `<tr class="border-b border-slate-700">
        <td class="py-2 px-2 text-center ${stageColor} font-semibold">${stageNo}단계</td>
        <td class="py-2 px-2 text-center">${status}</td>
        <td class="py-2 px-2 text-right font-mono">${cap.toFixed(0)} USDT</td>
        <td class="py-2 px-2 text-center font-mono text-slate-400">${triggerPct}</td>
        <td class="py-2 px-2 text-right font-mono text-amber-300">${triggerPrice > 0 ? triggerPrice.toFixed(8).replace(/\\.?0+$/, '') : '-'}</td>
        <td class="py-2 px-2 text-right font-mono text-blue-300">${avgPriceForStage > 0 ? avgPriceForStage.toFixed(8).replace(/\\.?0+$/, '') : '-'}</td>
        <td class="py-2 px-2 text-right font-mono text-red-300">${liqPriceForStage > 0 ? liqPriceForStage.toFixed(8).replace(/\\.?0+$/, '') : '-'}</td>
        <td class="py-2 px-2 text-right font-mono text-slate-300">${expectedQty > 0 ? expectedQty.toFixed(4) : '-'}</td>
      </tr>`;
    }).join('');
    const totalCap = stagePlans.reduce((sum, p) => sum + Number(p.planned_capital || 0), 0);
    const triggeredCap = stagePlans.filter(p => p.is_triggered).reduce((sum, p) => sum + Number(p.planned_capital || 0), 0);
    const remainingCap = totalCap - triggeredCap;
    document.getElementById('stage-detail-content').innerHTML = `
      <div class="mb-3 text-xs text-slate-400">
        💰 시작가: <b class="text-amber-300">${startPrice > 0 ? startPrice : '-'}</b> ·
        💼 자본 총합: <b class="text-amber-300">${totalCap.toFixed(0)} USDT</b> ·
        ✅ 진입 완료: <b class="text-emerald-400">${triggeredCap.toFixed(0)} USDT</b> ·
        ⏳ 미진입 예약: <b class="text-blue-300">${remainingCap.toFixed(0)} USDT</b> ·
        ⚡ 레버리지: <b>${sLev}x</b>
      </div>
      <table class="w-full text-sm" style="border-collapse:collapse">
        <thead>
          <tr class="border-b border-slate-600 text-slate-400 text-xs">
            <th class="py-2 px-2 text-center">단계</th>
            <th class="py-2 px-2 text-center">상태</th>
            <th class="py-2 px-2 text-right">자본 (USDT)</th>
            <th class="py-2 px-2 text-center">트리거 %</th>
            <th class="py-2 px-2 text-right">진입예정가 🎯</th>
            <th class="py-2 px-2 text-right">누적 평단 📊</th>
            <th class="py-2 px-2 text-right">청산가 ⚠️</th>
            <th class="py-2 px-2 text-right">예상 수량</th>
          </tr>
        </thead>
        <tbody>${rows}</tbody>
      </table>
      <div class="mt-3 text-xs text-slate-500 text-center">
        🎯 진입예정가 = backend 계산 (시작가 + 누적 trigger %) ·
        📊 누적 평단 = 진입한 단계 후 미진입 진입 시 가상 평단 ·
        ⚠️ 청산가 = isolated 마진 기준
      </div>
      <div class="mt-3 flex justify-center gap-2">
        <button onclick="editStrategy(${strategyId}); document.getElementById('stage-detail-modal').remove();" class="btn-warning btn text-sm" style="padding:6px 12px">✏️ 수정 모드로 이동</button>
        <button onclick="document.getElementById('stage-detail-modal').remove()" class="btn-ghost btn text-sm" style="padding:6px 12px">닫기</button>
      </div>
    `;
  } catch (e) {
    document.getElementById('stage-detail-content').innerHTML = `<p class="text-red-400 py-4">❌ 로드 실패: ${e.message || e}</p>`;
  }
}

// 🚨 사장님 요구 (2026-08-21): 「단가 실시간 반영 안 됨」 fix!
// = 활성 전략 목록 = 매 5초 자동 새로고침!
// = unrealized_pnl / mark_price 실시간 표시!
// = document.hidden = 백그라운드 탭 = skip (API 부담 절약!)
(function _autoRefreshStrategiesRealtime() {
  let _refreshing = false;
  setInterval(async () => {
    if (document.hidden) return;
    if (_refreshing) return;  // 이전 fetch 아직 실행 중 = skip!
    if (typeof refreshStrategies !== 'function') return;
    _refreshing = true;
    try {
      await refreshStrategies();
    } catch (e) {
      // silent fail (network 순간 오류 등 = 다음 5s에 다시 시도!)
    } finally {
      _refreshing = false;
    }
  }, 5000);  // 5초!
})();



// ═══════════════════════════════════════════════════════════════════════
// 🌟 Fix 301 (2026-09-03 사장님): 재진입 「대기 모니터링」을 화면에 남긴다.
//
//   사장님: "대기 모니터링도 전략 인스턴스에 남겨두고 종료 숨김 처럼
//            선택적으로 볼수 있게 하는것도 좋은것 같아"
//
//   청산된 전략은 「종료 숨김」으로 감춰도, **재진입 감시는 계속 보여야 한다.**
//   그래서 목록과 완전히 분리된 접이식 패널로 둔다 (기본 접힘 = 「선택적으로」).
//
//   🚨 목록과 **별도 호출**이라 이게 실패해도 전략 목록은 그대로 뜬다.
//      (Fix 201 과 같은 방식 — 부가 정보가 본 화면을 죽이면 안 된다.)
// ═══════════════════════════════════════════════════════════════════════

const _RWL_OPEN_KEY = 'reentryWatchlistOpen';

function toggleReentryWatchlist() {
  const open = !(localStorage.getItem(_RWL_OPEN_KEY) === '1');
  localStorage.setItem(_RWL_OPEN_KEY, open ? '1' : '0');
  _renderReentryWatchlist(window.__REENTRY_WATCHLIST);
}

function _rwlIsOpen() {
  return localStorage.getItem(_RWL_OPEN_KEY) === '1';
}

async function refreshReentryWatchlist() {
  try {
    const d = await api('/reentry-alerts/watchlist');
    window.__REENTRY_WATCHLIST = d;
    _renderReentryWatchlist(d);
  } catch (_e) {
    // 조회 실패는 조용히 — 전략 목록을 가리면 안 된다
    _renderReentryWatchlist(null);
  }
}

function _rwlEsc(s) {
  return String(s == null ? '' : s).replace(/[&<>"']/g, (c) => ({
    '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;',
  }[c]));
}

function _renderReentryWatchlist(d) {
  const box = document.getElementById('reentry-watchlist');
  if (!box) return;

  // 워커 기록이 없다 = 「감시 대상 없음」이 아니라 「워커가 안 돌고 있을 수 있다」.
  // 이 둘을 같은 화면으로 보여주면 고장을 정상으로 착각한다.
  if (!d || d.stale) {
    box.innerHTML = '<div class="text-xs text-slate-500 px-2 py-1">'
      + '⏳ 재진입 대기 — <span class="text-amber-400">기록 없음</span>'
      + ' <span class="text-slate-600">(워커 미가동 또는 기록 만료)</span></div>';
    return;
  }

  const items = d.items || [];
  const waiting = d.waiting || 0;
  const open = _rwlIsOpen();

  // 사유별 요약 (접힌 상태에서도 한 줄로 상황을 안다)
  const byReason = {};
  items.forEach((it) => {
    if (it.entered) return;
    const k = it.reason_ko || '조건 확인 중';
    byReason[k] = (byReason[k] || 0) + 1;
  });
  const summary = Object.entries(byReason)
    .sort((a, b) => b[1] - a[1])
    .map(([k, v]) => `${_rwlEsc(k)} ${v}`)
    .join(' · ') || '없음';

  let html = ''
    + '<div class="flex items-center gap-2 px-2 py-1 cursor-pointer select-none"'
    + '     onclick="toggleReentryWatchlist()">'
    + `  <span class="text-xs text-slate-300">${open ? '▾' : '▸'} ⏳ 재진입 대기</span>`
    + `  <span class="text-xs font-semibold text-cyan-400">${waiting}건</span>`
    + `  <span class="text-xs text-slate-500 truncate">${summary}</span>`
    + '</div>';

  if (open) {
    if (!items.length) {
      html += '<div class="text-xs text-slate-500 px-3 pb-2">'
        + '24시간 내 청산된 자동 진입 종목이 없습니다.</div>';
    } else {
      html += '<div class="overflow-x-auto px-2 pb-2"><table class="min-w-max text-xs">'
        + '<thead><tr class="text-slate-500">'
        + '<th class="text-left pr-3 font-normal">심볼</th>'
        + '<th class="text-left pr-3 font-normal">방향</th>'
        + '<th class="text-right pr-3 font-normal">반등</th>'
        + '<th class="text-right pr-3 font-normal">필요</th>'
        + '<th class="text-left pr-3 font-normal">지금 왜 대기중인가</th>'
        + '</tr></thead><tbody>';
      items.forEach((it) => {
        const rb = (it.rebound_pct == null) ? null : Number(it.rebound_pct);
        const need = (it.rebound_need_pct == null) ? null : Number(it.rebound_need_pct);
        // 반등이 필요치에 닿았는지 = 「곧 들어갈 것」을 눈에 띄게
        const close = (rb != null && need != null && rb >= need);
        const rbCls = rb == null ? 'text-slate-600'
          : (close ? 'text-emerald-400' : (rb < 0 ? 'text-rose-400' : 'text-slate-300'));
        html += '<tr class="border-t border-slate-800">'
          + `<td class="pr-3 py-0.5 text-slate-200">${_rwlEsc(it.symbol)}</td>`
          + `<td class="pr-3 py-0.5 ${it.side === 'LONG' ? 'text-emerald-400' : 'text-rose-400'}">`
          + `${_rwlEsc(it.side)}</td>`
          + `<td class="pr-3 py-0.5 text-right ${rbCls}">`
          + `${rb == null ? '-' : rb.toFixed(2) + '%'}</td>`
          + `<td class="pr-3 py-0.5 text-right text-slate-500">`
          + `${need == null ? '-' : need.toFixed(1) + '%'}</td>`
          + `<td class="pr-3 py-0.5 ${it.entered ? 'text-emerald-400' : 'text-slate-400'}">`
          + `${_rwlEsc(it.reason_ko)}</td>`
          + '</tr>';
      });
      html += '</tbody></table>';
      if (d.updated_at) {
        html += `<div class="text-[10px] text-slate-600 pt-1">갱신 ${_rwlEsc(
          new Date(d.updated_at).toLocaleTimeString('ko-KR'))}</div>`;
      }
      html += '</div>';
    }
  }
  box.innerHTML = html;
}
