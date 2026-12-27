/** 🪜 Fix 599 새 최고점 사다리 실주문 — 기다리는 진입가 고치기 · 순환 끝내기 · 단계별 성적. 주문은 내지 않는다(1분마다 도는 워커가 낸다). */
(function () {
  const esc = s => String(s == null ? '' : s).replace(/[&<>"']/g, ch => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[ch]));
  const num = x => x == null ? '—' : Number(Number(x).toPrecision(6)).toString();
  const usd = x => (x > 0 ? '+' : '') + Number(x || 0).toLocaleString('ko-KR', { maximumFractionDigits: 2 });
  const left = ms => { const h = (ms - Date.now()) / 3.6e6; return h <= 0 ? '시한 지남' : h < 48 ? `${h.toFixed(0)}시간 남음` : `${(h / 24).toFixed(0)}일 남음`; };
  const NAME = { WAIT: '진입 대기', SENT: '주문 확인 중', OPEN: '보유', CLOSED: '청산', EXPIRED: '버림', UNKNOWN: '결과 확인 필요' };
  const cell = 'padding:4px 8px;border-bottom:1px solid var(--line2);text-align:left';

  function cycle(c) {
    const key = `data-s="${esc(c.symbol)}" data-t="${c.signal_ts}"`;
    const w = c.rows.find(r => r.status === 'WAIT');
    const used = Math.max(0, ...c.rows.filter(r => !['WAIT', 'EXPIRED'].includes(r.status)).map(r => r.stage));
    const next = w ? w.stage : used + 1;
    const rows = c.rows.filter(r => !(r.status === 'EXPIRED' && !r.usdt)).map(r => `<tr>
      <td style="${cell}">${r.stage}단계 · ${Number(r.usdt).toLocaleString('ko-KR')}</td>
      <td style="${cell}">${esc(NAME[r.status] || r.status)}${r.edited && r.status === 'WAIT' ? ' (직접 정함)' : ''}</td>
      <td style="${cell}">${r.entry_price != null ? num(r.entry_price) : num(r.trigger_price) + ' 이상'}${r.status === 'WAIT' ? ` · ${left(r.expires_at)}` : ''}</td>
      <td style="${cell}">${r.pnl != null ? `${esc(r.exit_reason)} ${usd(r.pnl)}` : esc(r.note || r.exit_reason || '')}</td></tr>`).join('');
    const edit = next <= 4 ? `<div class="row" style="margin-top:6px"><label for="npl-${esc(c.symbol)}">${next}단계 진입가</label>
      <input type="text" inputmode="decimal" id="npl-${esc(c.symbol)}" value="${w ? num(w.trigger_price) : ''}" placeholder="${w ? '' : '신호를 기다리는 중 — 직접 정할 수도 있음'}" style="width:170px">
      <button class="btn" ${key} data-npl="price">진입가 저장</button> <button class="btn" ${key} data-npl="end">다음 단계 멈추기</button></div>` : '';
    return `<div style="margin-top:10px"><b>${esc(c.symbol)}</b> <span class="muted">지금까지 ${usd(c.pnl)} USDT</span>
      <div style="overflow-x:auto"><table style="border-collapse:collapse;font-size:12px">${rows}</table></div>${edit}</div>`;
  }

  async function draw() {
    const el = document.getElementById('npl');
    if (!el || el.contains(document.activeElement) && document.activeElement.tagName === 'INPUT') return;
    let d;
    try { d = await api('/newpeak-live'); } catch (e) { el.innerHTML = `<p class="muted">사다리 실주문 칸을 불러오지 못했습니다: ${esc(e.message || e)}</p>`; return; }
    const s = d.summary;
    const stat = s.cycles ? `<p>끝난 순환 ${s.cycles}번 · 이익 ${s.wins}번 · 합계 <b>${usd(s.pnl)} USDT</b> · 최대 낙폭 ${Number(s.max_dd).toLocaleString('ko-KR')} · 가장 큰 손실 ${usd(s.worst)}${s.few ? ' <span class="muted">(30번 전이라 판단하기 이름)</span>' : ''}</p>
      <div style="overflow-x:auto"><table style="border-collapse:collapse;font-size:12px"><tr><th style="${cell}">끝난 단계</th><th style="${cell}">횟수</th><th style="${cell}">이익</th><th style="${cell}">합계 USDT</th><th style="${cell}">과거 시험 비율</th></tr>
      ${s.stages.map(x => `<tr><td style="${cell}">${x.stage}단계</td><td style="${cell}">${x.ended}</td><td style="${cell}">${x.wins}</td><td style="${cell}">${usd(x.pnl)}</td><td style="${cell}">${x.study_pct}%</td></tr>`).join('')}</table></div>
      ${s.tips.map(t => `<p>${esc(t)}</p>`).join('')}` : '<p class="muted">아직 끝난 실주문 순환이 없습니다.</p>';
    const done = d.done.length ? `<details><summary>최근에 끝난 순환 ${d.done.length}개</summary><ul>${d.done.map(c => `<li>${esc(c.symbol)} · ${c.stage}단계까지 · ${esc(c.end)} · ${usd(c.pnl)} USDT</li>`).join('')}</ul></details>` : '';
    el.innerHTML = `<div style="border:1px solid var(--line2);border-radius:8px;padding:12px;margin:10px 0"><h2 style="font-size:15px;margin:0 0 4px">사다리 실주문 — 새 최고점 SHORT</h2>
      <div class="muted">${d.ok ? `실주문 켜짐 · 진행 ${d.active.length}/${d.cap}종목` : `실주문 꺼짐 (${esc(d.why)})`}</div>${d.active.map(cycle).join('')}${stat}${done}<div id="npl-msg" role="status"></div></div>`;
  }

  document.addEventListener('click', async ev => {
    const b = ev.target.closest && ev.target.closest('[data-npl]');
    if (!b) return;
    const body = { symbol: b.dataset.s, signal_ts: Number(b.dataset.t) };
    const price = b.dataset.npl === 'price';
    if (price) {
      const raw = document.getElementById('npl-' + body.symbol).value.trim();
      body.trigger_price = Number(raw);
      if (!raw || !(body.trigger_price > 0)) { document.getElementById('npl-msg').textContent = '진입가를 숫자로 넣어 주세요.'; return; }
      if (!confirm(`${body.symbol} 다음 단계 진입가를 ${raw} 로 정합니다.\n현재가가 이미 이 값 이상이면(10% 이내) 1분 안에 실제 주문이 나갑니다.`)) return;
    } else if (!confirm(`${body.symbol} 의 다음 단계를 멈춥니다. 들고 있는 포지션은 그대로 두고 손절·익절만 계속합니다.`)) return;
    b.disabled = true;
    let msg;
    try { await api('/newpeak-live/' + (price ? 'price' : 'end'), { method: 'POST', body: JSON.stringify(body) }); msg = price ? '진입가를 저장했습니다.' : '다음 단계를 멈췄습니다.'; }
    catch (e) { msg = '저장하지 못했습니다: ' + (e.message || e); }
    b.disabled = false; b.blur();
    await draw();
    const m = document.getElementById('npl-msg'); if (m) m.textContent = msg;
  });
  draw();
  setInterval(() => { if (!document.hidden) draw(); }, 30000);
})();
