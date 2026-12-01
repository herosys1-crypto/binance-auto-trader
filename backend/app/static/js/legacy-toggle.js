/**
 * 🙈 Fix 499 (2026-12-01 사장님 「기존로직을 삭제보다는 감출수 있게 해줘 기본 감춰주고」)
 * 기존 로직 카드(data-legacy)는 기본 감춤. 서버 스위치 legacy_logic_visible 하나로 화면 카드와 기존 잡 실행을 같이 켜고 끈다.
 * GET /auto-control/legacy · 바꾸기 PATCH /auto-control/settings {changes:{legacy_logic_visible:"1"|"0"}}
 */
(function () {
  function paint(visible) {
    document.body.classList.toggle('legacy-on', !!visible);
    const st = document.getElementById('legacy-toggle-state');
    const bt = document.getElementById('legacy-toggle-btn');
    if (st) st.textContent = visible ? '기존 로직: 보임·실행 중' : '기존 로직: 감춤 (실행 안 함)';
    if (bt) bt.textContent = visible ? '감추기' : '보이기';
  }
  let cur = false;
  async function load() {
    try {
      const r = await api('/auto-control/legacy');
      cur = !!(r && r.visible);
    } catch (e) {
      cur = false;                       // 읽기 실패 = 감춤 (기본)
    }
    paint(cur);
  }
  let busy = false;
  async function toggle() {
    if (busy) return;                    // 요청 중 연속 클릭 막기 (GPT 감사)
    const next = !cur;
    const msg = next
      ? '기존 자동 로직을 다시 보이고 실행합니다 (스케줄러에는 1분 안에 적용). 계속할까요?'
      : '기존 자동 로직을 감추고 실행을 멈춥니다 (지우지 않음 · 스케줄러에는 1분 안에 적용). 계속할까요?';
    if (!window.confirm(msg)) return;
    busy = true;
    const bt = document.getElementById('legacy-toggle-btn');
    if (bt) bt.disabled = true;
    try {
      await api('/auto-control/settings', { method: 'PATCH', body: JSON.stringify({ changes: { legacy_logic_visible: next ? '1' : '0' } }) });
      cur = next;
      paint(cur);
      // 스케줄러는 설정을 60초 캐시한다 — 그동안은 「적용 대기」로 보이고 65초 뒤 다시 읽어 확정한다
      const st = document.getElementById('legacy-toggle-state');
      if (st) st.textContent += ' · 스케줄러 적용 대기(1분 안)';
      setTimeout(load, 65000);
    } catch (e) {
      alert('바꾸기 실패: ' + (e && e.message ? e.message : e));
      await load();                      // 실패하면 서버 값으로 다시 맞춘다
    } finally {
      busy = false;
      if (bt) bt.disabled = false;
    }
  }
  if (typeof window !== 'undefined') {
    document.addEventListener('DOMContentLoaded', () => {
      const bt = document.getElementById('legacy-toggle-btn');
      if (bt) bt.addEventListener('click', toggle);
      paint(false);
      setTimeout(load, 1500);
    });
  }
})();
