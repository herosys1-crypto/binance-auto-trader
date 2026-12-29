/** 🧺 Fix 603 분산 묶음 — 지금 상태 · 실주문 손익 · 가상 성적. 읽기만 한다(켜고 끄기는 아래 목록의 「분산 묶음」 줄). */
(function () {
  const esc = s => String(s == null ? '' : s).replace(/[&<>"']/g, ch => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[ch]));
  const n = (x, d = 0) => Number(x || 0).toLocaleString('ko-KR', { maximumFractionDigits: d });
  const sg = (x, d = 2) => (x > 0 ? '+' : '') + n(x, d);
  const NAME = { REJECTED: '거절', LOST: '거래소에 없음', EXPIRED: '안 보냄', SENT: '확인 중' };

  async function draw() {
    const el = document.getElementById('bundle');
    if (!el) return;
    let d;
    try { d = await api('/bundle-live'); } catch (e) { el.innerHTML = `<p class="muted">분산 묶음 칸을 불러오지 못했습니다: ${esc(e.message || e)}</p>`; return; }
    const r = d.run, t = d.today, live = r && !r.stopped;
    const head = live ? `실주문 중 · 계정 #${esc(r.account_id)} · 포지션 ${n(r.positions)}개${r.stop_reason ? ` · 정리하는 중(${esc(r.stop_reason)})` : ''}`
      : d.mode === 'on' ? `실주문 안 함${d.why ? ` (${esc(d.why)})` : ''}` : d.mode === 'shadow' ? '가상 성적만 기록 중(실주문 없음)' : '꺼짐';
    const pnl = r ? `<p>${r.stopped ? '지난 실주문' : '켠 뒤'} 손익 <b>${sg(r.pnl)} USDT</b> <span class="muted">(실현·수수료·펀딩비 ${sg(r.realized)} · 평가 ${sg(r.unrealized)}${d.loss && live ? ` · 한도 −${n(d.loss)}` : ''})</span>${r.stopped ? ` · 끝난 까닭: ${esc(r.stop_reason)}` : ''}</p>` : '';
    const bad = r && Object.keys(r.problems).length ? `<p class="muted">안 된 주문: ${Object.entries(r.problems).map(([k, v]) => `${esc(NAME[k] || k)} ${n(v)}`).join(' · ')}</p>` : '';
    const paper = d.paper.days ? `<p>가상 성적 ${n(d.paper.days)}일 · <b>${sg(d.paper.ret_pct)}%</b> · 최대 낙폭 ${n(d.paper.dd_pct, 2)}% <span class="muted">(배수 1 · 수수료·펀딩비 뺌)</span></p>` : '<p class="muted">가상 성적은 이틀째부터 쌓입니다.</p>';
    const today = t ? `<details><summary>${esc(t.date)} 목표 — LONG ${n(t.long)}종목 · SHORT ${n(t.short)}종목 · 총노출 ${n(t.gross * 100)}% · 순노출 ${sg(t.net * 100, 0)}%</summary>
      <p>${t.top.map(x => `${esc(x.symbol)} ${sg(x.pct)}%`).join(' · ')}</p></details>` : '';
    el.innerHTML = `<div style="border:1px solid var(--line2);border-radius:8px;padding:12px;margin:10px 0"><h2 style="font-size:15px;margin:0 0 4px">분산 묶음 — LONG+SHORT 하루 한 번</h2>
      <div class="muted">${head}</div>${pnl}${bad}${paper}${today}${d.last ? `<div class="muted">${esc(d.last.text)} · ${new Date(d.last.at).toLocaleString('ko-KR')}</div>` : ''}</div>`;
  }
  draw();
  setInterval(() => { if (!document.hidden) draw(); }, 60000);
})();
