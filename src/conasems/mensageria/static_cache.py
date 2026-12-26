"""Cache privado, versionado e restrito aos recursos estáticos da interface."""

from hashlib import sha256
from pathlib import Path

STATIC_FILES = frozenset({
    "css/admin.css",
    "css/campaign-analytics.css",
    "css/campaign-budget.css",
    "css/inbox.css",
    "css/mobile-menu.css",
    "css/responsive.css",
    "images/conasems-horizontal-colorido.png",
    "images/conasems-horizontal-negativo.png",
    "images/favicon.png",
    "js/campaign_monitor.js",
    "js/dashboard_monitor.js",
    "js/inbox.js",
    "js/mobile-menu.js",
    "js/operation.js",
})

NO_STORE = "no-store"
REVALIDATE = "private, no-cache"
VERSIONED = "private, max-age=604800, immutable"  # Sete dias, apenas no navegador.


def asset_version(static_root, filename):
    """Não divulga hashes de arquivos fora da lista explícita."""
    if not isinstance(filename, str) or filename not in STATIC_FILES:
        return None
    try:
        root = Path(static_root).resolve(strict=True)
        path = root / filename
        # Não seguir links simbólicos abaixo da raiz dos arquivos estáticos.
        if path.resolve(strict=True) != path or not path.is_file():
            return None
        return sha256(path.read_bytes()).hexdigest()[:24]
    except (OSError, RuntimeError):
        return None


def static_url_defaults(static_root, endpoint, values):
    if endpoint != "admin.static" or values.get("v") is not None:
        return
    version = asset_version(static_root, values.get("filename"))
    if version:
        values["v"] = version


def response_cache_control(static_root, *, endpoint, filename, method, status, args):
    """Mantém no-store para dados, erros, métodos e versões não reconhecidas."""
    if endpoint != "admin.static" or method not in ("GET", "HEAD"):
        return NO_STORE
    if status not in (200, 304):
        return NO_STORE
    version = asset_version(static_root, filename)
    if version is None:
        return NO_STORE
    if not args:
        return REVALIDATE
    if set(args) == {"v"} and args.getlist("v") == [version]:
        return VERSIONED
    return NO_STORE
