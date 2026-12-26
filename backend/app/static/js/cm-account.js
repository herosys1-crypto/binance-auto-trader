/**
 * 🏦 Fix 595 (2026-12-26 사장님 「서버계정에서 새전략 기존방식 수동으로 관리 할수 있게」) — 새 전략 창의 계정 선택 + 목록의 서브계정 표시.
 *
 * - 처음 고른 계정은 늘 주 계정(쓸 수 없으면 아무것도 안 고른 채). 서브계정은 사람이 직접 고를 때만.
 * - 「이전 전략 불러오기」·자동 채움은 계정을 바꾸지 않는다. 수정 모드는 원래 계정으로 고정(다른 계정 선택 불가).
 * - 서브계정을 고르면 「서브계정에도 같이 넣기」는 숨긴다(주 계정 전략만 복제된다).
 */
let _acctInfo = null;        // { [id]: 계정 }
let _acctAsked = 0;

function rememberAccounts(rows) {
  _acctInfo = Object.fromEntries((rows || []).map((a) => [String(a.id), a]));
}

function pickDefaultAccount(rows) {
  return (rows || []).find((a) => a.is_primary === true) || null;
}

function isSubAccount(id) {
  const a = _acctInfo && _acctInfo[String(id)];
  return !!a && a.is_primary === false && !a.is_testnet;
}

function accountText(id) {
  const a = _acctInfo && _acctInfo[String(id)];
  if (!a) return `계정 #${id}`;
  const kind = a.is_testnet ? '테스트넷' : a.is_primary === true ? '주 계정' : a.is_primary === false ? '서브계정' : '계정';
  return `${kind} #${a.id}${a.label ? ` (${a.label})` : ''}`;
}

// 목록용 — 계정 정보를 아직 모르면 한 번만 물어보고 빈 칸(응답이 오면 목록을 다시 그린다)
function accountBadgeHtml(id) {
  if (!_acctInfo && Date.now() - _acctAsked > 60000) {
    _acctAsked = Date.now();
    api('/exchange-accounts').then((rows) => {
      rememberAccounts(rows);
      if (typeof refreshStrategies === 'function') refreshStrategies();   // 계정 이름·표시를 바로 채운다
    }).catch(() => {});
  }
  if (!isSubAccount(id)) return '';
  return `<span style="display:inline-block;background:#9a3412;color:#fff;padding:2px 6px;border-radius:4px;font-size:var(--font-badge);font-weight:bold;margin-left:4px" title="서브계정에서 직접 만든 전략 — 주문·청산이 모두 이 계정에서 나갑니다">🏦 ${escapeHtml(accountText(id))}</span>`;
}

function setCmAccount(id) {
  cmState.accountId = id;
  cmState._duplicateActive = false;          // 앞 계정에서 잰 중복 표시는 버린다
  const radio = document.querySelector(`input[name="cm-account"][value="${id}"]`);
  if (radio) radio.checked = true;
  if (typeof refreshCopyChoice === 'function') refreshCopyChoice();
  updateCmSubmit();
  if (cmState.preview && typeof loadBalanceForPreview === 'function') loadBalanceForPreview();
}

// 수정·재시작: 원래 전략의 계정으로 고정(쓸 수 없으면 비워서 시작을 막는다). 계정 목록을 그린 직후 한 번 부른다
function lockCmAccount(accountId) {
  let found = false;
  document.querySelectorAll('input[name="cm-account"]').forEach((r) => {
    const mine = r.value === String(accountId);
    found = found || mine;
    r.checked = mine;
    r.disabled = !mine;
  });
  setCmAccount(found ? accountId : null);
  if (!found) toast(`⚠️ 이 전략의 계정 #${accountId} 을 쓸 수 없어 수정·재시작할 수 없습니다. 계정 상태를 먼저 확인해 주세요.`, 'error');
}
