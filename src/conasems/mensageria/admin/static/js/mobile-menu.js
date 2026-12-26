/* Menu acessível por toque e teclado, sem alterar permissões ou rotas. */
(() => {
    "use strict";
    const toggle = document.getElementById("sidebar-menu-toggle");
    const navigation = document.getElementById("admin-navigation");
    if (!toggle || !navigation || !window.matchMedia) return;

    const sidebar = toggle.closest(".sidebar");
    if (!sidebar) return;
    const mobile = window.matchMedia("(max-width: 900px)");

    function setOpen(open) {
        navigation.hidden = !open;
        toggle.setAttribute("aria-expanded", String(open));
        toggle.setAttribute("aria-label", open ? "Fechar menu principal" : "Abrir menu principal");
    }

    function syncLayout() {
        const focused = document.activeElement;
        if (mobile.matches) {
            toggle.hidden = false;
            if (navigation.contains(focused)) toggle.focus();
            setOpen(false);
        } else {
            setOpen(true);
            if (focused === toggle) {
                const target = navigation.querySelector('[aria-current="page"]') ||
                    navigation.querySelector("a[href]") ||
                    sidebar.querySelector(".sidebar-brand a");
                if (target) target.focus();
            }
            toggle.hidden = true;
        }
    }

    toggle.addEventListener("click", () => {
        if (mobile.matches) setOpen(navigation.hidden);
    });

    sidebar.addEventListener("keydown", event => {
        if (event.key === "Escape" && mobile.matches && !navigation.hidden) {
            event.preventDefault();
            toggle.focus();
            setOpen(false);
        }
    });

    if (mobile.addEventListener) mobile.addEventListener("change", syncLayout);
    else mobile.addListener(syncLayout);

    // Restaura o estado inicial ao retornar pelo histórico do navegador.
    window.addEventListener("pageshow", event => {
        if (event.persisted) syncLayout();
    });

    sidebar.setAttribute("data-menu-enhanced", "");
    syncLayout();
})();
