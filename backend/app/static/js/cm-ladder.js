/**
 * Create-Modal — 🪜 급등 숏 사다리 채우기 + 👥 서브계정에도 같이 넣기 (Fix 572, 2026-12-20).
 *
 * 사장님: 「첫숏 진입 1000  +30% 1000 2단계  +30 3단계 2000 으로 진입하는 로직」 · 「새전략 (기존방식)으로 구성해서 진행하고 관리」
 *         · 「복제도 같이 해서 사용할수 있게 해줘」
 *   버튼은 칸만 채운다 — 주문은 사장님이 「🚀 전략 시작」을 눌러야 나간다. 채운 뒤 칸마다 고칠 수 있다.
 *   레버리지 1배 = Claude가 정함: 2배면 2단계까지 들어간 뒤의 강제청산가(시작가의 약 1.69배)가 3단계 가격(1.69배)과 겹쳐 3단계가 못 들어간다.
 *
 * 순수 함수: ladderPrices · wantCopySubs(칸 읽기) · startOptions · copyResultText.  나머지는 DOM.
 */
const SHORT_LADDER = { capitals: [1000, 1000, 2000], triggers: [null, 30, 30], leverage: 1 };

function ladderPrices(start, triggers) {
  let p = Number(start);
  if (!(p > 0)) return [];
  return triggers.map((t) => (p *= 1 + (Number(t) || 0) / 100));
}

function _setVal(id, v) {
  const el = document.getElementById(id);
  if (el) el.value = v;
  return el;
}

function applyShortLadder() {
  if (cmState.editingStrategyId || cmState._triggerMode === 'OBV_REVERSE') return;
  cmState._ladder572 = true;
  setCmMode('direct');
  setCmSide('SHORT');                       // 레버리지를 기본값으로 되돌리므로 먼저
  for (let i = 1; i <= 10; i++) {
    _setVal('cm-cap-' + i, SHORT_LADDER.capitals[i - 1] || '');
    _setVal('cm-add-margin-' + i, '');
    const t = SHORT_LADDER.triggers[i - 1];
    if (t) { const el = _setVal('cm-trg-' + i, t); if (el) el.removeAttribute('data-default'); }
  }
  _setVal('cm-leverage', SHORT_LADDER.leverage);
  cmLeverageManuallyEdited = true;
  const sym = (document.getElementById('cm-symbol')?.value || '').trim();
  if (sym && !document.getElementById('cm-start-price')?.value && typeof _cmCurrentPrice !== 'undefined' && _cmCurrentPrice > 0) fillStartPrice('current');
  onCapitalsChange();
  if (typeof _refreshLiveCalc === 'function') _refreshLiveCalc();
  _ladderNote();
}

function _ladderNote() {
  const el = document.getElementById('cm-ladder-note');
  if (!el) return;
  const p = ladderPrices(document.getElementById('cm-start-price')?.value, SHORT_LADDER.triggers);
  const at = p.length ? ` — 시작가 기준 ${p.map((x) => Number(x.toPrecision(5))).join(' → ')}` : '';
  el.innerHTML = `숏 · 1배 · 합계 4,000 USDT${at}. 종목·시작가 확인 → 「📋 미리보기」 → 「🚀 전략 시작」 순서로 눌러야 주문이 나갑니다.<br>`
    + '3단계까지 들어가면 평균가는 시작가의 약 1.37배입니다. <b>기존 방식은 자동 손절이 없습니다.</b> '
    + '레버리지를 2배로 올리면 3단계 전에 강제청산될 수 있습니다.';
  el.classList.remove('hidden');
}

function finishLadderOpen() {               // 모달이 여는 동안 이전 전략 자동 채움이 사다리 값을 덮었을 때
  if (cmState && cmState._ladder572) applyShortLadder();
}

function showLadderExtras(showLadder, showCopy) {
  document.getElementById('cm-ladder-btn')?.classList.toggle('hidden', !showLadder);
  document.getElementById('cm-ladder-note')?.classList.add('hidden');
  const box = document.getElementById('cm-copy-subs');
  const wrap = document.getElementById('cm-copy-subs-wrap');
  if (box) box.checked = false;             // 열 때마다 꺼진 채로
  if (wrap) { wrap.style.display = 'none'; wrap._seq = (wrap._seq || 0) + 1; }   // 앞 창의 늦은 응답은 버린다
  if (wrap) wrap._allowed = !!showCopy;
  if (showCopy && wrap) _loadCopyTargets(wrap);
}

// 🏦 Fix 595: 서브계정을 고르면 숨기고 체크를 푼다 · 주 계정으로 돌아오면 다시 보인다
function refreshCopyChoice() {
  const wrap = document.getElementById('cm-copy-subs-wrap');
  if (!wrap) return;
  if (isSubAccount(cmState.accountId)) {
    const box = document.getElementById('cm-copy-subs');
    if (box) box.checked = false;
    wrap.style.display = 'none';
    wrap._seq = (wrap._seq || 0) + 1;
  } else if (wrap._allowed && wrap.style.display === 'none') {
    _loadCopyTargets(wrap);
  }
}

async function _loadCopyTargets(wrap) {
  const mine = (wrap._seq = (wrap._seq || 0) + 1);
  try {
    const r = await api('/strategies/copy/targets');
    if (mine !== wrap._seq || isSubAccount(cmState.accountId) || cmState._triggerMode === 'OBV_REVERSE' || !r.enabled || !r.targets.length) return;
    document.getElementById('cm-copy-subs-text').textContent =
      '👥 서브계정에도 같이 넣기 — ' + r.targets.map((t) => `#${t.account_id} ${Math.round(Number(t.ratio) * 100)}%`).join(' · ');
    wrap.style.display = 'flex';
  } catch (_e) { /* 못 읽으면 칸을 보이지 않는다 — 주 계정만 시작 */ }
}

function wantCopySubs() {
  const wrap = document.getElementById('cm-copy-subs-wrap');
  return !!(wrap && wrap.style.display !== 'none' && !isSubAccount(cmState.accountId) && cmState._triggerMode !== 'OBV_REVERSE' && document.getElementById('cm-copy-subs')?.checked);
}

function startOptions(copySubs) {
  return copySubs ? { method: 'POST', body: JSON.stringify({ copy_subs: true }) } : { method: 'POST' };
}

function copyResultText(res) {
  const m = String((res && res.message) || '');
  const i = m.indexOf('서브계정:');
  return i < 0 ? '' : ' 👥 ' + m.slice(i);
}
