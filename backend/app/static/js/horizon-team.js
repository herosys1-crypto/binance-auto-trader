/** 🧭 Fix 608 기간별 팀 가상 계좌 — 단기·중기·장기를 계좌 하나로. 읽기만 한다(주문 없음). */
(function () {
  const esc = s => String(s == null ? '' : s).replace(/[&<>"']/g, ch => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[ch]));
  const n = (x, d = 0) => Number(x || 0).toLocaleString('ko-KR', { maximumFractionDigits: d });
  const sg = (x, d = 2) => (x > 0 ? '+' : '') + n(x, d);

  async function draw() {
    const el = document.getElementById('team');
    if (!el) return;
    let d;
    try { d = await api('/horizon-team'); } catch (e) { el.innerHTML = `<p class="muted">기간별 팀 칸을 불러오지 못했습니다: ${esc(e.message || e)}</p>`; return; }
    const row = p => `<tr><td>${esc(p.name)}</td><td>${sg(p.pnl)}</td><td>${p.closed == null ? '하루 한 번' : `${n(p.open)}개 · 끝남 ${n(p.closed)}(이김 ${n(p.win)})${p.full ? ` · 자리 없어 못 탐 ${n(p.full)}` : ''}${p.unknown ? ` · 확인 불가 ${n(p.unknown)}` : ''}${p.bad ? ` · 깨진 기록 ${n(p.bad)}` : ''}`}</td></tr>`;
    const open = d.open.length ? `<details><summary>지금 든 가상 거래 ${n(d.open.length)}개</summary><p>${d.open.map(x => `${esc(x.part)} ${esc(x.symbol)} ${esc(x.side)} ${n(x.usdt)} USDT ${x.pnl == null ? '시세 없음' : sg(x.pnl)}`).join('<br>')}</p></details>` : '';
    const notes = [d.why, d.halted_at ? `총 손실 한도에 닿아 ${new Date(d.halted_at).toLocaleString('ko-KR')}부터 새 진입을 멈춤` : '', d.missing_days.length ? `묶음 기록이 아직 없는 날: ${d.missing_days.slice(-5).join(', ')}` : '',
      d.no_price.length ? `시세를 모르는 종목: ${d.no_price.join(', ')}` : '', d.on ? '' : '시간별 기록 꺼짐'].filter(Boolean);
    const body = d.started ? `<p><b>${n(d.equity, 2)} USDT</b> (${sg(d.ret_pct)}%) · 최대 낙폭 ${n(d.drawdown_pct, 2)}% <span class="muted">확정 ${n(d.cash, 2)} · 평가 ${sg(d.unrealized)}</span></p>
      <table><thead><tr><th>기간</th><th>확정 손익 USDT</th><th>거래</th></tr></thead><tbody>${d.parts.map(row).join('')}</tbody></table>${open}`
      : `<p>${new Date(d.start).toLocaleString('ko-KR')}부터 기록을 시작합니다.</p>`;
    el.innerHTML = `<div style="border:1px solid var(--line2);border-radius:8px;padding:12px;margin:10px 0"><h2 style="font-size:15px;margin:0 0 4px">기간별 팀 가상 계좌 — 단기·중기·장기·초장기</h2>
      <div class="muted">실주문 없음 · 시작 ${n(d.capital)} USDT · 단기·중기 거래마다 ${n(d.pct, 1)}%, 각각 최대 ${n(d.slots)}개 · 총 손실 한도 ${n(d.loss_pct)}% · 묶음 손익은 하루 한 번 반영</div>${body}${notes.length ? `<div class="muted">${esc(notes.join(' · '))}</div>` : ''}</div>`;
  }
  draw();
  setInterval(() => { if (!document.hidden) draw(); }, 60000);
})();
