"""Orçamento de conjunto: consulta histórica e bloqueio de edição no HTTP."""
if __name__ == "__main__":
    from suporte_testes import executar_arquivo
    raise SystemExit(executar_arquivo(__file__))

import os
import re
import secrets
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from flask import Flask
from fixture_testes import criar_base, sessao_teste
from conasems.mensageria.storage import get_connection
from conasems.mensageria.admin import init_admin
from conasems.mensageria.services.admin_users import AdminUserService
from conasems.mensageria.services.finance import FinanceService
from conasems.mensageria.exceptions import MensageriaError


class Tests(unittest.TestCase):
    url = "/admin/campanhas/1/orcamento"
    origin = "https://localhost"

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        criar_base(Path(directory.name) / "test.db")
        os.environ.update(MENSAGERIA_ADMIN_ENABLED="true",
                          MENSAGERIA_ADMIN_SECRET_KEY=secrets.token_hex(48))
        app = Flask(__name__)
        init_admin(app)
        app.config.update(TESTING=True, SESSION_PROTECTION=None)
        self.client = app.test_client()
        self.app = app
        identity, token = sessao_teste(1, mfa=True)
        with self.client.session_transaction(base_url=self.origin) as session:
            session.update(_user_id=identity, admin_session_token=token, _fresh=True)
        self.finance = FinanceService()
        self.finance.create_rate("UTILITY", "0.035", "2020-01-01", "fixture", "fixture")
        self.finance.set_campaign_budget(1, "50", "fixture", "Autorização fictícia")

    def state(self, state):
        c = get_connection()
        try:
            c.execute("UPDATE campaigns SET status=? WHERE id=1", (state,))
            c.commit()
        finally:
            c.close()

    def get(self, client=None, url=None):
        return (client or self.client).get(url or self.url, base_url=self.origin)

    def csrf(self):
        r = self.get()
        self.assertEqual(r.status_code, 200)
        return re.search(r'name="csrf_token"\s+value="([^"]+)"', r.get_data(as_text=True)).group(1)

    def post(self, token):
        return self.client.post(self.url, base_url=self.origin,
            headers={"Referer": self.origin + self.url},
            data={"csrf_token": token, "amount": "60", "confirm": "yes", "reason": "Teste"})

    def budget_snapshot(self):
        c = get_connection()
        try:
            return (list(map(tuple, c.execute("SELECT * FROM financial_campaign_budgets"))),
                    list(map(tuple, c.execute("SELECT * FROM financial_audit"))))
        finally:
            c.close()

    def test_read_only_states(self):
        before = self.budget_snapshot()
        for status in ("completed", "cancelled", "running", "scheduled"):
            with self.subTest(status=status):
                self.state(status)
                with patch.object(FinanceService, "estimate", side_effect=AssertionError("estimativa histórica indevida")):
                    r = self.get()
                self.assertEqual(r.status_code, 200)
                html = r.get_data(as_text=True)
                self.assertIn("Consulta de orçamento", html)
                self.assertIn("50,00", html)
                self.assertNotIn('name="amount"', html)
                self.assertNotIn('name="confirm"', html)
        self.assertEqual(self.budget_snapshot(), before)

    def test_block_post_after_state_changes(self):
        token = self.csrf()
        before = self.budget_snapshot()
        self.state("completed")
        r = self.post(token)
        self.assertEqual(r.status_code, 409)
        self.assertIn("não pode ser alterado", r.get_data(as_text=True))
        self.assertEqual(self.budget_snapshot(), before)

    def test_existing_editing(self):
        token = self.csrf()
        r = self.post(token)
        self.assertEqual(r.status_code, 302)
        self.assertEqual(self.finance.list_budgets()["campaigns"][0]["limit_micros"], 60000000)

    def test_write_checks_locked_state(self):
        before = self.budget_snapshot()
        self.state("completed")
        with self.assertRaises(MensageriaError):
            self.finance.set_campaign_budget(1, "60", "fixture", "Teste", require_editable=True)
        self.assertEqual(self.budget_snapshot(), before)

    def test_permission_and_not_found(self):
        self.state("completed")
        self.assertEqual(self.get(self.app.test_client()).status_code, 302)
        viewer = AdminUserService().create(username="fixture.viewer", name="Consulta",
            password=secrets.token_hex(16), role="viewer")
        identity, token = sessao_teste(viewer["id"])
        client = self.app.test_client()
        with client.session_transaction(base_url=self.origin) as session:
            session.update(_user_id=identity, admin_session_token=token, _fresh=True)
        self.assertEqual(self.get(client).status_code, 403)
        self.assertEqual(self.get(url="/admin/campanhas/999999/orcamento").status_code, 404)
