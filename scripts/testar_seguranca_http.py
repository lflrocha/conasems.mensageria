"""Regressões HTTP da versão 1.1; usa banco temporário e não consulta a Meta."""
if __name__ == "__main__":
    from suporte_testes import executar_arquivo
    raise SystemExit(executar_arquivo(__file__))

import hashlib
import hmac
import json
import os
import unittest
from unittest.mock import patch
from types import SimpleNamespace

from conasems.mensageria.request_security import (
    DEFAULT_BODY_LIMIT, LOGIN_BODY_LIMIT, UPLOAD_BODY_LIMIT, valid_webhook_signature,
)


def signature(secret, body):
    return "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()


class SignatureTests(unittest.TestCase):
    def test_signature(self):
        payload = b'{"object":"whatsapp_business_account"}'
        key = "fixture-secret"
        correct = signature(key, payload)
        self.assertTrue(valid_webhook_signature(key, payload, correct))
        self.assertFalse(valid_webhook_signature(key, payload + b" ", correct))
        for invalid in (None, "", "a" * 71, "é" * 71, correct[:-1], correct.encode()):
            with self.subTest(invalid_type=type(invalid).__name__):
                self.assertFalse(valid_webhook_signature(key, payload, invalid))


class HttpTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.update(
            META_APP_SECRET="fixture-webhook-secret",
            META_WEBHOOK_VERIFY_TOKEN="fixture-verify-token",
            MENSAGERIA_ADMIN_ENABLED="true",
        )
        from conasems.mensageria import webhooks
        cls.app = webhooks.app
        cls.app.config["TESTING"] = True
        cls.secret = webhooks.APP_SECRET

    def post(self, body, sig=None):
        return self.app.test_client().post(
            "/webhook/whatsapp", data=body, content_type="application/json",
            headers={"X-Hub-Signature-256": sig if sig is not None else signature(self.secret, body)},
        )

    def test_webhook_limit_not_overridden_by_admin(self):
        self.assertEqual(self.app.config["MAX_CONTENT_LENGTH"], DEFAULT_BODY_LIMIT)
        body = b" " * (DEFAULT_BODY_LIMIT + 1)
        self.assertEqual(self.post(body).status_code, 413)
        # Simula WSGI com transporte delimitado sem Content-Length.
        from werkzeug.test import EnvironBuilder
        from io import BytesIO
        env = EnvironBuilder(path="/webhook/whatsapp", method="POST",
            content_type="application/json",
            headers={"X-Hub-Signature-256": signature(self.secret, body)}).get_environ()
        env.pop("CONTENT_LENGTH", None)
        env["wsgi.input"] = BytesIO(body)
        env["wsgi.input_terminated"] = True
        # Werkzeug pode rejeitar a leitura ou limitar o stream, invalidando o HMAC.
        self.assertIn(self.app.test_client().open(env).status_code, (403, 413))

    def test_webhook_signature_and_deduplication(self):
        from conasems.mensageria.storage import get_connection
        body = json.dumps({"object":"whatsapp_business_account", "entry":[]}).encode()
        self.assertEqual(self.post(body, "sha256=" + "0" * 64).status_code, 403)
        self.assertEqual(self.post(b"not json").status_code, 400)
        self.assertEqual(self.post(b'{"object":"other"}').status_code, 400)
        self.assertEqual(self.post(body).status_code, 200)
        self.assertEqual(self.post(body).status_code, 200)
        conn = get_connection()
        try:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM webhook_events").fetchone()[0], 1)
        finally:
            conn.close()

    def test_deep_json_is_rejected(self):
        body = b'{"nested":' + b'[' * 5000 + b'0' + b']' * 5000 + b'}'
        self.assertEqual(self.post(body).status_code, 400)

    def test_login_limit_before_csrf(self):
        self.assertEqual(self.app.test_client().post(
            "/admin/login", data={"username":"x" * (LOGIN_BODY_LIMIT + 1)},
            base_url="https://localhost").status_code, 413)
        self.assertEqual(self.app.test_client().post(
            "/admin/login", data={"username":"fixture"},
            base_url="https://localhost").status_code, 400)

    def test_upload_limits_by_permission(self):
        from flask import request
        from conasems.mensageria import admin
        paths = (
            "/admin/campanhas/1/importar",
            "/admin/contatos/qualidade",
            "/admin/contatos/qualidade/exportar",
            "/admin/campanhas/1/importar/confirmar",
        )
        for role, auth in (("admin", True), ("viewer", True), ("admin", False)):
            for idx, path in enumerate(paths):
                expected = UPLOAD_BODY_LIMIT if auth and role == "admin" and idx < 2 else DEFAULT_BODY_LIMIT
                with self.subTest(role=role, authenticated=auth, path=path):
                    user = SimpleNamespace(is_authenticated=auth, is_active=auth, role=role)
                    with self.app.test_request_context(path, method="POST"), patch.object(
                        admin, "current_user", user
                    ), patch.object(admin.csrf, "protect") as protect:
                        self.app.preprocess_request()
                        self.assertEqual(request.max_content_length, expected)
                        protect.assert_called_once()

    def test_health_and_login(self):
        c = self.app.test_client()
        self.assertEqual(c.get("/health").json, {"status":"ok"})
        self.assertEqual(c.get("/admin/login", base_url="https://localhost").status_code, 200)
