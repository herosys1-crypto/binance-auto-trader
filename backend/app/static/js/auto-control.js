/**
 * 🎛 Fix 374 (2026-09-16 사장님) — 자동매매 관제실 화면 로직.
 * 🗂 Fix 381 (2026-09-19 사장님) — "자동매매 전략 모두 한눈에 관리할수 있게 정리해서 한줄로 순서를 정해서 나열하고
 *    선택하면 풀다운 메뉴로 볼수있게 정리해줘 자동매매 전략이 너무 많이 복잡해"
 *    → 전략 한 줄씩(번호 = 서버 auto_control.LINE_ORDER) · 줄을 누르면 그 아래로 설정이 펼쳐진다 · 펼친 줄은 기억한다.
 * 🔘 Fix 383 (2026-09-19 사장님) — "전체 켜고 끄기도 좋은데 각각 자동매매에서도 켜고 끄는 기능을 만들어줘"
 *    → 각 줄 오른쪽에 바로 켜기/끄기 칸 · 각 묶음 제목에 「이 묶음 끄기」「그림자로」 (켜기 일괄 없음 · 게이트는 건드리지 않음).
 * 🗄 Fix 528 (2026-12-08 사장님) — "사용하지 않을 전략은 완전히 off 상태로 별도로 관리하고 사용가능한 전략만 자동매매 전략에 남겨두고
 *    전체사용유무를 관리 … 모두 사용으로 on을 해도 개별적으로 off 해서 관리할수 있어야 해"
 *    → 맨 위 「전체 사용」(= 전면 중단 스위치) · 줄마다 「사용」(켜기 칸) · 줄 펼침의 「🗄 보관」 → 맨 아래 「사용 안 함」 칸.
 *      전체를 켜도 끈 줄·보관 줄은 그대로 꺼져 있다. 다시 사용은 목록으로만 돌아오고 켜기 칸은 끔 그대로.
 *
 * 규칙 (Fix 374 그대로):
 *  · 이 화면은 설정만 바꾼다. 주문·청산은 없다.
 *  · 바꾼 칸은 파랗게 표시하고, 아래 띠의 「💾 저장」을 누를 때 **한 번에** 보낸다 (한 칸이라도 틀리면 전부 저장 안 함).
 *  · 자동매매 재개와 「on 으로 켜기」·게이트 풀기는 실자금이 나가는 조작이라 **확인창**을 띄운다.
 *  · 일괄 버튼은 끄기·그림자만 있다 (켜기 일괄은 서버가 거부한다).
 *
 * API: GET /auto-control/overview · PATCH /auto-control/settings · POST /auto-control/halt · POST /auto-control/bulk
 */
const API = '/api/v1';
let STATE = null;              // 마지막 overview 응답
const CHANGES = {};            // 키 -> 저장할 값 (사장님이 만진 것만)
const OPEN_KEY = 'autoControlOpen';
const OPEN = new Set(readOpen());

const HIDE_KEY = 'autoControlShowLowWin';
let SHOW_LOW = false;          // 🙈 Fix 546: 승률 90% 이하·미확인 줄 보기 (기본 숨김)
try { SHOW_LOW = localStorage.getItem(HIDE_KEY) === '1'; } catch (e) { /* 저장 못 읽으면 숨김 */ }

function readOpen() {
  try { return JSON.parse(localStorage.getItem(OPEN_KEY) || '[]'); } catch (e) { return []; }
}
function saveOpen() {
  try { localStorage.setItem(OPEN_KEY, JSON.stringify([...OPEN])); } catch (e) { /* 저장 못 해도 화면은 동작 */ }
}

function token() {
  return localStorage.getItem('access_token') || sessionStorage.getItem('access_token')
      || localStorage.getItem('accessToken') || '';
}

async function api(path, opts) {
  const o = Object.assign({ headers: {} }, opts || {});
  o.headers['Authorization'] = 'Bearer ' + token();
  if (o.body) o.headers['Content-Type'] = 'application/json';
  const r = await fetch(API + path, o);
  const text = await r.text();
  let data = null;
  try { data = text ? JSON.parse(text) : null; } catch (e) { data = { detail: text }; }
  if (!r.ok) throw new Error((data && data.detail) || ('HTTP ' + r.status));
  return data;
}

const esc = s => String(s == null ? '' : s).replace(/[&<>"']/g, c =>
  ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));

function msg(text, cls) {
  const el = document.getElementById('msg');
  el.className = cls || '';
  el.textContent = text || '';
}

// ──────────────────────── 불러오기 ────────────────────────
async function load() {
  try {
    STATE = await api('/auto-control/overview');
    Object.keys(CHANGES).forEach(k => delete CHANGES[k]);
    render();
  } catch (e) {
    document.getElementById('status').innerHTML =
      `<div class="status halted"><div><div class="big">❌ 불러오기 실패</div><div>${esc(e.message)}</div>
       <div class="muted">운영 화면에서 한 번 로그인한 뒤 열어야 합니다 (토큰 공유).</div></div></div>`;
  }
}

// ──────────────────────── 그리기 ────────────────────────
function render() {
  const s = STATE;
  document.getElementById('subtitle').textContent =
    `전략 ${s.summary.total}개 · 한 줄씩 순서대로 · 줄을 누르면 설정이 펼쳐집니다 · 갱신 ${
      new Date(s.generated_at).toLocaleTimeString('ko-KR')}` + (s.count_error ? ' · ⚠ 건수 집계 실패' : '');

  const exempt = s.panels.filter(p => !p.shelved && p.state === 'on' && p.halt_exempt).map(p => p.label);
  document.getElementById('status').innerHTML = s.halted
    ? `<div class="status halted">
         <div><div class="big">⛔ 자동매매 전체 사용: 끔 (전면 중단)</div>
           <div class="muted">사람이 만든 전략만 주문합니다${s.halt_reason ? ' · ' + esc(s.halt_reason) : ''}.
             ${exempt.length ? '예외로 도는 전략: <b>' + exempt.map(esc).join(', ') + '</b> · ' : ''}
             전체를 켜도 아래에서 <b>사용(실주문 ON)</b> 으로 둔 전략만 주문하고, 끈 전략·🗄 보관 전략은 그대로 꺼져 있습니다.</div></div>
         <button class="btn btn-go" onclick="setHalt(false)">▶ 전체 사용 켜기</button>
       </div>`
    : `<div class="status running">
         <div><div class="big">▶ 자동매매 전체 사용: 켬 — 실주문 ON ${s.summary.on}개가 주문합니다</div>
           <div class="muted">개별로 끈 전략·🗄 보관 전략은 전체 사용과 상관없이 꺼져 있습니다.</div></div>
         <button class="btn btn-danger" onclick="setHalt(true)">⛔ 전체 사용 끄기</button>
       </div>`;

  document.getElementById('ks').innerHTML = (s.kill_switches || []).length
    ? `<div class="ks">🛑 <b>Kill-Switch 작동 중</b> (계정 ${s.kill_switches.map(k => '#' + k.account_id).join(', ')}) —
        자동·수동을 가리지 않고 <b>모든</b> 주문이 막혀 있습니다. 운영 화면 상단 배너에서 해제하세요.</div>`
    : '';

  const c = s.summary;
  document.getElementById('summary').innerHTML = [
    ['실주문 ON', c.on, 'var(--on)'], ['그림자', c.shadow, 'var(--shadow)'], ['끔', c.off, 'var(--off)'],
    ['오늘 진입', c.entered_today, ''], ['지금 보유', c.live_now, ''], ['🗄 보관', c.shelved || 0, 'var(--off)'],
  ].map(([l, v, col]) => `<span class="chip">${l} <b style="${col ? 'color:' + col : ''}">${v}</b></span>`).join('');

  const q = (document.getElementById('q').value || '').trim().toLowerCase();
  const onlyOn = document.getElementById('only-on').checked;
  const match = p => isVisible(p, q, onlyOn);

  let html = globalItem();
  (s.sections || []).forEach(sec => {
    const list = s.panels.filter(p => p.section === sec && !p.shelved).filter(match);
    const shared = sec.startsWith('⑤') && !onlyOn && (SHOW_LOW || q || (s.shared_rule || []).some(x => CHANGES[x.key] !== undefined)) && (!q || '공용 규칙 가족'.includes(q) ||
      (s.shared_rule || []).some(x => (x.key + x.label).toLowerCase().includes(q)));
    if (!list.length && !shared) return;
    const sw = list.filter(isSwitchable);
    const hasMode3 = sw.some(p => p.gate.kind === 'mode3');
    html += `<div class="sec-title"><span>${esc(sec)} <span class="muted">${list.length}개</span></span>${sw.length ? `
      <span class="sec-btns">
        ${hasMode3 ? `<button class="btn mini-btn" onclick="sectionSet('${esc(sec)}', 'shadow')">그림자로</button>` : ''}
        <button class="btn mini-btn" onclick="sectionSet('${esc(sec)}', 'off')">이 묶음 끄기</button>
      </span>` : ''}</div>`;
    html += list.map(item).join('');
    if (shared) html += sharedRuleItem();
  });
  if (!onlyOn && !q) html += hiddenItem();
  if (!onlyOn && !q) html += detectorItem();
  if (!onlyOn) html += shelfItems(match);
  if (s.shelf_error) html = `<div class="ks">⚠ ${esc(s.shelf_error)} — 보관 전략도 목록에 보입니다. 생성 관문은 이 동안 자동 전략을 막습니다.</div>` + html;
  document.getElementById('list').innerHTML = html ||
    '<div class="muted" style="padding:12px">조건에 맞는 전략이 없습니다.</div>';
  syncSaveBar();
}

function stateBadge(p) {
  if (p.state === 'gate_only') return '<span class="badge b-off">게이트만</span>';
  if (p.state === 'on') {
    if (STATE.halted && p.halt_exempt) {
      return '<span class="badge b-on" title="전면 중단 중에도 이 가족만 실주문 (Fix 502 가족 단독 예외)">ON·중단 예외</span>';
    }
    return STATE.halted ? '<span class="badge b-wait" title="실주문 ON 이지만 전면 중단 중이라 대기">ON·중단 대기</span>'
                        : '<span class="badge b-on">실주문 ON</span>';
  }
  return p.state === 'shadow' ? '<span class="badge b-shadow">그림자</span>' : '<span class="badge b-off">끔</span>';
}

function counts(p) {
  const cnt = [];
  if (p.today != null) {
    const cap = p.daily_max ? valOf(p.daily_max) : null;
    cnt.push(`오늘 <b>${p.today}</b>${cap != null ? '/' + esc(cap) : ''}`);
  }
  if (p.live != null) cnt.push(`보유 <b>${p.live}</b>`);
  if (p.shadow != null) cnt.push(`그림자 <b>${p.shadow}</b>`);
  return cnt.join(' · ');
}

/** 전략 한 줄 + 펼침 칸. */
function item(p) {
  const id = 'L_' + p.id;
  const open = OPEN.has(id) ? ' open' : '';
  const gates = (p.ctls || []).filter(c => c.kind === 'gate3');
  const rest = (p.ctls || []).filter(c => c.kind !== 'gate3');
  const main = [p.gate ? ctlField(p.gate, true) : '', p.daily_max ? ctlField(p.daily_max) : ''].join('');
  const cnt = counts(p);
  return `<div class="item is-${esc(p.state)}${open}" id="${esc(id)}">
      <div class="line" onclick="toggleItem('${esc(id)}')" role="button" aria-expanded="${open ? 'true' : 'false'}">
        <span class="no">${p.order < 999 ? p.order : '·'}</span>
        <span class="badges">${stateBadge(p)}${p.legacy_hidden ? '<span class="badge b-off" title="기존 자동 로직 — 감춤 스위치(legacy_logic_visible=0)로 이 워커는 돌지 않는다. 켬으로 바꿔도 주문이 나가지 않는다.">기존 로직 · 실행 안 함</span>' : ''}${p.breaker && p.breaker.tripped ? '<span class="badge b-wait" title="최근 손실로 새 전략을 막는 중">⛔ 손실 차단</span>' : ''}</span>
        <span class="name" title="${esc(p.label)}">${esc(p.label)}</span>
        <span class="mini">${cnt}</span>
        <span class="quick" onclick="event.stopPropagation()">${isSwitchable(p) ? inputFor(p.gate, 'quick') : ''}</span>
        <span class="arrow">▼</span>
      </div>
      <div class="drop">
        ${cnt ? `<div class="mini-m">${cnt}</div>` : ''}
        <div class="desc">${[p.job ? '워커 ' + esc(p.job) : '', (p.every && p.every !== '—') ? esc(p.every) + '마다' : '',
          p.fam ? '<span class="keyref">' + esc(p.fam) + '</span>' : ''].filter(Boolean).join(' · ')}
          ${p.note ? '<br>' + esc(p.note) : ''}
          ${p.win_note ? '<br>승률 근거: ' + esc(p.win_note) : ''}
          ${p.watch_line ? '<br><span title="Fix 506 감시 후보 — 메인 🧪 카드에 종목별 표">' + esc(p.watch_line) + '</span>' : ''}
          ${p.breaker ? `<br>손실 차단기: 최근 ${p.breaker.days}일 실현 <b>${Number(p.breaker.pnl).toFixed(1)}</b> USDT (${p.breaker.n}건) · 기준 −${p.breaker.limit}${p.breaker.tripped ? ' · <b style="color:#fca5a5">막는 중</b>' : ''}` : ''}</div>
        ${main ? `<div class="fields">${main}</div>` : ''}
        ${gates.length ? `<div class="sub">진입 전 확인 (게이트)</div><div class="fields">${gates.map(x => ctlField(x)).join('')}</div>` : ''}
        ${rest.length ? `<div class="sub">세부 값</div><div class="fields">${rest.map(x => ctlField(x)).join('')}</div>` : ''}
        <div class="row" style="margin-top:8px"><button class="btn mini-btn" onclick="event.stopPropagation(); shelfAct('${esc(p.id)}', 'archive')"
          title="켜기 칸을 끔으로 바꾸고 맨 아래 「사용 안 함」 칸으로 옮깁니다. 열린 포지션은 그대로 관리됩니다.">🗄 사용 안 함으로 보관</button></div>
      </div>
    </div>`;
}

/** 🗄 Fix 528: 맨 아래 「사용 안 함(보관)」 칸 — 접힌 한 줄씩, 「다시 사용」만. */
function shelfItems(match) {
  const list = STATE.panels.filter(p => p.shelved).filter(match);
  const id = 'L__shelf';
  const open = OPEN.has(id) ? ' open' : '';
  return `<div class="sec-title"><span>🗄 사용 안 함 (보관) <span class="muted">${list.length}개 · 완전히 꺼짐 · 새 전략을 만들지 않음</span></span></div>
    <div class="item${open}" id="${id}">
      <div class="line" onclick="toggleItem('${id}')" role="button">
        <span class="no">·</span><span class="badge b-off">보관</span>
        <span class="name">보관된 전략 ${list.length}개</span><span class="mini">누르면 목록 · 「다시 사용」은 켜기 칸이 끔인 채로 돌아갑니다</span>
        <span class="quick"></span><span class="arrow">▼</span>
      </div>
      <div class="drop">${list.length ? `<table class="det">${list.map(p => `<tr>
          <td>${esc(p.label)}${p.live ? ` <span class="muted">· 보유 ${p.live}</span>` : ''}</td>
          <td class="keyref">${esc(p.id)}</td>
          <td><button class="btn mini-btn" onclick="shelfAct('${esc(p.id)}', 'restore')">↩ 다시 사용</button></td></tr>`).join('')}</table>`
        : '<div class="muted">보관된 전략이 없습니다. 쓰지 않는 전략은 줄을 펼쳐 「🗄 사용 안 함으로 보관」 또는 전체 설정의 「꺼진 전략 모두 보관」.</div>'}</div>
    </div>`;
}

async function shelfAct(id, action) {
  const p = STATE.panels.find(x => x.id === id);
  const name = p ? p.label : id;
  const text = action === 'archive'
    ? `「${name}」 을(를) 사용 안 함으로 보관합니다.\n\n켜기 칸을 끔으로 바꾸고(그림자 기록도 멈춤) 새 전략을 만들지 않습니다.\n열린 포지션은 그대로 관리됩니다.${p && p.live ? '\n지금 보유 ' + p.live + '건' : ''}\n\n계속할까요?`
    : `「${name}」 을(를) 사용 목록으로 되돌립니다.\n켜기 칸은 끔 그대로입니다 — 쓰려면 줄에서 따로 켜세요.`;
  if (!confirm(text)) return;
  try {
    await api('/auto-control/shelf', { method: 'POST', body: JSON.stringify({ id, action }) });
    msg(action === 'archive' ? `🗄 ${name} 보관했습니다` : `↩ ${name} — 사용 목록으로 (켜기 칸은 끔)`, 'ok');
    await load();
  } catch (e) {
    msg('❌ ' + e.message, 'err');
  }
}

async function shelfArchiveOff() {
  const offs = STATE.panels.filter(p => !p.shelved && p.state === 'off').map(p => p.order + '. ' + p.label);
  if (!offs.length) { msg('꺼진 전략이 없습니다', 'ok'); return; }
  if (!confirm(`지금 꺼진 전략 ${offs.length}개를 모두 「사용 안 함」으로 보관합니다 (켜진·그림자 전략은 그대로):\n\n${offs.join('\n')}\n\n계속할까요?`)) return;
  try {
    const out = await api('/auto-control/shelf/archive-off', { method: 'POST' });
    msg(`🗄 ${out.archived.length}개 보관했습니다`, 'ok');
    await load();
  } catch (e) {
    msg('❌ ' + e.message, 'err');
  }
}

/** 🙈 Fix 546 (사장님 「승율이 90%이하는 모두 자동매매에서 숨김으로」) — 화면에서만 숨긴다.
 *  지금 실제로 주문할 수 있는 줄·실주문 보유 중·저장 전 변경이 있는 줄은 숨기지 않는다(돈이 나가는 줄이 안 보이면 안 된다).
 *  ON 이어도 전면 중단에 막혀 있거나(예외 아님) 실행하지 않는 기존 로직이면 숨긴다 — 전체를 켜면 다시 보인다. 검색하면 숨긴 줄도 나온다. */
function canOrder(p) { return p.state === 'on' && !p.legacy_hidden && (!STATE.halted || !!p.halt_exempt); }
function lowWin(p) {
  return !p.shelved && !p.win_note && !canOrder(p) && !p.live && !edited(p);
}
function edited(p) { return [p.gate, p.daily_max, ...(p.ctls || [])].some(c => c && CHANGES[c.key] !== undefined); }
function isHidden(p, q) { return !SHOW_LOW && !q && lowWin(p); }
/** 목록과 묶음 단추가 같은 조건을 쓴다 (숨김 · 켜진 것만 · 검색). */
function isVisible(p, q, onlyOn) {
  return !isHidden(p, q) && (!onlyOn || p.state === 'on') &&
    (!q || [p.label, p.fam, p.id, p.gate && p.gate.key, ...(p.ctls || []).map(x => x.key + ' ' + x.label)]
      .join(' ').toLowerCase().includes(q));
}

function toggleLow() {
  SHOW_LOW = !SHOW_LOW;
  try { localStorage.setItem(HIDE_KEY, SHOW_LOW ? '1' : '0'); } catch (e) { /* 저장 못 해도 동작 */ }
  render();
}

function hiddenItem() {
  const low = STATE.panels.filter(lowWin), n = low.length, on = low.filter(p => p.state === 'on').length;
  if (!n) return '';
  return `<div class="sec-title"><span>🙈 승률 90% 이하·미확인 전략 <span class="muted">${n}개 ${SHOW_LOW ? '보이는 중' : '숨김'} · 화면에서만 숨깁니다 (설정·그림자 기록은 그대로)${on ? ` · 그중 ${on}개는 켜진 채 대기 — 전체 사용을 켜면 주문할 수 있습니다` : ''}</span></span>
      <span class="sec-btns"><button class="btn mini-btn" onclick="toggleLow()">${SHOW_LOW ? '다시 숨기기' : '숨긴 전략 보기'}</button></span></div>`;
}

function globalItem() {
  const id = 'L__globals';
  const open = OPEN.has(id) ? ' open' : '';
  const groups = (STATE.groups || []).filter(g => g !== '전체');
  return `<div class="item${open}" id="${id}" style="border-left:3px solid var(--accent)">
      <div class="line" onclick="toggleItem('${id}')" role="button">
        <span class="no">⚙</span><span class="badge b-off">전체</span>
        <span class="name">전체 설정 · 한꺼번에 끄기</span><span class="mini">모든 자동매매에 함께 걸리는 값</span>
        <span class="quick"></span><span class="arrow">▼</span>
      </div>
      <div class="drop">
        <div class="fields">${STATE.globals.map(x => ctlField(x)).join('')}</div>
        <div class="sub">🗄 사용 안 함 정리</div>
        <div class="row"><button class="btn" onclick="shelfArchiveOff()">꺼진 전략 모두 보관</button>
          <span class="muted">꺼진 전략만 맨 아래 「사용 안 함」 칸으로 옮깁니다 — 켜진·그림자 전략은 그대로</span></div>
        <div class="sub">한꺼번에 (켜기 일괄은 없습니다 · 보관 전략은 건너뜀)</div>
        <div class="row">${groups.map(g => `<span class="muted">${esc(g)}</span>
          <button class="btn" onclick="bulk('shadow', '${esc(g)}')">전부 그림자</button>
          <button class="btn" onclick="bulk('off', '${esc(g)}')">전부 끄기</button>`).join('<span style="width:10px"></span>')}</div>
      </div>
    </div>`;
}

function sharedRuleItem() {
  const id = 'L__shared_rule';
  const open = OPEN.has(id) ? ' open' : '';
  return `<div class="item${open}" id="${id}" style="border-left:3px solid var(--accent)">
      <div class="line" onclick="toggleItem('${id}')" role="button">
        <span class="no">⚙</span><span class="badge b-off">공용</span>
        <span class="name">규칙 가족 12종 공용 값</span><span class="mini">한 칸을 고치면 12종에 함께 적용</span>
        <span class="quick"></span><span class="arrow">▼</span>
      </div>
      <div class="drop"><div class="fields">${STATE.shared_rule.map(x => ctlField(x)).join('')}</div></div>
    </div>`;
}

function detectorItem() {
  const id = 'L__detectors';
  const open = OPEN.has(id) ? ' open' : '';
  const d = STATE.detectors || [];
  return `<div class="sec-title">🔎 감지 전용 <span class="muted">주문을 만들지 않아 켜기 칸이 없습니다</span></div>
    <div class="item${open}" id="${id}">
      <div class="line" onclick="toggleItem('${id}')" role="button">
        <span class="no">·</span><span class="badge b-off">감지</span>
        <span class="name">감지 전용 워커 ${d.length}개</span><span class="mini"></span><span class="quick"></span><span class="arrow">▼</span>
      </div>
      <div class="drop"><table class="det">${d.map(x =>
        `<tr><td class="keyref">${esc(x.job)}</td><td>${esc(x.note)}</td></tr>`).join('')}</table></div>
    </div>`;
}

function toggleItem(id) {
  const el = document.getElementById(id);
  if (!el) return;
  const open = !el.classList.contains('open');
  el.classList.toggle('open', open);
  const line = el.querySelector('.line');
  if (line) line.setAttribute('aria-expanded', open ? 'true' : 'false');
  if (open) OPEN.add(id); else OPEN.delete(id);
  saveOpen();
}

function openAll(open) {
  document.querySelectorAll('#list .item').forEach(el => {
    el.classList.toggle('open', open);
    if (open) OPEN.add(el.id); else OPEN.delete(el.id);
  });
  saveOpen();
}

function valOf(c) { return CHANGES[c.key] !== undefined ? CHANGES[c.key] : c.value; }

/** 켜기/끄기 칸이 있는 줄인가 (게이트만 있는 줄 = 아니다 — 게이트를 끄면 막아 주던 것이 풀린다). */
function isSwitchable(p) {
  return !!(p && p.gate && (p.gate.kind === 'switch' || p.gate.kind === 'mode3'));
}

/** 묶음 한꺼번에 — 끄기(off) 또는 그림자(shadow)만. 저장은 아래 「💾 저장」으로 (켜기 일괄 없음). */
function sectionSet(sec, target) {
  const q = (document.getElementById('q').value || '').trim().toLowerCase(), onlyOn = document.getElementById('only-on').checked;
  const list = STATE.panels.filter(p => p.section === sec && !p.shelved && isSwitchable(p) && isVisible(p, q, onlyOn));   // 화면에 보이는 줄만
  let n = 0;
  list.forEach(p => {
    const c = p.gate;
    let v = null;
    if (target === 'off') v = c.kind === 'switch' ? '0' : 'off';
    else if (target === 'shadow' && c.kind === 'mode3') v = 'shadow';
    if (v !== null && String(valOf(c)) !== v) { onEdit(c.key, v, null); n += 1; }
  });
  render();
  msg(n ? `${sec}: ${n}칸을 ${target === 'off' ? '끄기' : '그림자'}로 바꿨습니다 — 아래 「💾 저장」을 눌러야 적용됩니다`
        : `${sec}: 바꿀 칸이 없습니다 (이미 그 상태)`, n ? '' : 'ok');
}

/** 입력 칸만. cls = 'quick' 이면 줄 위 작은 칸. */
function inputFor(c, cls) {
  const v = valOf(c);
  const dirty = CHANGES[c.key] !== undefined ? ' dirty' : '';
  const k = `data-key="${esc(c.key)}"`;
  const klass = `class="${[cls || '', dirty.trim()].filter(Boolean).join(' ')}"`;
  const stop = 'onclick="event.stopPropagation()"';
  if (c.kind === 'gate3') {
    return `<select ${k} ${klass} ${stop} onchange="onEdit('${c.key}', this.value, this)">
        ${[['off', '끔'], ['shadow', '기록만'], ['on', '적용']].map(([m, t]) =>
          `<option value="${m}"${m === v ? ' selected' : ''}>${t}</option>`).join('')}</select>`;
  }
  if (c.kind === 'mode3') {
    return `<select ${k} ${klass} ${stop} onchange="onEdit('${c.key}', this.value, this)">
        ${['off', 'shadow', 'on'].map(m => `<option value="${m}"${m === v ? ' selected' : ''}>${
          m === 'off' ? '끔' : (m === 'shadow' ? '그림자' : '실주문 ON')}</option>`).join('')}</select>`;
  }
  if (c.kind === 'switch') {
    const on = !['0', 'off', 'false', 'no'].includes(String(v).toLowerCase());
    // 🚨 뜻이 거꾸로인 키 — 전면 중단(1 = 중단) · ⛔ Fix 384 손실 차단(1 = 막는 중)
    const [yes, no] = c.key === 'auto_trading_halt' ? ['중단', '허용']
      : (c.key.endsWith('_loss_breaker') ? ['막는 중', '허용'] : ['켬', '끔']);
    return `<select ${k} ${klass} ${stop} onchange="onEdit('${c.key}', this.value, this)">
        <option value="1"${on ? ' selected' : ''}>${yes}</option>
        <option value="0"${on ? '' : ' selected'}>${no}</option></select>`;
  }
  return null;
}

/** 설정 한 칸. main = 그 전략의 켜기 스위치(굵게). */
function ctlField(c, main) {
  const v = valOf(c);
  const dirty = CHANGES[c.key] !== undefined ? ' dirty' : '';
  const title = [c.help, c.source ? '출처: ' + c.source : '', c.ref ? '코드: ' + c.ref : '',
                 '설정 키: ' + c.key + (c.is_default ? ' (행 없음 = 기본 ' + c.default + ')' : '')]
                .filter(Boolean).join('\n');
  const stop = 'onclick="event.stopPropagation()"';
  // 선택형(끔·기록만·적용 / 끔·그림자·실주문 ON / 켬·끔 — 🚨 전면 중단 키는 중단·허용)은 inputFor 가 만든다
  let input = inputFor(c, '');
  if (input !== null) {
    /* 위에서 끝 */
  } else if (c.kind === 'int' || c.kind === 'num') {
    input = `<input type="number" data-key="${esc(c.key)}" class="${dirty.trim()}" value="${esc(v)}" ${stop}
        ${c.lo != null ? 'min="' + c.lo + '"' : ''} ${c.hi != null ? 'max="' + c.hi + '"' : ''}
        step="${c.kind === 'int' ? 1 : 'any'}" onchange="onEdit('${c.key}', this.value, this)">`;
  } else {
    input = `<input type="text" data-key="${esc(c.key)}" class="txt ${dirty.trim()}" value="${esc(v)}" ${stop}
        onchange="onEdit('${c.key}', this.value, this)">`;
  }
  return `<label class="f${main ? ' main' : ''}" title="${esc(title)}">
      <span>${esc(c.label)}${c.is_default ? ' <span class="keyref">기본</span>' : ''}</span>${input}</label>`;
}

// ──────────────────────── 편집 ────────────────────────
function onEdit(key, value, el) {
  const orig = findCtl(key);
  if (orig && String(orig.value) === String(value)) delete CHANGES[key];
  else CHANGES[key] = String(value);
  document.querySelectorAll(`[data-key="${key}"]`).forEach(x => {
    if (x !== el && x.value !== String(value)) x.value = String(value);
    x.classList.toggle('dirty', CHANGES[key] !== undefined);
  });
  syncSaveBar();
}

function findCtl(key) {
  const all = [].concat(STATE.globals, STATE.shared_rule);
  STATE.panels.forEach(p => {
    if (p.gate) all.push(p.gate);
    if (p.daily_max) all.push(p.daily_max);
    (p.ctls || []).forEach(c => all.push(c));
  });
  return all.find(c => c.key === key);
}

function syncSaveBar() {
  const n = Object.keys(CHANGES).length;
  document.getElementById('savebar').classList.toggle('hidden', n === 0);
  document.getElementById('save-btn').textContent = `💾 ${n}칸 저장`;
  if (n) {
    const turningOn = Object.entries(CHANGES).filter(([k, v]) => isTurnOn(k, v)).map(([k]) => k);
    msg(turningOn.length ? `⚠ 실주문을 켜거나 차트 게이트를 푸는(세력 CCI 포함) 칸이 있습니다: ${turningOn.join(', ')}` : `${n}칸 변경됨`,
        turningOn.length ? 'err' : '');
  }
}

/** 이 변경이 「실주문을 켜는」 방향인가 (확인창 대상). */
function isTurnOn(key, value) {
  const c = findCtl(key);
  if (!c) return false;
  const v = String(value).toLowerCase();
  if (key === 'auto_trading_halt') return ['0', 'off', 'false', 'no'].includes(v);
  // ⛔ Fix 384: 손실 차단을 푸는 쪽(막는 중 → 허용)이 위험한 방향이다
  if (key.endsWith('_loss_breaker')) return v === '0' && String(c.value) === '1';
  if (key === 'family_loss_breaker_enabled') return v === '0' && String(c.value) !== '0';
  if (c.kind === 'mode3') return v === 'on' && String(c.value).toLowerCase() !== 'on';
  // 게이트를 끄거나 기록만으로 바꾸면 조건이 아닌 곳에서도 진입한다 → 확인창 대상
  if (c.kind === 'gate3') return v !== 'on' && String(c.value).toLowerCase() === 'on';
  if (c.kind === 'switch') return v === '1' && ['0', 'off', 'false', 'no'].includes(String(c.value).toLowerCase());
  return false;
}

function resetChanges() {
  Object.keys(CHANGES).forEach(k => delete CHANGES[k]);
  render();
  msg('');
}

async function save() {
  const keys = Object.keys(CHANGES);
  if (!keys.length) return;
  const on = keys.filter(k => isTurnOn(k, CHANGES[k]));
  if (on.length && !confirm(
      `실주문을 켜거나 차트 게이트를 푸는(세력 CCI 포함) 설정이 ${on.length}개 있습니다:\n\n${on.join('\n')}\n\n` +
      `이 값을 저장하면 조건이 맞는 순간 실자금 주문이 나갑니다. 저장할까요?`)) return;
  const btn = document.getElementById('save-btn');
  btn.disabled = true;
  try {
    const out = await api('/auto-control/settings', { method: 'PATCH', body: JSON.stringify({ changes: CHANGES }) });
    msg(`✅ ${out.changed}칸 저장 (재시작 없이 적용)`, 'ok');
    await load();
  } catch (e) {
    msg('❌ ' + e.message + ' — 아무 칸도 저장되지 않았습니다', 'err');
  } finally {
    btn.disabled = false;
  }
}

async function setHalt(halt) {
  if (!halt) {
    const on = STATE.panels.filter(p => p.state === 'on' && !p.shelved).map(p => p.order + '. ' + p.label);
    if (!confirm(`자동매매 전체 사용을 켭니다 (개별로 끈 전략·보관 전략은 그대로 꺼져 있습니다).\n\n지금 실주문 ON 인 전략 ${on.length}개:\n${on.join('\n') || '(없음 — 재개해도 주문은 없습니다)'}\n\n계속할까요?`)) return;
  }
  try {
    await api('/auto-control/halt', { method: 'POST', body: JSON.stringify({ halt: !!halt }) });
    msg(halt ? '⛔ 전체 사용을 껐습니다 (전면 중단)' : '▶ 전체 사용을 켰습니다', 'ok');
    await load();
  } catch (e) {
    msg('❌ ' + e.message, 'err');
  }
}

async function bulk(target, group) {
  if (!group || !(STATE.groups || []).includes(group)) return;
  if (!confirm(`${group} 의 모든 전략을 ${target === 'off' ? '끄기' : '그림자'} 로 맞춥니다. 계속할까요?`)) return;
  try {
    const out = await api('/auto-control/bulk', { method: 'POST', body: JSON.stringify({ target, group }) });
    msg(`✅ ${out.changed}칸 적용${(out.skipped || []).length ? ' · 건너뜀: ' + out.skipped.join(', ') : ''}`, 'ok');
    await load();
  } catch (e) {
    msg('❌ ' + e.message, 'err');
  }
}

document.getElementById('q').addEventListener('input', () => STATE && render());
document.getElementById('only-on').addEventListener('change', () => STATE && render());
