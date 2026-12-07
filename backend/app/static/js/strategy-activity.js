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

  // 📊 Fix 518 위험 막대: 유리 목표 vs 불리 한계 먼저 닿을 확률 + 추가·청산 가격 칸 + 차트 표시(참고)
  const pct = x => (x >= 0 ? '+' : '') + Number(x).toFixed(1) + '%';
  function riskHtml(k) {
    if (!k) return '';
    const R = k.risk, out = [];
    if (R) {
      const dc = R.danger === '위험' ? '#ef4444' : (R.danger === '주의' ? '#f59e0b' : '#94a3b8');
      const pf = Math.max(0, Math.min(100, Number(R.p_fav)));
      const bar = `<span style="display:inline-flex;width:220px;height:12px;border-radius:3px;overflow:hidden;vertical-align:middle;background:#334155">` +
        `<span style="width:${pf}%;background:#16a34a"></span><span style="width:${100 - pf}%;background:#dc2626"></span></span>`;
      out.push(`📊 ${bar} <b style="color:#4ade80">${esc(R.fav.name)} 먼저 ${R.p_fav}%</b> · <b style="color:#f87171">${esc(R.adv.name)} 먼저 ${R.p_adv}%</b>` +
        ` <span style="color:#64748b" title="거리 공식(과거 522종목 검증) · 오르는 장/내리는 장에 따라 이 범위">(장세 따라 ${R.lo}~${R.hi}%)</span>` +
        ` <b style="color:${dc}">${esc(R.danger)}</b>`);
    }
    const lv = (k.levels || []).map(x => {
      const c = x.kind === 'fav' ? '#4ade80' : (x.kind === 'adv' ? '#f87171' : '#fbbf24');
      const ic = x.kind === 'add' ? '➕' : (x.kind === 'fav' ? '🎯' : '🛑');
      return `<span style="color:${c}">${ic} ${esc(x.name)} ${num(x.price)} (${pct(x.dist)})</span>`;
    });
    if (lv.length) out.push(`<span style="color:#64748b">현재 ${num(k.px)}${k.px_src === '1h' ? '(1H 종가)' : ''} · ROI ${pct(k.roi)}</span> · ` + lv.join(' · ') +
      (k.force_sl_off && !(k.levels || []).some(x => x.kind === 'add') ? ' <span style="color:#f59e0b">· 강제손절 꺼짐·남은 추가 단계 없음</span>' : ''));
    const C = k.chart;
    if (C) {
      const up = (C.bull || []).map(esc).join('·'), dn = (C.bear || []).map(esc).join('·');
      out.push(`<span style="color:#64748b" title="차트 근거는 방향 확률을 못 맞춘다(과거 검증 47~51%) — 확률에 섞지 않고 참고로만">차트(참고):</span> ` +
        (up ? `<span style="color:#4ade80">▲ ${up}</span> ` : '') + (dn ? `<span style="color:#f87171">▼ ${dn}</span> ` : '') +
        `<span style="color:#94a3b8">24h ${C.chg24 == null ? '—' : pct(C.chg24)} · 7일 ${C.chg7d == null ? '—' : pct(C.chg7d)}</span>`);
    }
    const sh = scenHtml(k._sid, k);
    if (sh) out.push(sh);
    return out.join('<br>');
  }

  // ➕ Fix 519 추가 계산기: 지금 가격으로 더 넣으면 새 평단·본전·TP1·청산(근사)·먼저 닿을 확률·청산 때 잃는 증거금
  const custom = {};                                         // 인스턴스 id → 직접 입력 결과 (목록이 다시 그려져도 유지)
  const usd = x => Number(x).toLocaleString('ko-KR', { maximumFractionDigits: 0 });
  function scenLine(x) {
    const p = x.p_be ? `<b style="color:#4ade80">${x.p_be[0]}%</b><span style="color:#64748b">(${x.p_be[1]}~${x.p_be[2]})</span>` : '—';
    const head = x.add > 0 ? `<b>+${usd(x.add)}</b> → 평단 ${num(x.avg)}` : '<b>추가 없음</b>';
    return `${head} · 본전 ${pct(x.be_pct)} 먼저 ${p} · TP1 ${pct(x.tp1_pct)} · 청산 ${x.liq_pct == null ? '—' : pct(x.liq_pct)}` +
      ` · <span style="color:#f87171">청산되면 ${usd(x.risk_margin)}</span>`;
  }
  function scenHtml(sid, k) {
    const sc = (k.scen || []).slice();
    if (custom[sid]) sc.push(custom[sid]);
    if (!sc.length) return '';
    const rows = sc.map(x => `<div style="padding-left:14px">${scenLine(x)}</div>`).join('');
    return `<span style="color:#fbbf24">➕ 추가 계산</span> <span style="color:#64748b">(지금 가격·레버리지 그대로 · 청산가는 근사 · 주문 없음)</span> ` +
      `<button onclick="event.stopPropagation(); posriskCustom(${Math.max(0, parseInt(sid, 10) || 0)})" style="background:#1e293b;color:#fbbf24;border:1px solid #475569;border-radius:3px;padding:0 6px;cursor:pointer">직접 입력</button>${rows}`;
  }
  async function posriskCustom(sid) {
    const v = window.prompt('추가할 증거금(USDT)을 넣으세요 — 계산만 하고 주문은 나가지 않습니다', '3000');
    if (v == null) return;
    const add = Number(String(v).replace(/,/g, ''));
    if (!isFinite(add) || add < 0 || add > 1000000) { alert('0 ~ 1,000,000 사이 숫자'); return; }
    try {
      const r = await api(`/strategy-activity/scenario?id=${sid}&add=${add}`);
      if (!r.ok) { alert(r.why || '계산 불가'); return; }
      custom[sid] = Object.assign({}, r.scen, { custom: true });
      if (last) fill(last);
    } catch (e) { alert('계산 실패'); }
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
      const rk = riskHtml((d.risk || {})[sid] ? Object.assign({ _sid: sid }, d.risk[sid]) : null);
      if (rk) lines.push(rk);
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
    window.posriskCustom = posriskCustom;
    document.addEventListener('visibilitychange', () => { if (!document.hidden) loadStrategyActivity(); });
  }
  if (typeof module !== 'undefined') module.exports = { mgrText, activityRowHtml, riskHtml };
})();
