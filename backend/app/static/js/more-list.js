/**
 * 📋 Fix 586 (2026-12-21 사장님 「모니터링 심볼은 모두 5개만 보여주고 나머진 더보기 기능으로 만들어줘」) — 공용 「더보기」.
 * moreList(key, items, {n:5, row:true, cols:6}) → 앞 n개 + 숨긴 나머지(hidden) + 「▼ 더보기 N개 / ▲ 접기」 단추.
 * 펼침 상태는 key 별로 localStorage 에 남아 다시 그려도(5분·1분 갱신) 유지된다. 표시만 — 자료는 바꾸지 않는다.
 */
(function () {
  const open = window.__moreOpen = window.__moreOpen || {};
  try { Object.assign(open, JSON.parse(localStorage.getItem('moreOpen') || '{}')); } catch (e) { /* 저장 못 해도 화면은 동작 */ }
  const label = (key, extra) => open[key] ? '▲ 접기' : `▼ 더보기 ${extra}개`;
  const btn = (key, extra) => `<button type="button" data-extra="${extra}" onclick="moreToggle('${key}', this)" style="color:#93c5fd;background:none;border:none;padding:2px 0;cursor:pointer;font-size:inherit">${label(key, extra)}</button>`;

  window.moreToggle = function (key, el) {
    open[key] = !open[key];
    try { localStorage.setItem('moreOpen', JSON.stringify(open)); } catch (e) { /* 무시 */ }
    document.querySelectorAll(`[data-more="${key}"]`).forEach(x => { x.hidden = !open[key]; });
    if (el) el.textContent = label(key, el.dataset.extra);
  };

  // 🔗 Fix 590 (2026-12-22 사장님 「모니터링중인 심볼을 선택하면 https://www.binance.com/en/futures/ … 선택한 심볼코인 차트로 연결해줘」)
  //   bnFut(심볼, 보일 글자) → 바이낸스 선물 차트 새 탭 링크. 줄 클릭(펼침 등)과 겹치지 않게 전파를 막는다.
  const escH = s => String(s == null ? '' : s).replace(/[&<>"']/g, ch => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[ch]));
  window.bnFutUrl = sym => 'https://www.binance.com/en/futures/' + encodeURIComponent(String(sym || '').trim().toUpperCase());
  window.bnFut = function (sym, text) {
    const s = String(sym || '').trim();
    if (!s) return escH(text);
    return `<a href="${escH(window.bnFutUrl(s))}" target="_blank" rel="noopener" onclick="event.stopPropagation()" ` +
      `style="color:inherit;text-decoration:underline dotted;text-underline-offset:2px" title="🔗 ${escH(s)} — 바이낸스 선물 차트 새 탭">${escH(text == null ? s : text)}</a>`;
  };

  window.moreList = function (key, items, opts) {
    const o = Object.assign({ n: 5, row: false, cols: 1 }, opts || {});
    if (!Array.isArray(items) || items.length <= o.n) return (items || []).join('');
    const extra = items.length - o.n, h = open[key] ? '' : ' hidden';
    const rest = items.slice(o.n).map(x => o.row ? x.replace(/^<tr/, `<tr data-more="${key}"${h}`) : `<div data-more="${key}"${h}>${x}</div>`).join('');
    const foot = o.row ? `<tr><td colspan="${o.cols}">${btn(key, extra)}</td></tr>` : `<div>${btn(key, extra)}</div>`;
    return items.slice(0, o.n).join('') + rest + foot;
  };
})();
