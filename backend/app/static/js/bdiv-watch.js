/**
 * 🔻 Fix 586 (2026-12-21 사장님) — 4시간봉 약세 다이버전스 감시 목록 카드 (왼쪽 맨 위 · 읽기 전용 · 주문 없음).
 * 전고점을 넘었는데 거래량·RSI·MACD 막대·OBV·CCI 가 약해진 코인 → 15분 볼린저 상단 +15% (SHORT 진입 자리)까지 남은 거리.
 * API: GET /api/v1/bdiv/watch · 숨김 탭이면 갱신하지 않는다 · 1분마다(표는 서버가 15분마다 만든다).
 */
(function () {
  const esc = s => String(s == null ? '' : s).replace(/[&<>"']/g, ch => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[ch]));
  const num = x => (x == null || isNaN(Number(x))) ? '—' : Number(x).toPrecision(5);
  const hm = ms => ms ? new Date(ms).toLocaleString('ko-KR', { month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit' }) : '—';
  const th = 'style="text-align:left;color:#94a3b8;font-weight:normal;padding-right:6px"';
  const ML = (k, a, o) => window.moreList ? window.moreList(k, a, o) : a.join('');   // 📋 Fix 586 5개 + 더보기

  async function loadBdivWatch() {
    const body = document.getElementById('bdiv-watch-body');
    const meta = document.getElementById('bdiv-watch-meta');
    if (!body) return;
    let d;
    try { d = await api('/bdiv/watch'); } catch (e) { body.textContent = '불러오기 실패'; return; }
    const L = d.last || {};
    if (meta) meta.textContent = d.at ? `표 ${new Date(d.at).toLocaleTimeString('ko-KR', { hour: '2-digit', minute: '2-digit' })}${L.skipped ? ' · 건너뜀 ' + L.skipped : ''}` : (L.skipped ? '건너뜀 ' + L.skipped : '아직 회차 없음');
    const rows = (d.rows || []);
    const now = Date.now();
    const tr = rows.map(r => {
      const tip = `신호 봉 ${hm(r.sig_t)} · 전고점 ${num(r.peak)} → 고가 ${num(r.high)} · RSI ${r.rsi_peak}→${r.rsi} · CCI ${r.cci_peak}→${r.cci} · 거래량 ${r.vol_ratio == null ? '—' : Math.round(r.vol_ratio * 100) + '%'} · 15분 상단 ${num(r.upper)}`;
      const gap = r.gap_pct == null ? '—' : (r.touched || r.gap_pct <= 0 ? '<b style="color:#ef4444">도달</b>' : '+' + r.gap_pct.toFixed(1) + '%');
      const left = r.until ? Math.max(0, Math.round((r.until - now) / 3600000)) + 'h' : '—';
      return `<tr title="${esc(tip)}"><td><b>${esc(r.symbol.replace(/USDT$/, ''))}</b></td><td>${num(r.price)}</td><td style="color:#fca5a5">${num(r.trigger)}</td><td>${gap}</td><td style="color:#64748b">${left}</td></tr>`;
    });
    const trHtml = ML('bdiv', tr, { row: true, cols: 5 });
    body.innerHTML = `<table style="width:100%"><tr><th ${th}>종목</th><th ${th}>현재가</th><th ${th}>진입 자리</th><th ${th}>남은 거리</th><th ${th}>유효</th></tr>` +
      (trHtml || '<tr><td colspan=5 style="color:#94a3b8">지금 조건에 맞는 코인 없음</td></tr>') + '</table>' +
      '<div style="color:#64748b;margin-top:4px">진입 자리 = 15분 볼린저 상단 +15% · 줄에 마우스를 올리면 근거 · 표시만(주문 없음)</div>';
  }
  if (typeof window !== 'undefined') {
    window.loadBdivWatch = loadBdivWatch;
    document.addEventListener('DOMContentLoaded', () => {
      setTimeout(() => { if (!document.hidden) loadBdivWatch(); }, 1500);
      setInterval(() => { if (!document.hidden) loadBdivWatch(); }, 60000);
      document.addEventListener('visibilitychange', () => { if (!document.hidden) loadBdivWatch(); });
    });
  }
})();
