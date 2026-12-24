"""Testes isolados: não acessam o banco de produção nem enviam mensagens."""

# Entrada padronizada: instala as proteções antes de importar a aplicação.
if __name__ == "__main__":
    from suporte_testes import executar_arquivo
    raise SystemExit(executar_arquivo(__file__))

import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from conasems.mensageria.financial_schema import FINANCIAL_SCHEMA
from conasems.mensageria.services import rate_sources as service
from conasems.mensageria.exceptions import MensageriaError


class Tests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.path = Path(self.directory.name) / "isolado.sqlite"
        self.addCleanup(patch.stopall)
        patch.object(service, "get_connection", self.connect).start()
        conn = self.connect()
        conn.executescript("""
            CREATE TABLE campaigns(id INTEGER PRIMARY KEY);
            CREATE TABLE campaign_recipients(id INTEGER PRIMARY KEY);
            CREATE TABLE messages(id INTEGER PRIMARY KEY);
            CREATE TABLE message_status(id INTEGER PRIMARY KEY);
            INSERT INTO campaigns VALUES(1);
            INSERT INTO campaign_recipients VALUES(1);
            INSERT INTO messages VALUES(1);
        """ + FINANCIAL_SCHEMA)
        conn.execute("""INSERT INTO financial_rates
            (id,category,country,currency,amount_micros,effective_from,source,created_by,created_at)
            VALUES(1,'UTILITY','BR','BRL',35000,'2026-12-16','Fonte anterior','admin','2026-12-16')""")
        conn.execute("""INSERT INTO financial_monthly_budgets
            (month,currency,limit_micros,approved_by,reason,created_at,updated_at)
            VALUES('2026-12','BRL',400000000,'admin','Teste','2026-12-16','2026-12-16')""")
        conn.execute("""INSERT INTO financial_ledger
            (campaign_id,recipient_id,message_id,rate_id,category,accounting_month,
             estimated_micros,confirmed_micros,status,reserved_at,updated_at)
            VALUES(1,1,1,1,'UTILITY','2026-12',35000,35000,'confirmed','2026-12-16','2026-12-16')""")
        conn.commit()
        conn.close()
        self.token = service.source_token("Fonte anterior")

    def connect(self):
        conn = sqlite3.connect(self.path)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys=ON")
        return conn

    def rows(self, table):
        conn = self.connect()
        try:
            return [dict(row) for row in conn.execute("SELECT * FROM " + table)]
        finally:
            conn.close()

    def change(self, source="https://example.com/tarifas", token=None, reason="Corrigir referência"):
        return service.correct_source(1, source, self.token if token is None else token, "admin", reason)

    def test_only_source_changes_and_audit(self):
        before = self.rows("financial_rates")[0]
        budget = self.rows("financial_monthly_budgets")
        ledger = self.rows("financial_ledger")
        self.assertTrue(self.change())
        after = self.rows("financial_rates")[0]
        self.assertEqual(after.pop("source"), "https://example.com/tarifas")
        before.pop("source")
        self.assertEqual(before, after)
        self.assertEqual(budget, self.rows("financial_monthly_budgets"))
        self.assertEqual(ledger, self.rows("financial_ledger"))
        audit, = self.rows("financial_audit")
        self.assertEqual(audit["action"], "correct_rate_source")
        self.assertEqual(audit["entity_type"], "rate")
        self.assertEqual(audit["entity_id"], 1)
        self.assertEqual(json.loads(audit["previous_value"]), {"source": "Fonte anterior"})
        self.assertEqual(json.loads(audit["new_value"]), {"source": "https://example.com/tarifas"})
        self.assertEqual(audit["operator"], "admin")
        self.assertEqual(audit["reason"], "Corrigir referência")
        self.assertTrue(audit["created_at"])

    def test_invalid_or_noop(self):
        for source, reason in [("", "ok"), ("a"*1001, "ok"), ("a\nb", "ok"),
                               ("nova", ""), ("nova", "a"*501)]:
            with self.assertRaises(MensageriaError):
                self.change(source, reason=reason)
        self.assertFalse(self.change("Fonte anterior"))
        self.assertEqual(self.rows("financial_audit"), [])
        self.assertEqual(self.rows("financial_rates")[0]["source"], "Fonte anterior")

    def test_conflict(self):
        self.change("Outra fonte")
        with self.assertRaises(service.RateSourceConflict):
            self.change("Tentativa antiga")
        self.assertEqual(self.rows("financial_rates")[0]["source"], "Outra fonte")
        self.assertEqual(len(self.rows("financial_audit")), 1)

    def test_audit_rollback(self):
        with patch.object(service.FinanceService, "audit", side_effect=sqlite3.IntegrityError("teste")):
            with self.assertRaises(sqlite3.IntegrityError):
                self.change()
        self.assertEqual(self.rows("financial_rates")[0]["source"], "Fonte anterior")
        self.assertEqual(self.rows("financial_audit"), [])

    def test_get_and_missing(self):
        result = service.get_source_rate(1)
        self.assertEqual(result["source_token"], self.token)
        self.assertEqual(result["amount"], "0.035000")
        self.assertIsNone(service.get_source_rate(999))
        with self.assertRaises(MensageriaError):
            service.correct_source(999, "Fonte", self.token, "admin", "Motivo")


