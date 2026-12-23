/**
 * 🧪 Fix 500 (2026-12-02) — 급등 정점 SHORT · 돌파 LONG 그림자 현황 카드 (읽기 전용 · 주문 없음).
 * API: GET /api/v1/pump-flip/status · 숨김 탭이면 갱신하지 않는다 · 5분마다.
 */
(function () {
  const esc = s => String(s == null ? '' : s).replace(/[&<>"']/g, ch => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[ch]));
  const fut = sym => window.bnFut ? window.bnFut(sym) : esc(sym);              // 🔗 Fix 590 바이낸스 선물 차트
  const num = (x, d) => (x == null || isNaN(Number(x))) ? '—' : Number(x).toPrecision(d || 5);
  const pnl = x => (x == null || isNaN(Number(x))) ? '—' : (Number(x) >= 0 ? '+' : '') + Number(x).toFixed(1);
  const col = x => (x == null || isNaN(Number(x))) ? '#94a3b8' : (Number(x) >= 0 ? '#22c55e' : '#ef4444');
  const sideTag = s => s === 'SHORT' ? '<b style="color:#ef4444">SHORT</b>' : '<b style="color:#22c55e">LONG</b>';
  const kst = iso => { if (!iso) return '—'; const d = new Date(iso); return d.toLocaleString('ko-KR', { month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit' }); };
  const th = 'style="text-align:left;color:#94a3b8;font-weight:normal;padding-right:8px"';
  const ML = (k, a, o) => window.moreList ? window.moreList(k, a, o) : a.join('');   // 📋 Fix 586 5개 + 더보기

  async function loadPumpFlip() {
    const body = document.getElementById('pump-flip-body');
    const meta = document.getElementById('pump-flip-meta');
    if (!body) return;
    let d;
    try { d = await api('/pump-flip/status'); } catch (e) { body.textContent = '불러오기 실패'; return; }
    const L = d.last || {};
    if (meta) meta.textContent = L.at ? `마지막 회차 ${new Date(L.at).toLocaleTimeString('ko-KR', { hour: '2-digit', minute: '2-digit' })} · 감시 ${L.armed ?? '—'}종목${L.skipped ? ' · 건너뜀 ' + L.skipped : ''}` : '아직 회차 기록 없음';
    // 💰 Fix 501: 실주문 준비 상태 (그림자 = 가상 기록만 · 준비됨 = 실주문이 나감 — Fix 502 로 자동매매 전면 중단 중에도 이 가족은 예외 · 문구 Fix 592)
    const liveLine = L.live ? `<div style="margin-bottom:4px">실주문: ${L.live === '준비됨' ? '<b style="color:#f59e0b">켜짐 — 신호가 오면 실제 주문이 나간다 (자동매매 전면 중단 중에도 이 가족은 예외)</b>' : '<span style="color:#94a3b8">꺼짐 — ' + esc(L.live) + '</span>'}</div>` : '';
    const S = d.summary || {}, A = S.ALL || {}, sh = S.SHORT || {}, lg = S.LONG || {};
    const sumLine = `<div style="margin-bottom:6px">마감 ${A.n || 0}건 · 승 ${A.wins || 0} · 합계 <b style="color:${col(A.sum)}">${pnl(A.sum)}</b> <span style="color:#94a3b8">(증거금 100 기준)</span>` +
      ` · SHORT ${sh.n || 0}건 ${pnl(sh.sum)} · LONG ${lg.n || 0}건 ${pnl(lg.sum)}</div>`;
    const open = ML('pf-open', (d.open || []).map(t => `<tr><td>${fut(t.symbol)}</td><td>${sideTag(t.side)}</td><td>${num(t.entry)}</td><td style="color:#ef4444">${num(t.sl)}</td><td style="color:#22c55e">${num(t.tp)}</td><td>${kst(t.opened_at)}</td></tr>`), { row: true, cols: 6 });
    const watch = ML('pf-watch', (d.watching || []).map(w => `<span style="border:1px solid #47556966;border-radius:6px;padding:1px 6px;margin:2px;display:inline-block">${fut(w.symbol)} · 7일 최고 ${num(w.hi7)} ${w.prior ? '<span style="color:#f59e0b">2차 급등(LONG 만)</span>' : '<span style="color:#94a3b8">SHORT 대기</span>'}</span>`));
    const recent = ML('pf-recent', (d.recent || []).slice(0, 20).map(t => `<tr><td>${fut(t.symbol)}</td><td>${sideTag(t.side)}</td><td>${esc(t.why)}</td><td style="color:${col(t.roi)}">${pnl(t.roi)}</td><td>${kst(t.closed_at)}</td></tr>`), { row: true, cols: 5 });
    // 👀 Fix 506 감시 후보 표 (워커가 이미 계산한 값 · 15분마다 · 판정과 무관한 표시용)
    const B = d.board || null;
    let boardHtml = '';
    if (B && Array.isArray(B.rows)) {
      const next4 = B.next4 ? new Date(B.next4).toLocaleTimeString('ko-KR', { hour: '2-digit', minute: '2-digit' }) : '—';
      const cond = n => {
        if (!n) return '<span style="color:#64748b">4H 대기</span>';
        const tip = `48h 상승 ${n.rise ?? '—'}배 · 볼밴 폭 ${n.width ?? '—'} · RSI6 ${n.rsi3 ?? '—'} · 7일 고점 ${n.near_high ? '유지' : '아님'}`;
        const c = n.met >= 4 ? '#f59e0b' : (n.met >= 3 ? '#e2e8f0' : '#64748b');
        return `<span title="${esc(tip)}" style="color:${c}">${n.met}/4${n.met >= 4 ? ' · 다음 음봉이면 신호' : ''}</span>`;
      };
      const wait = r => {
        if (r.pos) return `${sideTag(r.pos.side)} 보유 · 손절 ${num(r.pos.sl)} · 익절 ${num(r.pos.tp)}`;
        if (r.watch) {
          const w = r.watch;
          const s = w.prior ? '<span style="color:#f59e0b">2차 급등 — SHORT 안 함</span>' : `SHORT: MACD 2봉 하락 기다림 (남은 ${w.short_left}봉${r.near ? ' · 지금 ' + (r.near.hist_down || 0) + '/2' : ''})`;
          const l = `LONG: 4H 종가 ${num(w.hi7)} 돌파${w.long_gap_pct != null ? ' (' + (w.long_gap_pct >= 0 ? '+' : '') + w.long_gap_pct + '%)' : ''} · 남은 ${w.long_left}봉`;
          return s + '<br>' + l;
        }
        if (r.cooldown) return '<span style="color:#64748b">같은 급등 신호 끝남(10일 쉼)</span>';
        return '<span style="color:#94a3b8">정점 신호 기다림</span>';
      };
      const modeTag = m => m === 'WATCH' ? '<b style="color:#c4b5fd">대기</b>' : (m === 'SHORT' || m === 'LONG' ? '<b>보유</b>' : '감시');
      const rows = ML('pf-board', B.rows.map(r => `<tr><td>${esc(r.sym)}</td><td>${modeTag(r.mode)}</td><td style="color:${col(r.chg24)}">${r.chg24 == null ? '—' : pnl(r.chg24) + '%'}</td><td>${cond(r.near)}</td><td>${wait(r)}</td><td style="color:#64748b">${r.arm_left_h == null ? '—' : r.arm_left_h + 'h'}</td></tr>`), { row: true, cols: 6 });
      const more = '';
      const LR = d.last_retry || null;
      const retryTxt = LR && LR.at ? ` · 마감 직후 재시도 ${new Date(LR.at).toLocaleTimeString('ko-KR', { hour: '2-digit', minute: '2-digit' })} (${LR.skipped ? '건너뜀 ' + esc(LR.skipped) : '밀린 ' + (LR.active || 0) + '종목'})` : '';
      boardHtml = `<div style="overflow-x:auto;margin-top:6px"><div style="color:#c4b5fd">감시 후보 ${B.rows.length}종목 · 다음 4H 판정 ${next4}${retryTxt}</div>` +
        `<table style="width:100%"><tr><th ${th}>종목</th><th ${th}>상태</th><th ${th}>24h</th><th ${th}>신호 조건</th><th ${th}>기다리는 것</th><th ${th}>감시 남음</th></tr>${rows || '<tr><td colspan=6 style="color:#94a3b8">없음</td></tr>'}</table>${more}</div>`;
    }
    body.innerHTML = liveLine + sumLine + boardHtml +
      `<div style="overflow-x:auto"><div style="color:#c4b5fd">열린 가상 포지션</div><table style="width:100%"><tr><th ${th}>종목</th><th ${th}>방향</th><th ${th}>진입</th><th ${th}>손절</th><th ${th}>익절</th><th ${th}>진입 시각</th></tr>${open || '<tr><td colspan=6 style="color:#94a3b8">없음</td></tr>'}</table></div>` +
      (boardHtml ? '' : `<div style="margin-top:6px"><div style="color:#c4b5fd">정점 신호 뒤 지켜보는 종목</div>${watch || '<span style="color:#94a3b8">없음</span>'}</div>`) +
      `<div style="overflow-x:auto;margin-top:6px"><div style="color:#c4b5fd">최근 마감</div><table style="width:100%"><tr><th ${th}>종목</th><th ${th}>방향</th><th ${th}>결과</th><th ${th}>손익</th><th ${th}>마감</th></tr>${recent || '<tr><td colspan=5 style="color:#94a3b8">없음</td></tr>'}</table></div>` +
      `<div style="color:#64748b;margin-top:4px">※ 표는 가상 기록 — 신호 즉시 진입 · 한 번에 전량 익절. 실주문은 방식이 다르다: 신호 뒤 가격이 더 간 다음(관제실 대기 % 설정) 진입하고 나눠서 익절한다 → 이 표의 승률·손익은 실제 계좌 성적이 아니다.</div>`;
  }
  if (typeof window !== 'undefined') {
    window.loadPumpFlip = loadPumpFlip;
    document.addEventListener('DOMContentLoaded', () => {
      setTimeout(() => { if (!document.hidden) loadPumpFlip(); }, 2500);
      setInterval(() => { if (!document.hidden) loadPumpFlip(); }, 5 * 60000);
      document.addEventListener('visibilitychange', () => { if (!document.hidden) loadPumpFlip(); });
    });
  }
})();
