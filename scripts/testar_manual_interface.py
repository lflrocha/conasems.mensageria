"""PDF aprovado, acesso por sessão e proteção contra publicação pública."""
if __name__ == "__main__":
    from suporte_testes import executar_arquivo
    raise SystemExit(executar_arquivo(__file__))

import hashlib
import os
import unittest
from pathlib import Path

from fixture_testes import sessao_teste

NAME = "Manual_Conasems_Mensageria_v1.2.pdf"
PATH = Path(__file__).resolve().parents[1] / "src/conasems/mensageria/admin" / NAME
SHA256 = "ee3ed298200091c900f772b187eabcc53de0d089e31cd09d7b088fe53e17d42a"


class Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.update(META_APP_SECRET="fixture-manual-secret",
                          META_WEBHOOK_VERIFY_TOKEN="fixture-manual-verify",
                          MENSAGERIA_ADMIN_ENABLED="true")
        from conasems.mensageria.webhooks import app
        from conasems.mensageria.services.admin_users import AdminUserService
        from conasems.mensageria.admin_schema import ADMIN_SCHEMA
        from conasems.mensageria.storage import get_connection

        conn = get_connection()
        try:
            conn.executescript(ADMIN_SCHEMA)
            conn.commit()
        finally:
            conn.close()

        app.config["TESTING"] = True
        app.config["SESSION_PROTECTION"] = None
        cls.app = app
        cls.accounts = {}
        for role in ("admin", "manager", "operator", "viewer"):
            user = AdminUserService().create(username="manual."+role, name="Conta teste",
                                             password="synthetic-password-1234", role=role)
            cls.accounts[role] = sessao_teste(user["id"], mfa=role!="viewer")

    def test_exact_pdf(self):
        data = PATH.read_bytes()
        self.assertTrue(data.startswith(b"%PDF-"))
        self.assertEqual(hashlib.sha256(data).hexdigest(), SHA256)

    def test_access_all_authenticated_roles(self):
        for role, (identity, token) in self.accounts.items():
            with self.subTest(role=role):
                client = self.app.test_client()
                with client.session_transaction("/admin/login", base_url="https://localhost") as s:
                    s.permanent = True
                    s["_user_id"] = identity
                    s["_fresh"] = True
                    s["admin_session_token"] = token
                r = client.get("/admin/manual", base_url="https://localhost")
                self.assertEqual(r.status_code, 200)
                self.assertEqual(r.mimetype, "application/pdf")
                self.assertIn("inline", r.headers["Content-Disposition"])
                self.assertIn(NAME, r.headers["Content-Disposition"])
                self.assertEqual(r.headers["Cache-Control"], "no-store")
                self.assertIn("noindex", r.headers["X-Robots-Tag"])
                self.assertEqual(hashlib.sha256(r.data).hexdigest(), SHA256)
                r.close()

    def test_anonymous_and_static_path(self):
        client = self.app.test_client()
        r = client.get("/admin/manual", base_url="https://localhost")
        self.assertEqual(r.status_code, 302)
        self.assertIn("/admin/login", r.location)
        self.assertEqual(r.headers["Cache-Control"], "no-store")
        r = client.get("/admin/static/"+NAME, base_url="https://localhost")
        self.assertEqual(r.status_code, 404)
