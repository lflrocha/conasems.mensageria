"""Contrato de renderização do menu responsivo, sem dados reais."""
if __name__ == "__main__":
    from suporte_testes import executar_arquivo
    raise SystemExit(executar_arquivo(__file__))

from html.parser import HTMLParser
from pathlib import Path
from types import SimpleNamespace
import unittest

from jinja2 import Environment, FileSystemLoader, StrictUndefined

ROOT = Path(__file__).resolve().parents[1] / "src/conasems/mensageria/admin"


class Tags(HTMLParser):
    def __init__(self, html):
        super().__init__()
        self.tags = []
        self.feed(html)

    def handle_starttag(self, tag, attrs):
        self.tags.append((tag, dict(attrs)))


class Tests(unittest.TestCase):
    def render(self, allowed, role="admin", endpoint="admin.dashboard"):
        env = Environment(loader=FileSystemLoader(ROOT/"templates"), undefined=StrictUndefined,
                          autoescape=True)
        return Tags(env.get_template("base.html").render(
            url_for=lambda endpoint, **kw: "/" + kw.get("filename", endpoint),
            csrf_token=lambda: "fixture", get_flashed_messages=lambda **kw: [],
            current_user=SimpleNamespace(role=role, name="Conta teste"),
            role_labels={role: "Perfil teste"}, request=SimpleNamespace(endpoint=endpoint),
            has_permission=lambda user, permission: permission in allowed))

    def test_button_and_single_navigation(self):
        tags = self.render({"dashboard.view"}).tags
        buttons = [a for t,a in tags if t=="button" and a.get("id")=="sidebar-menu-toggle"]
        self.assertEqual(len(buttons),1)
        self.assertEqual(buttons[0]["type"],"button")
        self.assertEqual(buttons[0]["aria-controls"],"admin-navigation")
        self.assertEqual(buttons[0]["aria-expanded"],"false")
        self.assertIn("hidden",buttons[0])
        navs=[a for t,a in tags if t=="nav" and a.get("id")=="admin-navigation"]
        self.assertEqual(len(navs),1)
        self.assertNotIn("hidden",navs[0])  # fallback sem JS
        self.assertIn(("main", {"class":"content","id":"main-content","tabindex":"-1"}),tags)

    def test_permissions_and_current_page(self):
        tags=self.render({"messages.view","account.password"},role="operator",endpoint="admin.inbox").tags
        links=[a for t,a in tags if t=="a" and "nav-item" in a.get("class","")]
        self.assertEqual({a["href"] for a in links},{"/admin.inbox","/admin.account_security","/admin.user_manual"})
        self.assertEqual([a["href"] for a in links if a.get("aria-current")=="page"],["/admin.inbox"])
        self.assertEqual(len([a for t,a in tags if t=="span" and "data-inbox-count-url" in a]),1)

    def test_static_assets_without_inline_script(self):
        tags=self.render({"dashboard.view"}).tags
        scripts=[a for t,a in tags if t=="script"]
        self.assertEqual(len([a for a in scripts if a.get("src")=="/js/mobile-menu.js" and "defer" in a]),1)
        self.assertTrue(all(a.get("src") for a in scripts))
        self.assertTrue(any(t=="link" and a.get("href")=="/css/mobile-menu.css" for t,a in tags))
        self.assertTrue(all(not k.startswith("on") for t,a in tags for k in a))
        for filename in ("css/mobile-menu.css", "js/mobile-menu.js"):
            self.assertTrue((ROOT/"static"/filename).is_file())

    def test_manual_and_logo(self):
        for role in ("admin", "manager", "operator", "viewer"):
            tags = self.render({"account.password"}, role=role).tags
            manual = [a for t,a in tags if t=="a" and a.get("href")=="/admin.user_manual"]
            self.assertEqual(len(manual), 1)
            self.assertEqual(manual[0]["target"], "_blank")
            self.assertIn("noopener", manual[0]["rel"].split())
            logo = [a for t,a in tags if t=="img" and a.get("class")=="brand-logo"][0]
            self.assertEqual((logo["width"],logo["height"]), ("2048","270"))
        self.assertFalse(any(a.get("href")=="/admin.user_manual"
                             for t,a in self.render(set()).tags if t=="a"))
        env = Environment(loader=FileSystemLoader(ROOT/"templates"), undefined=StrictUndefined,
                          autoescape=True)
        template = env.from_string('{% extends "auth/login.html" %}'
                                   '{% block login_form %}Teste{% endblock %}')
        tags = Tags(template.render(url_for=lambda endpoint, **kw: "/" + kw.get("filename", endpoint))).tags
        logo = [a for t,a in tags if t=="img" and a.get("class")=="brand-logo"][0]
        self.assertEqual((logo["width"],logo["height"]), ("2048","270"))
        self.assertIn("aspect-ratio: 2048 / 270", (ROOT/"static/css/admin.css").read_text())
