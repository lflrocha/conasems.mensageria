"""Contratos de CSS e templates; a validação visual depende de navegador."""
if __name__ == "__main__":
    from suporte_testes import executar_arquivo
    raise SystemExit(executar_arquivo(__file__))

from pathlib import Path
from html.parser import HTMLParser
import unittest

from jinja2 import Environment, FileSystemLoader, StrictUndefined
import testar_menu_mobile

ROOT = Path(__file__).resolve().parents[1] / "src/conasems/mensageria/admin"


class Links(HTMLParser):
    def __init__(self, html):
        super().__init__()
        self.styles = []
        self.viewport = []
        self.feed(html)

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "link" and a.get("rel") == "stylesheet":
            self.styles.append(a["href"])
        if tag == "meta" and a.get("name") == "viewport":
            self.viewport.append(a.get("content", ""))


class Tests(unittest.TestCase):
    def test_admin_loads_responsive_styles_last(self):
        tags = testar_menu_mobile.Tests().render({"dashboard.view"}).tags
        styles = [a["href"] for t, a in tags if t == "link"
                  and a.get("rel") == "stylesheet"]
        self.assertEqual(styles[-1], "/css/responsive.css")
        self.assertEqual(styles.count("/css/responsive.css"), 1)
        self.assertIn("/css/mobile-menu.css", styles)
        self.assertTrue((ROOT / "static/css/responsive.css").is_file())

    def test_authentication_layout(self):
        env = Environment(loader=FileSystemLoader(ROOT / "templates"),
                          undefined=StrictUndefined, autoescape=True)
        # A mesma estrutura externa é herdada por MFA e recuperação de senha.
        t = env.from_string('{% extends "auth/login.html" %}'
                            '{% block login_form %}Teste{% endblock %}')
        tags = Links(t.render(url_for=lambda endpoint, **kw: "/" + kw.get("filename", endpoint)))
        self.assertEqual(tags.styles[-1], "/css/responsive.css")
        self.assertEqual(tags.styles.count("/css/responsive.css"), 1)
        self.assertEqual(len(tags.viewport), 1)
        self.assertIn("width=device-width", tags.viewport[0])
        for name in ("mfa.html", "mfa_recovery.html", "password_reset_request.html",
                     "password_reset_confirm.html"):
            self.assertIn('extends "auth/login.html"', (ROOT / "templates/auth" / name).read_text())

    def test_layout_contracts(self):
        css = (ROOT / "static/css/responsive.css").read_text()
        for breakpoint in (1150, 900, 600, 420):
            self.assertIn(f"@media (max-width: {breakpoint}px)", css)
        self.assertIn(".inbox-layout { grid-template-columns: minmax(0, 1fr)", css)
        self.assertIn(".table-responsive { min-width: 0; max-width: 100%; overflow-x: auto; }", css)
        self.assertIn("font-size: 16px", css)
        # Não mascarar tabelas ou a página cortando a rolagem do documento.
        self.assertNotIn("overflow-x: hidden", css)
        self.assertNotIn("display: none", css.split(".wizard-step:not(:last-child)::after")[0])
