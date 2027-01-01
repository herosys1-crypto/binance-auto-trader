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

  // 📊 Fix 518 위험 막대 → Fix 522 카드 모양 · Fix 523 막대 파랑/빨강(사장님 「막대 색은 파란색과 빨간색으로 해줘」) (사장님 「보기 좋고 한눈에 파악할수 있게 정리해줘 휴대폰에서 볼때도 잘 볼수 있게 해줘」)
  //   ① 위험 배지·현재가·ROI ② 꽉 찬 막대 + 양 끝 확률 ③ 가격 칸(타일) ④ 차트 참고(칩) ⑤ 추가 계산 표 — 휴대폰에선 카드가 화면 폭에 고정
  const pct = x => (x >= 0 ? '+' : '') + Number(x).toFixed(1) + '%';
  const CSS = `
.pr-card{position:sticky;left:0;max-width:min(1180px,calc(100vw - 28px));background:#0b1222;border:1px solid #1e293b;border-left:4px solid var(--pr-c,#64748b);border-radius:8px;padding:4px 10px;margin:1px 0 2px;color:#cbd5e1;font-size:12.5px;line-height:1.45;white-space:normal}
.pr-top{display:flex;flex-wrap:wrap;align-items:center;gap:4px 10px}
.pr-badge{font-weight:700;padding:1px 8px;border-radius:999px;background:var(--pr-c,#64748b);color:#0b1222;font-size:12px}
.pr-roi{font-weight:700;font-size:14px}
.pr-mut{color:#64748b}
.pr-bar{display:flex;height:10px;border-radius:5px;overflow:hidden;background:#334155;margin:6px 0 2px}
.pr-bar i{display:block;height:100%}
.pr-ends{display:flex;justify-content:space-between;gap:8px;font-weight:700;font-size:12.5px}
.pr-tiles{display:grid;grid-template-columns:repeat(auto-fill,minmax(150px,1fr));gap:5px;margin-top:6px}
.pr-tile{background:#111b2e;border:1px solid #1e293b;border-radius:6px;padding:3px 7px}
.pr-tile b{display:block;font-size:13px}
.pr-tile small{color:#94a3b8;font-size:11px}
.pr-warn{color:#f59e0b;font-size:11.5px;margin-top:4px}
.pr-chips{display:flex;flex-wrap:wrap;gap:4px;margin-top:6px;align-items:center}
.pr-chip{padding:0 7px;border-radius:999px;font-size:11.5px;border:1px solid}
.pr-up{color:#4ade80;border-color:#14532d;background:#052e16}
.pr-dn{color:#f87171;border-color:#7f1d1d;background:#2a0a0a}
.pr-scen{margin-top:7px;border-top:1px dashed #1e293b;padding-top:5px}
.pr-scen-h{display:flex;align-items:center;gap:8px;flex-wrap:wrap}
.pr-btn{background:#1e293b;color:#fbbf24;border:1px solid #475569;border-radius:5px;padding:1px 9px;cursor:pointer;font-size:12px}
.pr-tw{overflow-x:auto;-webkit-overflow-scrolling:touch}
.pr-t{border-collapse:collapse;margin-top:3px;font-size:12px}
.pr-card table.pr-t{width:100% !important;min-width:0 !important}
.pr-t th{color:#64748b;font-weight:500;text-align:right;padding:1px 6px;white-space:nowrap}
.pr-t td{text-align:right;padding:2px 6px;border-top:1px solid #16213a;white-space:nowrap;font-size:12px !important}
.pr-t th:first-child,.pr-t td:first-child{text-align:left}
.pr-t tr.pr-custom td{background:#1c1606}
.pr-note{color:#94a3b8;font-size:11.5px;margin-top:3px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.pr-mgr{margin-top:4px;font-size:12px}
.pr-trend{margin-top:5px;background:#0f1b33;border:1px solid #1e3a5f;border-radius:6px;padding:4px 8px}
.pr-trend .pr-chips{margin-top:3px}
.pr-tw .t30{color:#93c5fd}
.pr-t td.pr-ok{text-align:left;min-width:190px;white-space:normal;line-height:1.35}
.pr-okbar{display:flex;height:7px;border-radius:4px;overflow:hidden;background:#1e293b;margin:1px 0 2px}
.pr-okbar i{display:block;height:100%}
.pr-row{display:flex;flex-wrap:wrap;align-items:center;gap:2px 12px;line-height:1.35}
.pr-info{flex:0 0 auto;white-space:nowrap}
.pr-info .pr-mut{font-size:11px}
.pr-row .pr-ends{display:flex;align-items:center;gap:6px;font-size:12px}
.pr-row .pr-ends>.pr-bar{flex:1 1 auto;margin:0;height:8px;min-width:60px}
.pr-info .pr-badge{font-size:11px;padding:0 7px}
.pr-info .pr-roi{font-size:13px}
.pr-l{flex:0 1 300px;min-width:0}
.pr-row>.pr-trend{flex:1 1 340px;min-width:0;margin-top:0;padding:1px 8px}
.pr-row>.pr-trend .pr-chips{display:inline;margin:0 0 0 4px}
.pr-row>.pr-trend .pr-chips>.pr-chip{display:inline-block;margin-right:3px}
.pr-row>.pr-trend .pr-chips>.pr-mut{display:none}
.pr-row>.pr-trend .pr-hm,.pr-row>.pr-trend .pr-und,.pr-row>.pr-trend .pr-tt{display:none}
.pr-row>.pr-trend::before{content:'📈 30일 ';color:#93c5fd;font-weight:700}
.pr-row>.pr-trend .pr-chip{font-size:10.5px;padding:0 5px}
.pr-row>.pr-trend{white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.pr-row>.pr-trend .pr-chips{flex-wrap:nowrap}
.pr-row>.pr-trend .pr-chip{flex:0 0 auto;white-space:nowrap}
.pr-row .pr-ends>span{white-space:nowrap}
.pr-row .pr-ends>.pr-hm{min-width:0;overflow:hidden;text-overflow:ellipsis}
.pr-mbtn{cursor:pointer;color:#93c5fd;font-size:12px;padding:1px 10px;border:1px solid #1e3a5f;border-radius:999px;background:#0f1b33;white-space:nowrap;flex:0 0 auto;align-self:center;margin-top:0}
.pr-mbtn:hover{background:#13254a}
.pr-more[hidden]{display:none}
.pr-more{margin-top:2px}
.pr-oksum{margin-top:4px;font-size:11.5px;color:#cbd5e1;background:#0f1b33;border:1px solid #1e3a5f;border-radius:6px;padding:3px 8px}
@media (max-width:767px){.pr-card{font-size:12px;padding:6px 8px}.pr-hm{display:none !important}.pr-tiles{grid-template-columns:repeat(2,minmax(0,1fr))}.pr-note{white-space:normal}
.pr-t thead{display:none}.pr-t,.pr-t tbody{display:block}.pr-t tr{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:1px 6px;border-top:1px solid #16213a;padding:4px 0}
.pr-t td{border:0;text-align:left !important;padding:0 !important;white-space:normal}.pr-t td:first-child,.pr-t td.pr-ok{grid-column:1/-1}.pr-t td.pr-ok{min-width:0}.pr-t td[data-l]::before{content:attr(data-l) ' ';color:#64748b;font-size:10.5px}}`;
  function ensureCss() {
    if (typeof document === 'undefined' || document.getElementById('pr-style')) return;
    const st = document.createElement('style');
    st.id = 'pr-style';
    st.textContent = CSS;
    document.head.appendChild(st);
  }
  const DANGER_C = { '위험': '#ef4444', '주의': '#f59e0b' };
  // 📈 Fix 524 추세 반영 30일 (사장님 「여기도 추세를 반영한것도 같이 넣어줘」) — 과거 522종목·180일 같은 추세 실측
  const T_NOTE = '과거 522종목·180일에서 지금과 같은 추세(4H·일봉 EMA20/50·7일 변화)였던 날 뒤 30일 실측 · 상장폐지 종목이 빠져 청산 쪽은 실제보다 낮게 나올 수 있음 · 펀딩비 없음';
  function trendHtml(T, R) {
    if (!T) return '';
    const st = (T.state || []).map(x => `<span class="pr-chip ${x[1] ? 'pr-up' : 'pr-dn'}">${x[1] ? '✔' : '✖'} ${esc(x[0])}</span>`).join('');
    const B = T.bar;
    const line = (B && R) ? `<b style="color:#60a5fa">🎯 ${esc(R.fav.name)} ${B.fav}%</b> · <b style="color:#f87171">🛑 ${esc(R.adv.name)} ${B.adv}%</b> · ` +
      `<span class="pr-und" style="color:#cbd5e1">둘 다 안 닿음 ${B.und}%</span> <span class="pr-mut pr-hm">(${esc(B.level)} ${usd(B.n)}건${B.clamped ? ' · 표 범위 밖 근사' : ''})</span>` : '<span class="pr-mut">표본 없음</span>';
    // Fix 588: 막대 옆에선 두 줄로 잘리므로(사장님 「2-3줄은 세로간이 늘어나지 않을 만큼만 노출해줘」) 전체 내용은 마우스를 올리면 보인다
    const full = (line + (T.state || []).map(x => ` · ${x[1] ? '✔' : '✖'} ${esc(x[0])}`).join('')).replace(/<[^>]*>/g, '').replace(/"/g, '&quot;');
    return `<div class="pr-trend" title="${full}&#10;${T_NOTE}"><b class="pr-tt" style="color:#93c5fd">📈 추세 반영 · 30일 안</b> ${line}` +
      (st ? `<div class="pr-chips"><span class="pr-mut">지금 추세</span>${st}</div>` : '') + '</div>';
  }
  // 🔽 Fix 588 (2026-12-21 사장님 「위에 선택한 부분만 노출하고 아래선택한건 더보기 기능으로 감춰줘」)
  //   가격 칸·차트 칩·추가 계산·관리·알림 줄은 접어 둔다. 목록이 5초마다 다시 그려지므로 펼친 카드는 id 로 기억한다.
  //   더보기 버튼은 추세 칸 오른쪽 빈칸에 (사장님 「더보기를 오른쪽 빈칸에 넣어줘」) · 좁은 화면에선 아래로 내려간다
  const moreOpen = {};
  const moreLabel = open => (open ? '▲ 접기' : '▼ 더보기');   // 글자 짧게 — 추세 칸에 폭을 더 준다(588c)
  function moreBtn(id) {
    return `<button type="button" class="pr-mbtn" title="가격 칸·차트·추가 계산·관리·알림" onclick="event.stopPropagation(); posriskMore(${id}, this)">${moreLabel(!!moreOpen[id])}</button>`;
  }
  // open: true/false 로 상태만 바꾸거나, 버튼 요소를 넘기면 뒤집고 그 카드의 접는 칸을 바로 열고 닫는다
  function posriskMore(id, open) {
    const btn = (open && typeof open === 'object') ? open : null;
    const on = btn ? !moreOpen[id] : !!open;
    if (on) moreOpen[id] = 1; else delete moreOpen[id];
    if (btn) {
      btn.innerHTML = moreLabel(on);
      const box = btn.closest('.pr-card') && btn.closest('.pr-card').querySelector('.pr-more');
      if (box) box.hidden = !on;
    }
  }
  function riskHtml(k, extra) {
    if (!k) return '';
    const R = k.risk, out = [];
    const dc = R ? (DANGER_C[R.danger] || '#94a3b8') : '#64748b';
    const roiC = Number(k.roi) >= 0 ? '#4ade80' : '#f87171';
    const C = k.chart;
    // Fix 588c (사장님 「가능하면 전략 인스턴스 심볼 진입한 포지션이 많이 한화면에 나와야해」): 현재가·ROI 를 두 줄 칸으로 막대 왼쪽에 → 카드 = 2줄
    const pxH = `${R ? `<span class="pr-badge">${esc(R.danger)}</span> ` : ''}<span>현재 <b>${num(k.px)}</b>${k.px_src === '1h' ? '<span class="pr-mut">(1H 종가)</span>' : ''}</span>`;
    const roiH = `<span class="pr-roi" style="color:${roiC}">ROI ${pct(k.roi)}</span>` +
      (C ? ` <span class="pr-mut">24h ${C.chg24 == null ? '—' : pct(C.chg24)} · 7일 ${C.chg7d == null ? '—' : pct(C.chg7d)}</span>` : '');
    let barH = '';
    if (R) {
      const pf = Math.max(0, Math.min(100, Number(R.p_fav)));
      // Fix 588d: 막대와 양 끝 확률을 한 줄로 (사장님 「가능하면 한화면에 많은 전략을 볼수 있길」)
      barH = `<div class="pr-ends" title="${esc(R.fav.name)} 먼저 ${R.p_fav}% · ${esc(R.adv.name)} 먼저 ${R.p_adv}% · 거리 공식(과거 522종목 검증) · 장세 따라 ${R.lo}~${R.hi}%">` +
        `<span style="color:#60a5fa">🎯 ${esc(R.fav.name)} ${R.p_fav}%</span>` +
        `<div class="pr-bar"><i style="width:${pf}%;background:#2563eb"></i><i style="width:${100 - pf}%;background:#dc2626"></i></div>` +
        `<span style="color:#f87171">${R.p_adv}% ${esc(R.adv.name)}</span></div>`;
    }
    // 🔽 Fix 588: 막대 오른쪽에 추세 30일(사장님 「지금 선택한 이미지는 가로막대 오른쪽에 넣어줘」) · 휴대폰에선 아래로 내려간다
    const tb = trendHtml(k.trend, R);
    const rowAt = out.length;
    out.push('');                                            // 막대·추세·더보기 줄 — 접을 내용을 다 모은 뒤 채운다
    const topN = out.length;                                 // 🔽 Fix 588: 여기까지(현재가·ROI·막대·추세)만 늘 보이고 아래는 「더보기」
    const lv = (k.levels || []).map(x => {
      const c = x.kind === 'fav' ? '#4ade80' : (x.kind === 'adv' ? '#f87171' : '#fbbf24');
      const ic = x.kind === 'add' ? '➕' : (x.kind === 'fav' ? '🎯' : '🛑');
      return `<div class="pr-tile"><small>${ic} ${esc(x.name)}</small><b style="color:${c}">${num(x.price)} <small>(${pct(x.dist)})</small></b></div>`;
    });
    if (lv.length) out.push(`<div class="pr-tiles">${lv.join('')}</div>`);
    if (k.force_sl_off && !(k.levels || []).some(x => x.kind === 'add')) out.push('<div class="pr-warn">⚠️ 강제손절 꺼짐 · 남은 추가 단계 없음</div>');
    if (C) {
      const chips = (C.bull || []).map(x => `<span class="pr-chip pr-up">▲ ${esc(x)}</span>`)
        .concat((C.bear || []).map(x => `<span class="pr-chip pr-dn">▼ ${esc(x)}</span>`));
      if (chips.length) out.push(`<div class="pr-chips"><span class="pr-mut" title="차트 근거는 방향 확률을 못 맞춘다(과거 검증 47~51%) — 확률에 섞지 않고 참고로만">차트(참고)</span>${chips.join('')}</div>`);
    }
    const sh = scenHtml(k._sid, k);
    if (sh) out.push(sh);
    if (extra) out.push(extra);
    ensureCss();
    const parts = out.slice(topN), id = Math.max(0, parseInt(k._sid, 10) || 0);
    const btn = parts.length ? moreBtn(id) : '';
    out[rowAt] = `<div class="pr-row"><div class="pr-info">${pxH} ${roiH}</div>${barH ? `<div class="pr-l">${barH}</div>` : ''}${tb}${btn}</div>`;
    const box = parts.length ? `<div class="pr-more"${moreOpen[id] ? '' : ' hidden'}>${parts.join('')}</div>` : '';
    return `<div class="pr-card" style="--pr-c:${dc}">${out.slice(0, topN).join('')}${box}</div>`;
  }

  // ➕ Fix 519 추가 계산기: 지금 가격으로 더 넣으면 새 평단·본전·TP1·청산(근사)·먼저 닿을 확률·청산 때 잃는 증거금
  const custom = {};                                         // 인스턴스 id → 직접 입력 결과 (목록이 다시 그려져도 유지)
  const usd = x => Number(x).toLocaleString('ko-KR', { maximumFractionDigits: 0 });
  function scenLine(x) {          // 표 한 줄 (Fix 522) — 열: 추가 · 평단 · 본전까지 · 본전 먼저 · TP1까지 · 청산까지 · 청산되면
    const p = x.p_be ? `<b style="color:#4ade80">${x.p_be[0]}%</b><span class="pr-mut pr-hm"> (${x.p_be[1]}~${x.p_be[2]})</span>` : '—';
    const head = x.add > 0 ? `<b>+${usd(x.add)}</b>${x.custom ? ' <span class="pr-mut">직접</span>' : ''}` : '<b>추가 없음</b>';
    return `<tr${x.custom ? ' class="pr-custom"' : ''}><td>${head}</td><td data-l="평단">${num(x.avg)}</td><td data-l="본전까지">${pct(x.be_pct)}</td>` +
      `<td data-l="본전 먼저">${p}</td><td class="pr-hm" data-l="TP1까지">${pct(x.tp1_pct)}</td><td data-l="청산까지">${x.liq_pct == null ? '—' : pct(x.liq_pct)}</td>` +
      `<td data-l="청산되면 잃음" style="color:#f87171">${usd(x.risk_margin)}</td>` +
      `<td class="t30 pr-ok" data-l="📈 성공 확률(추세·30일)">${okHtml(x.t30)}</td></tr>`;
  }
  // 📈 Fix 525 성공 확률 (사장님 「이렇게 추가 했을때 성공확율을 분석해서 표현해줘」) — 같은 추세 30일 실측: 본전 탈출 · TP1 · 청산 · 미정
  function okHtml(t) {
    if (!t) return '<span class="pr-mut">—</span>';
    const f = Math.max(0, Number(t.fav) || 0), a = Math.max(0, Number(t.adv) || 0), u = Math.max(0, 100 - f - a);
    const T = t.tp1;
    return `<div class="pr-okbar" title="30일 안: 본전 먼저 ${f}% · 청산 먼저 ${a}% · 둘 다 안 닿음 ${Math.round(u * 10) / 10}%">` +
      `<i style="width:${f}%;background:#2563eb"></i><i style="width:${u}%;background:#334155"></i><i style="width:${a}%;background:#dc2626"></i></div>` +
      `<div><b style="color:#60a5fa">본전 ${f}%</b> · <span style="color:#f87171">청산 ${a}%</span> · <span class="pr-mut">미정 ${Math.round(u)}%</span></div>` +
      `<div class="pr-mut">${T ? `🎯 TP1 ${T.fav}%` : '🎯 TP1 —'}${t.win != null ? ` · 결판 나면 본전 <b style="color:#e2e8f0">${t.win}%</b>` : ''}</div>`;
  }
  // 한 줄 요약: 추가 없음 대비 성공(30일 본전) 몇 %p 오르고, 청산 때 잃는 돈은 얼마 늘어나는지
  function okSummary(sc) {
    const base = sc.find(x => !(x.add > 0));
    const best = sc.filter(x => x.add > 0 && x.t30).sort((p, q) => q.t30.fav - p.t30.fav)[0];
    if (!base || !base.t30 || !best) return '';
    const dF = Math.round((best.t30.fav - base.t30.fav) * 10) / 10, dA = Math.round((best.t30.adv - base.t30.adv) * 10) / 10;
    return `<div class="pr-oksum">📈 +${usd(best.add)} 넣으면 30일 안 본전 <b style="color:#60a5fa">${base.t30.fav}% → ${best.t30.fav}%</b> (${dF >= 0 ? '+' : ''}${dF}%p) · ` +
      `청산 먼저 ${base.t30.adv}% → ${best.t30.adv}% (${dA >= 0 ? '+' : ''}${dA}%p) · 대신 청산되면 잃는 돈 <b style="color:#f87171">${usd(base.risk_margin)} → ${usd(best.risk_margin)}</b>` +
      ` · 미정 ${Math.round(100 - best.t30.fav - best.t30.adv)}% = 30일 뒤에도 물려 있음</div>`;
  }
  function scenHtml(sid, k) {
    const sc = (k.scen || []).slice();
    if (custom[sid]) sc.push(custom[sid]);
    if (!sc.length) return '';
    return `<div class="pr-scen"><div class="pr-scen-h"><b style="color:#fbbf24">➕ 추가하면</b>` +
      `<span class="pr-mut" style="font-size:11px">지금 가격·레버리지 그대로 · 청산가 근사 · 주문 없음</span>` +
      `<button class="pr-btn" onclick="event.stopPropagation(); posriskCustom(${Math.max(0, parseInt(sid, 10) || 0)})">직접 입력</button></div>` +
      `<div class="pr-tw"><table class="pr-t"><thead><tr><th>추가</th><th>평단</th><th>본전까지</th><th>본전 먼저</th><th class="pr-hm">TP1까지</th><th>청산까지</th><th>청산되면 잃음</th><th title="${T_NOTE}">📈 성공 확률 (추세·30일)</th></tr></thead>` +
      `<tbody>${sc.map(scenLine).join('')}</tbody></table></div>${okSummary(sc)}</div>`;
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
    ensureCss();
    const mgr = {};
    (d.mgr || []).forEach(m => { mgr[`${m.sym}:${m.side}`] = m; });
    document.querySelectorAll('#strategies-tbody tr.act-row').forEach(tr => {
      const sid = tr.dataset.sid, cell = tr.querySelector('.act-cell');
      if (!cell) return;
      const notes = (d.notes || {})[sid] || [];
      const m = tr.dataset.fam === 'pumpflip' ? mgr[`${tr.dataset.sym}:${tr.dataset.side}`] : null;
      // 목록이 5초마다 다시 그려지므로 접는 칸 대신 최근 2건을 바로 보여준다
      const sub = (m ? [`<div class="pr-mgr">${mgrText(m)}</div>`] : [])
        .concat(notes.slice(0, 2).map((n, i) => `<div class="pr-note">${i ? '↳ ' : '📨 '}${noteHtml(n)}</div>`));
      const rk = riskHtml((d.risk || {})[sid] ? Object.assign({ _sid: sid }, d.risk[sid]) : null, sub.join(''));
      const lines = rk ? [rk] : sub;                         // 위험 자료가 없으면 관리·알림 줄만
      cell.innerHTML = lines.join('');
      tr.style.display = lines.length ? '' : 'none';
    });
    renderShadow(d.shadow || []);
  }

  function renderShadow(rows) {
    const box = document.getElementById('shadow-activity');
    if (!box) return;
    box.style.display = rows.length ? '' : 'none';           // 📋 Fix 586: 왼쪽 열 카드 — 비면 숨김
    if (!rows.length) { if (box.innerHTML) box.innerHTML = ''; lastShadowHtml = ''; return; }
    const open = localStorage.getItem('shadowActivityOpen') !== '0';
    const items = rows.map(r => {
      const side = r.side === 'SHORT' ? '<b style="color:#ef4444">SHORT</b>' : '<b style="color:#22c55e">LONG</b>';
      const kids = (r.kids || []).length ? ` · <span style="color:#f59e0b">${esc(r.kids.join(' · '))}</span>` : '';
      const head = `<b>${window.bnFut ? window.bnFut(r.symbol) : esc(r.symbol)}</b> ${side} <span style="color:#64748b">${esc(r.fam)}</span> · 진입 ${num(r.entry)} · 손절 ${r.sl == null ? '없음' : num(r.sl)} · 익절 ${r.tp == null ? '없음' : num(r.tp)} <span style="color:#64748b">${ago(r.opened_at)}</span>${kids}`;
      const sub = [r.mgr ? mgrText(r.mgr) : '', r.note ? '📨 ' + noteHtml(r.note) : ''].filter(Boolean).map(x => `<div style="padding-left:12px">${x}</div>`).join('');
      return `<div style="padding:3px 0;border-bottom:1px solid #1e293b">${head}${sub}</div>`;
    });
    const itemsHtml = window.moreList ? window.moreList('shadow', items) : items.join('');   // 📋 Fix 586 5건 + 더보기
    const html = `<details ${open ? 'open' : ''} ontoggle="localStorage.setItem('shadowActivityOpen', this.open ? '1' : '0')" style="padding:4px 12px;font-size:var(--font-sm)">` +
      `<summary style="cursor:pointer;color:#c4b5fd">🧪 그림자 가족 진행 ${rows.length}건 <span style="color:#64748b">(가상 기록 · 주문 없음)</span></summary>${itemsHtml}</details>`;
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
      `<td colspan="9" class="act-cell" style="font-size:var(--font-sm);line-height:1.45;padding:1px 6px 2px;white-space:normal;color:#cbd5e1"></td></tr>`;   // Fix 522: 첫 칸까지 써서 휴대폰에서 카드가 화면 왼쪽부터
  }

  if (typeof window !== 'undefined') {
    window.loadStrategyActivity = loadStrategyActivity;
    window.activityRowHtml = activityRowHtml;
    window.posriskCustom = posriskCustom;
    window.posriskMore = posriskMore;
    document.addEventListener('visibilitychange', () => { if (!document.hidden) loadStrategyActivity(); });
  }
  if (typeof module !== 'undefined') module.exports = { mgrText, activityRowHtml, riskHtml, posriskMore };
})();
