(() => {
    const panel = document.getElementById('dashboard-dispatcher-panel');
    if (!panel) return;
    let busy = false;
    async function refresh() {
        if (busy || document.hidden || panel.contains(document.activeElement)) return;
        busy = true;
        try {
            const res = await fetch(location.href, {credentials:'same-origin',cache:'no-store',headers:{'X-Mensageria-Background':'1'}});
            if (res.redirected && new URL(res.url).pathname === '/admin/login') { location.assign('/admin/login'); return; }
      if (!res.ok || res.redirected) return;
            const next = new DOMParser().parseFromString(await res.text(),'text/html')
                .getElementById('dashboard-dispatcher-panel');
            if (next) panel.replaceChildren(...Array.from(next.childNodes));
        } catch (_) {
            const status = panel.querySelector('[data-monitor-refresh]');
            if (status) status.textContent = 'Atualização indisponível; exibindo último resultado.';
        } finally { busy = false; }
    }
    setInterval(refresh,30000);
})();
