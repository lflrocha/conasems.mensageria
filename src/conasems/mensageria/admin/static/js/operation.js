(() => {
  const toggle = document.getElementById('operation-auto');
  const refresh = document.getElementById('operation-refresh');
  const countdown = document.getElementById('operation-countdown');
  if (!toggle || !refresh || !countdown) return;
  // Remove a marca após o carregamento para que cliques/reloads manuais contem.
  const current = new URL(location.href);
  if (current.searchParams.has('_auto_refresh')) {
    current.searchParams.delete('_auto_refresh');
    history.replaceState(history.state, '', current);
  }
  const autoRefresh = () => {
    const url = new URL(location.href);
    url.searchParams.set('_auto_refresh', '1');
    location.replace(url);
  };
  const key = 'mensageria.operation.auto';
  try { toggle.checked = sessionStorage.getItem(key) !== 'off'; } catch (_) {}
  let seconds = 30;
  const show = () => { countdown.textContent = toggle.checked ? `Próxima atualização em ${seconds}s.` : 'Atualização automática desativada.'; };
  toggle.addEventListener('change', () => {
    try { sessionStorage.setItem(key, toggle.checked ? 'on' : 'off'); } catch (_) {}
    seconds = 30; show();
  });
  refresh.addEventListener('click', () => location.reload());
  setInterval(() => {
    if (toggle.checked && !document.hidden) {
      seconds -= 1;
      if (seconds <= 0) { autoRefresh(); return; }
    }
    show();
  }, 1000);
  show();
})();
