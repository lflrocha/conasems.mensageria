"""Regressão do agendamento administrativo. SQLite isolado; nenhuma chamada à Meta."""

# Entrada padronizada: instala as proteções antes de importar a aplicação.
if __name__ == "__main__":
    from suporte_testes import executar_arquivo
    raise SystemExit(executar_arquivo(__file__))

import sqlite3
import unittest
from unittest.mock import patch, MagicMock
from conasems.mensageria.services import queue as mod
from conasems.mensageria.exceptions import MensageriaError

class Tests(unittest.TestCase):
    def setUp(self):
        self.c=sqlite3.connect(":memory:")
        self.c.row_factory=sqlite3.Row
        self.c.executescript("""
            CREATE TABLE campaigns(id INTEGER PRIMARY KEY,status TEXT,template_fingerprint TEXT,validation_report TEXT,scheduled_at TEXT,updated_at TEXT);
            CREATE TABLE contacts(id INTEGER PRIMARY KEY,name TEXT,phone TEXT,wa_id TEXT,opt_in INTEGER);
            CREATE TABLE campaign_recipients(id INTEGER PRIMARY KEY,campaign_id INTEGER,contact_id INTEGER,status TEXT,parameters TEXT,attempts INTEGER,message_id INTEGER,next_attempt_at TEXT,updated_at TEXT);
            CREATE TABLE campaign_audit(campaign_id INTEGER,action TEXT,previous_status TEXT,new_status TEXT,operator TEXT,reason TEXT,details TEXT,created_at TEXT);
            INSERT INTO campaigns VALUES(1,'ready','fp','{"valid":true,"total":1,"ineligible":0}',NULL,NULL);
            INSERT INTO contacts VALUES(1,'Teste','5561998765432','5561998765432',1);
            INSERT INTO campaign_recipients VALUES(1,1,1,'pending','[]',0,NULL,NULL,NULL);
        """)
        proxy=MagicMock(wraps=self.c)
        proxy.close.return_value=None
        patchers=[
            patch.object(mod,"get_connection",return_value=proxy),
            patch.object(mod.CampaignValidationService,"_get_live_template",return_value={"status":"APPROVED","category":"UTILITY","components":[{"type":"BODY","text":"Teste"}]}),
            patch.object(mod.CampaignValidationService,"_fingerprint",return_value="fp"),
            patch.object(mod.RecipientService,"eligibility",return_value=(True,None)),
            patch.object(mod,"assert_set_open"),
            patch.object(mod,"retry_allowed",return_value=True),
            patch.object(mod,"assert_finance",return_value={"estimated_micros":35000}),
        ]
        for p in patchers:
            p.start()
            self.addCleanup(p.stop)
    def tearDown(self):
        self.c.close()
    def enqueue(self,reason="Homologação — envio individual"):
        return mod.QueueService().enqueue(1,scheduled_at="2099-01-01T12:00:00-03:00",max_recipients=1,operator="teste",reason=reason)
    def assert_unchanged(self):
        self.assertEqual(self.c.execute("SELECT status FROM campaigns").fetchone()[0],"ready")
        self.assertEqual(self.c.execute("SELECT status FROM campaign_recipients").fetchone()[0],"pending")
        self.assertEqual(self.c.execute("SELECT COUNT(*) FROM campaign_audit").fetchone()[0],0)
    def test_schedule_and_audit(self):
        self.assertEqual(self.enqueue()["queued"],1)
        self.assertEqual(self.c.execute("SELECT status FROM campaigns").fetchone()[0],"scheduled")
        self.assertEqual(self.c.execute("SELECT status FROM campaign_recipients").fetchone()[0],"queued")
        audit=self.c.execute("SELECT action,operator,reason FROM campaign_audit").fetchone()
        self.assertEqual(tuple(audit),("schedule","teste","Homologação — envio individual"))
    def test_blank_reason(self):
        with self.assertRaisesRegex(MensageriaError,"Justificativa obrigatoria"):
            self.enqueue("  ")
        self.assert_unchanged()
    def test_ineligible(self):
        mod.RecipientService.eligibility.return_value=(False,"without_consent")
        with self.assertRaisesRegex(MensageriaError,"revalidacao"):
            self.enqueue()
        self.assert_unchanged()
    def test_retry_gate(self):
        mod.retry_allowed.return_value=False
        with self.assertRaisesRegex(MensageriaError,"revalidacao"):
            self.enqueue()
        self.assert_unchanged()
    def test_finance_and_audit_rollback(self):
        mod.assert_finance.side_effect=MensageriaError("Saldo insuficiente")
        with self.assertRaisesRegex(MensageriaError,"Saldo insuficiente"):
            self.enqueue()
        self.assert_unchanged()
        mod.assert_finance.side_effect=None
        self.c.execute("CREATE TRIGGER reject_audit BEFORE INSERT ON campaign_audit BEGIN SELECT RAISE(ABORT,'audit'); END")
        self.c.commit()
        with self.assertRaises(sqlite3.IntegrityError):
            self.enqueue()
        self.assert_unchanged()

