(() => {
  'use strict';
  const badge = document.querySelector('[data-inbox-count-url]');
  const page = document.querySelector('[data-inbox-page]');
  let busy = false;
  const format = n => Number(n).toLocaleString('pt-BR');
  const initialScroll = () => {
    const thread = document.querySelector('.inbox-thread');
    if (thread) thread.scrollTop = thread.scrollHeight;
  };
  initialScroll();
  async function tick() {
    if (busy || document.hidden) return;
    busy = true;
    try {
      if (badge) {
        const res = await fetch(badge.dataset.inboxCountUrl, {credentials:'same-origin',cache:'no-store',headers:{'X-Mensageria-Background':'1'}});
        if (res.redirected && new URL(res.url).pathname === '/admin/login') { location.assign('/admin/login'); return; }
        if (res.ok && res.headers.get('content-type')?.includes('application/json')) {
          const data = await res.json();
          badge.hidden = !data.pending;
          badge.textContent = format(data.pending);
          badge.setAttribute('aria-label', format(data.pending) + ' atendimentos pendentes');
        }
      }
      const active = document.activeElement;
      if (!page || (active && page.contains(active) && active.matches('input, button, a, select, textarea'))) return;
      const res = await fetch(location.href, {credentials:'same-origin',cache:'no-store',headers:{'X-Mensageria-Background':'1'}});
      if (res.redirected && new URL(res.url).pathname === '/admin/login') { location.assign('/admin/login'); return; }
      if (!res.ok || res.redirected) return;
      const doc = new DOMParser().parseFromString(await res.text(),'text/html');
      const ids = ['inbox-summary','inbox-list-data'];
      if (Number(new URLSearchParams(location.search).get('thread_page') || 1) <= 1) ids.push('inbox-thread-data');
      for (const id of ids) {
        const old = document.getElementById(id), fresh = doc.getElementById(id);
        if (!old || !fresh || old.innerHTML === fresh.innerHTML) continue;
        // Não troca a região enquanto um controle nela está em uso.
        if (old.contains(document.activeElement)) continue;
        if (id==='inbox-thread-data' && old.querySelector('[data-reply-form] textarea')?.value) continue;
        const view = old.querySelector('.inbox-thread,.inbox-contacts');
        const scroll = view?.scrollTop || 0;
        const bottom = view && (view.scrollHeight - view.scrollTop - view.clientHeight < 40);
        old.replaceChildren(...Array.from(fresh.childNodes));
        const updated = old.querySelector('.inbox-thread,.inbox-contacts');
        if (updated) updated.scrollTop = bottom && id==='inbox-thread-data' ? updated.scrollHeight : scroll;
      }
    } catch (_) {
      // Mantém o último estado em caso de falha de rede; tenta novamente.
    } finally { busy = false; }
  }
  document.addEventListener('click', event => {
    const button = event.target.closest('[data-quick-insert]');
    if (!button) return;
    const form = button.closest('[data-reply-form]');
    const picker = form?.querySelector('[data-quick-reply]');
    const draft = form?.querySelector('textarea[name="body"]');
    const body = picker?.selectedOptions[0]?.dataset.body;
    if (!body || !draft) return;
    const next = draft.value ? draft.value + '\n\n' + body : body;
    if (next.length > draft.maxLength) {
      window.alert('O texto excederia o limite de 4.096 caracteres. Edite a resposta antes de inserir.');
      return;
    }
    draft.value = next;
    picker.value = '';
    draft.focus();
    draft.setSelectionRange(next.length,next.length);
  });
  document.addEventListener('submit', event => {
    const form = event.target;
    if (form.matches('[data-workflow-form]')) {
      const draft = document.querySelector('[data-reply-form] textarea');
      if (draft?.value.trim() && !window.confirm('A ação atualizará a conversa e descartará a resposta ainda não enviada. Continuar?')) {
        event.preventDefault();
      }
      return;
    }
    if (!form.matches('[data-reply-form]')) return;
    if (form.dataset.submitting) { event.preventDefault(); return; }
    form.dataset.submitting = 'true';
    const button = form.querySelector('button[type="submit"]');
    if (button) { button.disabled = true; button.textContent = 'Enviando…'; }
  });
  window.addEventListener('pageshow', () => {
    const form = document.querySelector('[data-reply-form]');
    if (form) {
      delete form.dataset.submitting;
      const button = form.querySelector('button[type="submit"]');
      if (button) { button.disabled=false; button.textContent='Enviar resposta'; }
    }
  });
  tick();
  setInterval(tick,15000);
})();
