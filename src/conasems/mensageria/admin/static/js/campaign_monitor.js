(() => {
  const toggle = document.getElementById('monitor-auto');
  const refresh = document.getElementById('monitor-refresh');
  const countdown = document.getElementById('monitor-countdown');
  if (!toggle || !refresh || !countdown) return;
  const key = 'mensageria.monitor.auto';
  try { toggle.checked = sessionStorage.getItem(key) !== 'off'; } catch (_) {}
  let seconds = 15;
  const show = () => { countdown.textContent = toggle.checked ? `Próxima atualização em ${seconds}s.` : 'Atualização automática desativada.'; };
  toggle.addEventListener('change', () => {
    try { sessionStorage.setItem(key, toggle.checked ? 'on' : 'off'); } catch (_) {}
    seconds = 15; show();
  });
  refresh.addEventListener('click', () => location.reload());
  setInterval(() => {
    if (toggle.checked && !document.hidden) {
      seconds -= 1;
      if (seconds <= 0) { location.reload(); return; }
    }
    show();
  }, 1000);
  show();
})();
