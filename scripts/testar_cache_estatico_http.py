"""Integração HTTP do cache em banco temporário, sem acesso à Meta."""
if __name__ == "__main__":
    from suporte_testes import executar_arquivo
    raise SystemExit(executar_arquivo(__file__))

from html.parser import HTMLParser
import os
import unittest
from urllib.parse import urlsplit, parse_qs

from conasems.mensageria.static_cache import STATIC_FILES, VERSIONED, REVALIDATE, NO_STORE


class Assets(HTMLParser):
    def __init__(self, html):
        super().__init__()
        self.urls = []
        self.feed(html)

    def handle_starttag(self, tag, attrs):
        data = dict(attrs)
        url = data.get("src") or data.get("href") or ""
        if url.startswith("/admin/static/"):
            self.urls.append(url)


class Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.update(META_APP_SECRET="fixture-cache-secret",
                          META_WEBHOOK_VERIFY_TOKEN="fixture-cache-verify",
                          MENSAGERIA_ADMIN_ENABLED="true")
        from conasems.mensageria.webhooks import app
        cls.app = app
        cls.app.config["TESTING"] = True

    def setUp(self):
        self.client = self.app.test_client()

    def get(self, path, **kwargs):
        return self.client.get(path, base_url="https://localhost", **kwargs)

    def url(self, name):
        from flask import url_for
        with self.app.test_request_context(base_url="https://localhost"):
            return url_for("admin.static", filename=name)

    def test_login_assets_versioned_and_login_not_cached(self):
        response = self.get("/admin/login")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers["Cache-Control"], NO_STORE)
        assets = Assets(response.get_data(as_text=True)).urls
        self.assertTrue(assets)
        for url in assets:
            self.assertIn("v", parse_qs(urlsplit(url).query), url)
            self.assertEqual(self.get(url).headers["Cache-Control"], VERSIONED)

    def test_all_assets_and_security_headers(self):
        for name in STATIC_FILES:
            with self.subTest(name=name):
                url = self.url(name)
                r = self.get(url)
                self.assertEqual(r.status_code, 200)
                self.assertEqual(r.headers["Cache-Control"], VERSIONED)
                self.assertEqual(r.headers["X-Content-Type-Options"], "nosniff")
                self.assertEqual(r.headers["X-Frame-Options"], "DENY")
                self.assertIn("noindex", r.headers["X-Robots-Tag"])
                self.assertIn("Content-Security-Policy", r.headers)
                r.close()

    def test_conditional_get_and_head(self):
        url = self.url("images/favicon.png")
        r = self.get(url)
        etag = r.headers["ETag"]
        r.close()
        r = self.get(url, headers={"If-None-Match": etag})
        self.assertEqual(r.status_code, 304)
        self.assertEqual(r.headers["Cache-Control"], VERSIONED)
        self.assertEqual(r.data, b"")
        r = self.client.head(url, base_url="https://localhost")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.headers["Cache-Control"], VERSIONED)
        self.assertEqual(r.data, b"")

    def test_old_versions_unknown_files_and_dynamic_pages(self):
        plain = "/admin/static/images/favicon.png"
        self.assertEqual(self.get(plain).headers["Cache-Control"], REVALIDATE)
        self.assertEqual(self.get(plain+"?v=antigo").headers["Cache-Control"], NO_STORE)
        self.assertEqual(self.get(self.url("images/favicon.png")+"&v=duplicado").headers["Cache-Control"], NO_STORE)
        r = self.get("/admin/static/images/nao-existe.png")
        self.assertEqual(r.status_code, 404)
        self.assertEqual(r.headers["Cache-Control"], NO_STORE)
        for path in ("/admin/login", "/admin/contatos", "/admin/campanhas"):
            r = self.get(path)
            self.assertIn(r.status_code, (200, 302))
            self.assertEqual(r.headers["Cache-Control"], NO_STORE)

    def test_static_does_not_refresh_permanent_session(self):
        with self.client.session_transaction("/admin/login", base_url="https://localhost") as session:
            session.permanent = True
            session["fixture"] = "synthetic"
        for name in ("images/conasems-horizontal-negativo.png", "css/admin.css", "js/mobile-menu.js"):
            url = self.url(name)
            r = self.get(url)
            self.assertEqual(r.status_code, 200)
            self.assertEqual(r.headers["Cache-Control"], VERSIONED)
            self.assertNotIn("Set-Cookie", r.headers)
            self.assertNotIn("Cookie", r.vary)
            etag = r.headers["ETag"]
            r.close()
            r = self.get(url, headers={"If-None-Match": etag})
            self.assertEqual(r.status_code, 304)
            self.assertNotIn("Set-Cookie", r.headers)
            self.assertNotIn("Cookie", r.vary)
            r.close()
        r = self.get("/admin/login")
        self.assertEqual(r.headers["Cache-Control"], NO_STORE)
        self.assertIn("Set-Cookie", r.headers)
        self.assertIn("Cookie", r.vary)

    def test_session_change_or_explicit_cookie_variation_disables_cache(self):
        from flask import Flask, session
        from conasems.mensageria.admin.static_sessions import StaticAssetSessionInterface
        from flask import Blueprint, Response
        for modify in (False, True):
            app = Flask(__name__, static_folder=None)
            app.secret_key = "synthetic-secret"
            app.session_interface = StaticAssetSessionInterface()
            bp = Blueprint("admin", __name__)
            @bp.get("/static/<path:filename>", endpoint="static")
            def resource(filename):
                session.get("fixture")
                if modify:
                    session["fixture"] = "changed"
                return Response("fixture", headers={"Cache-Control": VERSIONED,
                                                    **({} if modify else {"Vary": "Cookie"})})
            app.register_blueprint(bp)
            client = app.test_client()
            r = client.get("/static/css/admin.css")
            self.assertEqual(r.headers["Cache-Control"], NO_STORE)
            self.assertIn("Cookie", r.vary)
            if modify:
                self.assertIn("Set-Cookie", r.headers)
