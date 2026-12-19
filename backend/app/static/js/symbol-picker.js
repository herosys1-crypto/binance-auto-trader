/**
 * 🩹 Fix 570 (2026-12-20 사장님 「모바일에서 새 전략(기존방식) 심볼 입력시 선택한 박스가 선택되지 않아」)
 *
 * 심볼 자동완성 목록을 직접 그린다.
 *   예전 = 브라우저 기본 목록(input list=…). 모바일에서는 그 창을 브라우저가 따로 그려서 눌러도 값이
 *   안 들어가거나 input/change 가 안 튀고, 우리 코드로는 고칠 수 없었다(v92 · Fix 390 은 우회만).
 *   지금 = 우리 화면 안의 버튼 목록. 누르면 값을 넣고 input·change 를 직접 보낸다.
 *
 * 자료 = 기존 <datalist id="cm-symbol-list"> 의 option (loadCmSymbols 가 채움, 시세 쪽 완성 심볼 확인도 같이 씀).
 * 값을 코드로 넣는 곳(급등 순위·템플릿 등)의 input 이벤트에는 열리지 않는다 — 사람 입력(isTrusted)만.
 */
(function () {
  const MAX = 30;      // 한 번에 보여 줄 최대 줄 수 (Claude가 정함)

  /** 검색: 앞에서 맞는 것 먼저, 그다음 중간에 들어 있는 것. */
  function matchSymbols(options, query, max) {
    const q = String(query || '').toUpperCase().trim();
    if (!q) return [];
    const head = [], mid = [];
    for (const o of options) {
      const at = String(o.value).toUpperCase().indexOf(q);
      if (at === 0) head.push(o); else if (at > 0) mid.push(o);
    }
    return head.concat(mid).slice(0, max || MAX);
  }

  function attach(input) {
    if (!input || input.dataset.picker) return;
    input.dataset.picker = '1';
    const box = document.createElement('div');
    box.id = input.id + '-picker';
    box.className = 'symbol-picker hidden';
    box.setAttribute('role', 'listbox');
    const parent = input.parentElement;
    parent.style.position = 'relative';
    parent.appendChild(box);
    input.setAttribute('role', 'combobox');
    input.setAttribute('aria-autocomplete', 'list');
    input.setAttribute('aria-controls', box.id);
    input.setAttribute('aria-expanded', 'false');
    let active = -1;

    const isOpen = () => !box.classList.contains('hidden');
    const close = () => {
      box.classList.add('hidden');
      active = -1;
      input.setAttribute('aria-expanded', 'false');
      input.removeAttribute('aria-activedescendant');
    };
    const mark = (n) => {
      const rows = box.children;
      if (!rows.length) return;
      active = (n + rows.length) % rows.length;
      for (let i = 0; i < rows.length; i++) rows[i].setAttribute('aria-selected', String(i === active));
      input.setAttribute('aria-activedescendant', rows[active].id);
      rows[active].scrollIntoView({ block: 'nearest' });
    };
    const open = () => {
      const src = document.getElementById('cm-symbol-list');
      const found = matchSymbols(src ? Array.from(src.options) : [], input.value, MAX);
      box.textContent = '';
      if (!found.length) { close(); return; }
      found.forEach((o, i) => {
        const row = document.createElement('button');
        row.type = 'button';
        row.tabIndex = -1;
        row.id = box.id + '-' + i;
        row.dataset.symbol = o.value;
        row.setAttribute('role', 'option');
        row.setAttribute('aria-selected', 'false');
        row.textContent = o.label || o.value;
        box.appendChild(row);
      });
      active = -1;
      input.removeAttribute('aria-activedescendant');
      box.style.left = input.offsetLeft + 'px';
      box.style.top = (input.offsetTop + input.offsetHeight + 2) + 'px';
      box.style.width = input.offsetWidth + 'px';
      box.classList.remove('hidden');
      box.scrollTop = 0;
      input.setAttribute('aria-expanded', 'true');
    };
    const pick = (symbol) => {
      input.value = symbol;
      close();
      input.dispatchEvent(new Event('input', { bubbles: true }));
      input.dispatchEvent(new Event('change', { bubbles: true }));
    };

    input.addEventListener('input', (ev) => { if (ev.isTrusted) open(); });
    input.addEventListener('click', () => { if (!isOpen()) open(); });
    input.addEventListener('keydown', (ev) => {
      if (ev.isComposing || !isOpen()) return;
      if (ev.key === 'ArrowDown') { ev.preventDefault(); mark(active + 1); }
      else if (ev.key === 'ArrowUp') { ev.preventDefault(); mark(active < 0 ? -1 : active - 1); }
      else if (ev.key === 'Enter' && active >= 0) { ev.preventDefault(); pick(box.children[active].dataset.symbol); }
      else if (ev.key === 'Escape') { ev.preventDefault(); ev.stopPropagation(); close(); }
      else if (ev.key === 'Enter' || ev.key === 'Tab') close();
    });
    // 누르는 순간 입력칸이 포커스를 잃으면 키보드가 닫히며 화면이 밀려 엉뚱한 곳이 눌린다 → 포커스 유지
    box.addEventListener('mousedown', (ev) => ev.preventDefault());
    // click 으로 고른다 — 손가락으로 목록을 밀어 올릴 때는 click 이 안 와서 잘못 고르지 않는다
    box.addEventListener('click', (ev) => {
      const row = ev.target.closest('button[data-symbol]');
      if (row) pick(row.dataset.symbol);
    });
    document.addEventListener('pointerdown', (ev) => {
      if (isOpen() && ev.target !== input && !box.contains(ev.target)) close();
    }, true);
  }

  if (typeof module !== 'undefined' && module.exports) { module.exports = { matchSymbols }; return; }
  const init = () => ['cm-symbol', 'cm-multi-add-input'].forEach((id) => attach(document.getElementById(id)));
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', init); else init();
})();
