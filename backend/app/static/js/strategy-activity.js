/**
 * 📨 Fix 517 (2026-12-07 사장님 「모든 전략이 진행되면 전략 인스턴스에 텔레그램에 전달할 내용과 진행되는 내용을 표시해줘
 *    개별 인스턴스의 줄간을 늘려서라도 … 간략하게」) — 읽기 전용 · 주문 없음.
 *
 *  · 전략 인스턴스 줄마다 아래 한 줄: 최근 텔레그램(제목 + 첫 줄, 시각) · 급등 정점 실주문이면 관리 점수·구간
 *  · 인스턴스 없는 그림자 가족(급등 초입 LONG · 급등 정점 4H/완화/1H/일봉): 표 위 칸에 가상 포지션 한 줄씩
 *  API: GET /api/v1/strategy-activity?ids=…  · 목록이 다시 그려져도 마지막 값으로 바로 채우고, 새 조회는 60초에 한 번.
 */
(function () {
  const esc = s => String(s == null ? '' : s).replace(/[&<>"']/g, ch => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[ch]));
  const num = x => (x == null || isNaN(Number(x))) ? '—' : Number(Number(x).toPrecision(5)).toString();
  const ago = iso => {
    if (!iso) return '';
    const m = Math.max(0, Math.round((Date.now() - new Date(iso).getTime()) / 60000));
    return m < 60 ? `${m}분 전` : (m < 1440 ? `${Math.floor(m / 60)}시간 전` : `${Math.floor(m / 1440)}일 전`);
  };
  const PARTS = ['정점/돌파선', '거래대금 반대봉', '1H MACD', '4H OBV', '일봉', '1H 볼밴'];
  let last = null, lastAt = 0, busy = false, lastShadowHtml = '';

  // 급등 정점 관리 현황판 한 줄 → 간략 문장
  function mgrText(m) {
    if (!m) return '';
    const sc = Number(m.score || 0);
    const c = sc >= 3 ? '#ef4444' : (sc >= 2 ? '#f59e0b' : '#22c55e');
    const lvl = sc >= 3 ? '청산 경고' : (sc >= 2 ? '주의' : '정상');
    const on = (m.parts || []).map((p, i) => p ? PARTS[i] : null).filter(Boolean).join('·');
    const z = m.zones || {};
    const adv = Number(m.adv || 0);
    const advTxt = `<span style="color:${adv > 0 ? '#ef4444' : '#22c55e'}">${adv > 0 ? '불리' : '유리'} ${Math.abs(adv).toFixed(1)}%</span>`;
    const zone = [
      z.adverse_add ? `불리 추가 ${num(z.adverse_add[0])}~${num(z.adverse_add[1])}${m.added ? ' ✅' : ''}` : null,
      z.fav_add != null ? `유리 추가 ${num(z.fav_add)}${m.pyr ? ' ✅' : ''}` : null,
      z.line != null ? `${esc(z.line_name || '선')} ${num(z.line)}` : null,
      `손절 ${num(z.sl)} · 익절 ${num(z.tp)}`,
    ].filter(Boolean).join(' · ');
    return `🧭 관리 <b style="color:${c}">${lvl} ${sc}/6</b>${on ? ' (' + esc(on) + ')' : ''} · ${advTxt} · ${zone}`;
  }

  function noteHtml(n) {
    if (!n) return '';
    return `<span style="color:#94a3b8">${ago(n.at)}</span> <span style="color:#c4b5fd">${esc(n.title)}</span>` +
      (n.line ? ` — <span style="color:#cbd5e1">${esc(n.line)}</span>` : '') + (n.ok === false ? ' <span style="color:#ef4444">(발송 실패)</span>' : '');
  }

  // 인스턴스 아래 줄 채우기 (데이터 없으면 줄을 숨김)
  function fill(d) {
    if (!d) return;
    const mgr = {};
    (d.mgr || []).forEach(m => { mgr[`${m.sym}:${m.side}`] = m; });
    document.querySelectorAll('#strategies-tbody tr.act-row').forEach(tr => {
      const sid = tr.dataset.sid, cell = tr.querySelector('.act-cell');
      if (!cell) return;
      const notes = (d.notes || {})[sid] || [];
      const m = tr.dataset.fam === 'pumpflip' ? mgr[`${tr.dataset.sym}:${tr.dataset.side}`] : null;
      const lines = [];
      if (m) lines.push(mgrText(m));
      // 목록이 5초마다 다시 그려지므로 접는 칸 대신 최근 2건을 바로 보여준다
      notes.slice(0, 2).forEach((n, i) => lines.push((i ? '<span style="color:#475569">↳</span> ' : '📨 ') + noteHtml(n)));
      cell.innerHTML = lines.map(x => `<div>${x}</div>`).join('');
      tr.style.display = lines.length ? '' : 'none';
    });
    renderShadow(d.shadow || []);
  }

  function renderShadow(rows) {
    const box = document.getElementById('shadow-activity');
    if (!box) return;
    if (!rows.length) { if (box.innerHTML) box.innerHTML = ''; lastShadowHtml = ''; return; }
    const open = localStorage.getItem('shadowActivityOpen') !== '0';
    const items = rows.map(r => {
      const side = r.side === 'SHORT' ? '<b style="color:#ef4444">SHORT</b>' : '<b style="color:#22c55e">LONG</b>';
      const kids = (r.kids || []).length ? ` · <span style="color:#f59e0b">${esc(r.kids.join(' · '))}</span>` : '';
      const head = `<b>${esc(r.symbol)}</b> ${side} <span style="color:#64748b">${esc(r.fam)}</span> · 진입 ${num(r.entry)} · 손절 ${num(r.sl)} · 익절 ${num(r.tp)} <span style="color:#64748b">${ago(r.opened_at)}</span>${kids}`;
      const sub = [r.mgr ? mgrText(r.mgr) : '', r.note ? '📨 ' + noteHtml(r.note) : ''].filter(Boolean).map(x => `<div style="padding-left:12px">${x}</div>`).join('');
      return `<div style="padding:3px 0;border-bottom:1px solid #1e293b">${head}${sub}</div>`;
    }).join('');
    const html = `<details ${open ? 'open' : ''} ontoggle="localStorage.setItem('shadowActivityOpen', this.open ? '1' : '0')" style="padding:4px 12px;font-size:var(--font-sm)">` +
      `<summary style="cursor:pointer;color:#c4b5fd">🧪 그림자 가족 진행 ${rows.length}건 <span style="color:#64748b">(가상 기록 · 주문 없음)</span></summary>${items}</details>`;
    if (html !== lastShadowHtml) { box.innerHTML = html; lastShadowHtml = html; }      // 같으면 다시 그리지 않음(펼침·스크롤 유지)
  }

  async function loadStrategyActivity(force) {
    if (last) fill(last);                                   // 목록이 다시 그려지면 마지막 값으로 바로
    if (busy || (!force && Date.now() - lastAt < 60000)) return;
    const ids = [...document.querySelectorAll('#strategies-tbody tr.act-row')].map(tr => tr.dataset.sid).slice(0, 300);
    busy = true;
    lastAt = Date.now();                                    // 실패해도 60초 뒤에 다시 (장애 중 5초마다 두드리지 않게)
    try {
      last = await api('/strategy-activity?ids=' + ids.join(','));
      fill(last);
    } catch (e) { /* 화면만 — 다음 회차에 다시 */ } finally { busy = false; }
  }

  // 인스턴스 줄 아래 자리(처음엔 숨김) — strategies-list.js 가 줄마다 붙인다
  function activityRowHtml(s) {
    const sid = Math.max(0, parseInt(s.id, 10) || 0);
    return `<tr class="act-row" data-sid="${sid}" data-sym="${esc(s.symbol)}" data-side="${esc(s.side)}" data-fam="${esc(s.auto_family || '')}" style="display:none">` +
      `<td></td><td colspan="8" class="act-cell" style="font-size:var(--font-sm);line-height:1.45;padding:2px 6px 5px;white-space:normal;color:#cbd5e1"></td></tr>`;
  }

  if (typeof window !== 'undefined') {
    window.loadStrategyActivity = loadStrategyActivity;
    window.activityRowHtml = activityRowHtml;
    document.addEventListener('visibilitychange', () => { if (!document.hidden) loadStrategyActivity(); });
  }
  if (typeof module !== 'undefined') module.exports = { mgrText, activityRowHtml };
})();
