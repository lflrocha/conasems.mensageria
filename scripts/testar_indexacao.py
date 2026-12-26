"""Política de rastreamento e regressões HTTP; sem rede ou dados reais."""

if __name__ == "__main__":
    from suporte_testes import executar_arquivo
    raise SystemExit(executar_arquivo(__file__))

import os
import unittest
from types import SimpleNamespace
from unittest.mock import Mock

from conasems.mensageria.indexing_policy import (
    indexing_headers,
    register_indexing,
    robots_txt,
    ROBOTS_TAG,
)


class PolicyTests(unittest.TestCase):
    def test_robots_blocks_all_paths_and_agents(self):
        body, status, headers = robots_txt()
        self.assertEqual(body, "User-agent: *\nDisallow: /\n")
        self.assertEqual(status, 200)
        self.assertEqual(headers["Content-Type"], "text/plain; charset=utf-8")
        self.assertEqual(headers["Cache-Control"], "public, max-age=300")

    def test_header_preserves_response(self):
        response = SimpleNamespace(
            headers={"X-Robots-Tag": "noindex, nofollow, noarchive",
                     "Content-Type": "application/json"},
            data=b'{"status":"ok"}',
            status_code=403,
        )
        self.assertIs(indexing_headers(response), response)
        self.assertEqual(response.headers["X-Robots-Tag"], ROBOTS_TAG)
        self.assertEqual(set(ROBOTS_TAG.split(", ")),
                         {"noindex", "nofollow", "nosnippet", "noarchive"})
        self.assertEqual(response.headers["Content-Type"], "application/json")
        self.assertEqual(response.data, b'{"status":"ok"}')
        self.assertEqual(response.status_code, 403)

    def test_registered_on_entire_app(self):
        app = Mock()
        register_indexing(app)
        app.get.assert_called_once_with("/robots.txt")
        app.get.return_value.assert_called_once_with(robots_txt)
        app.after_request.assert_called_once_with(indexing_headers)


class HttpTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.update(
            META_APP_SECRET="fixture-indexing-secret",
            META_WEBHOOK_VERIFY_TOKEN="fixture-indexing-verify",
            MENSAGERIA_ADMIN_ENABLED="true",
        )
        from conasems.mensageria import webhooks
        cls.app = webhooks.app
        cls.app.config["TESTING"] = True

    def test_robots_public_get_and_head(self):
        client = self.app.test_client()
        response = client.get("/robots.txt")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.mimetype, "text/plain")
        self.assertEqual(response.get_data(as_text=True),
                         "User-agent: *\nDisallow: /\n")
        self.assertEqual(response.headers["X-Robots-Tag"], ROBOTS_TAG)
        response = client.head("/robots.txt")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data, b"")
        self.assertEqual(response.headers["X-Robots-Tag"], ROBOTS_TAG)

    def test_public_and_error_responses_have_policy(self):
        client = self.app.test_client()
        for path, status in (("/", 200), ("/health", 200),
                             ("/nao-existe-indexacao", 404),
                             ("/webhook/whatsapp", 403)):
            with self.subTest(path=path):
                response = client.get(path)
                self.assertEqual(response.status_code, status)
                self.assertEqual(response.headers["X-Robots-Tag"], ROBOTS_TAG)
        self.assertEqual(client.get("/health").json, {"status": "ok"})

    def test_admin_login_has_policy(self):
        client = self.app.test_client()
        response = client.get("/admin/login", base_url="https://localhost")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers["X-Robots-Tag"], ROBOTS_TAG)
        response = client.post("/admin/login", data={"username": "fixture"},
                               base_url="https://localhost")
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.headers["X-Robots-Tag"], ROBOTS_TAG)

    def test_meta_verification_unchanged(self):
        client = self.app.test_client()
        response = client.get("/webhook/whatsapp", query_string={
            "hub.mode": "subscribe",
            "hub.verify_token": "fixture-indexing-verify",
            "hub.challenge": "123456",
        })
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_data(as_text=True), "123456")
        self.assertEqual(response.headers["X-Robots-Tag"], ROBOTS_TAG)
