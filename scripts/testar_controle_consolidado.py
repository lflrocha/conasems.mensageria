"""Testes isolados. Não acessam Meta nem a base de produção."""

# Entrada padronizada: instala as proteções antes de importar a aplicação.
if __name__ == "__main__":
    from suporte_testes import executar_arquivo
    raise SystemExit(executar_arquivo(__file__))

import sqlite3
import unittest
from contextlib import nullcontext
from unittest.mock import patch, MagicMock
from conasems.mensageria.campaign_collections_schema import create_schema
from conasems.mensageria.services import collection_control, campaign_control
from conasems.mensageria.services.collection_gate import assert_set_open, collection_state
from conasems.mensageria.services.collection_control import CollectionControlService
from conasems.mensageria.services.campaign_control import CampaignControlService
from conasems.mensageria.services.campaign_collection_creation import create_set
from conasems.mensageria.services.campaign_collections import summarize
from conasems.mensageria.exceptions import MensageriaError


class Tests(unittest.TestCase):
    def setUp(self):
        self.c=sqlite3.connect(":memory:")
        self.c.row_factory=sqlite3.Row
        self.c.executescript("""
        CREATE TABLE campaigns(id INTEGER PRIMARY KEY,name TEXT,status TEXT,
            template_name TEXT,language TEXT,scheduled_at TEXT,started_at TEXT,
            finished_at TEXT,updated_at TEXT);
        CREATE TABLE campaign_recipients(id INTEGER PRIMARY KEY,campaign_id INTEGER,
            contact_id INTEGER,status TEXT,attempts INTEGER,message_id INTEGER,
            next_attempt_at TEXT,updated_at TEXT);
        CREATE TABLE campaign_audit(id INTEGER PRIMARY KEY,campaign_id INTEGER,
            action TEXT,previous_status TEXT,new_status TEXT,operator TEXT,
            reason TEXT,details TEXT,created_at TEXT);
        """)
        create_schema(self.c)
        self.c.execute("INSERT INTO campaign_collections VALUES(1,'test','Teste','aula','pt_BR','teste','2026-12-17')")
        for cid, status in [(1,"running"),(2,"scheduled"),(3,"paused"),(4,"completed"),(5,"draft")]:
            self.c.execute("""INSERT INTO campaigns VALUES(?, ?, ?, 'aula','pt_BR',
                '2026-12-17T12:00:00+00:00',?,NULL,NULL)""",
                (cid,str(cid),status,"2026-12-17" if cid==1 else None))
            self.c.execute("INSERT INTO campaign_collection_sets VALUES(?,1,?,'teste','2026-12-17')",(cid,str(cid)))
            self.c.execute("INSERT INTO campaign_recipients VALUES(?,?,?,?,?,?,?,NULL)",
                           (cid,cid,cid,"delivered" if cid==4 else ("pending" if cid==5 else "queued"),
                            1 if cid==4 else 0,100 if cid==4 else None,"2026-12-17"))
        self.c.commit()
        proxy=MagicMock(wraps=self.c)
        proxy.close.return_value=None
        for module in (collection_control,campaign_control):
            for key,val in (("get_connection",lambda:proxy),("dispatch_lock",nullcontext)):
                p=patch.object(module,key,val)
                p.start()
                self.addCleanup(p.stop)

    def tearDown(self):
        self.c.close()

    def act(self,action):
        return CollectionControlService().execute(1,action,"teste","justificativa")

    def statuses(self):
        return [r[0] for r in self.c.execute("SELECT status FROM campaigns ORDER BY id")]

    def test_pause_gate_resume(self):
        self.act("pause")
        self.assertEqual(self.statuses(),["paused","paused","paused","completed","draft"])
        for cid in (1,2,3,4,5):
            with self.assertRaises(MensageriaError):
                assert_set_open(self.c,cid)
        self.assertEqual(summarize(self.c,1)[0]["control_state"],"paused")
        with self.assertRaises(MensageriaError):
            create_set(self.c,collection_id=1,label="Novo",actor={"id":1,"username":"teste"})
        with patch.object(CampaignControlService,"_live_template",return_value={"status":"APPROVED"}), \
             patch.object(CampaignControlService,"_validate_resume",return_value={}), \
             patch.object(campaign_control,"assert_finance",return_value={}) as finance:
            with self.assertRaises(MensageriaError):
                CampaignControlService().execute(3,"resume","teste","teste")
            self.act("resume")
            self.assertEqual(finance.call_count,2)
        self.assertEqual(self.statuses(),["running","scheduled","paused","completed","draft"])
        assert_set_open(self.c,3)
        self.assertEqual(self.c.execute("SELECT COUNT(*) FROM campaign_collection_audit").fetchone()[0],2)

    def test_cancel_atomic(self):
        self.c.execute("UPDATE campaign_recipients SET status='uncertain' WHERE id=2")
        self.c.commit()
        old=self.statuses()
        with self.assertRaises(MensageriaError): self.act("cancel")
        self.assertEqual(self.statuses(),old)
        self.assertEqual(collection_state(self.c,1),"open")
        self.assertEqual(self.c.execute("SELECT COUNT(*) FROM campaign_audit").fetchone()[0],0)
        self.c.execute("UPDATE campaign_recipients SET status='queued' WHERE id=2")
        self.c.commit()
        self.act("cancel")
        self.assertEqual(self.statuses(),["cancelled","cancelled","cancelled","completed","cancelled"])
        self.assertEqual(self.c.execute("SELECT message_id FROM campaign_recipients WHERE id=4").fetchone()[0],100)
        self.assertEqual(collection_state(self.c,1),"cancelled")
        with self.assertRaises(MensageriaError): self.act("resume")

    def test_block_processing(self):
        self.c.execute("UPDATE campaign_recipients SET status='processing' WHERE id=2")
        self.c.commit()
        old=self.statuses()
        with self.assertRaises(MensageriaError): self.act("pause")
        self.assertEqual(self.statuses(),old)
        self.assertEqual(collection_state(self.c,1),"open")

    def test_resume_rollback_finance(self):
        self.act("pause")
        with patch.object(CampaignControlService,"_live_template",return_value={"status":"APPROVED"}), \
             patch.object(CampaignControlService,"_validate_resume",return_value={}), \
             patch.object(campaign_control,"assert_finance",side_effect=[{},MensageriaError("Sem saldo")]):
            with self.assertRaises(MensageriaError): self.act("resume")
        self.assertEqual(self.statuses(),["paused","paused","paused","completed","draft"])
        self.assertEqual(collection_state(self.c,1),"paused")
        self.assertEqual(self.c.execute("SELECT COUNT(*) FROM campaign_audit").fetchone()[0],2)

    def test_finish(self):
        with self.assertRaises(MensageriaError): self.act("finish")
        self.c.execute("UPDATE campaigns SET status='completed'")
        self.c.execute("UPDATE campaign_recipients SET status='delivered'")
        self.c.commit()
        self.act("finish")
        self.assertEqual(collection_state(self.c,1),"completed")
        with self.assertRaises(MensageriaError): self.act("pause")
        with self.assertRaises(MensageriaError): assert_set_open(self.c,1)

    def test_audit_atomic(self):
        self.c.execute("""CREATE TRIGGER fail_audit BEFORE INSERT ON campaign_collection_audit
                           BEGIN SELECT RAISE(ABORT,'test'); END""")
        self.c.commit()
        old=self.statuses()
        with self.assertRaises(sqlite3.IntegrityError): self.act("pause")
        self.assertEqual(self.statuses(),old)
        self.assertEqual(collection_state(self.c,1),"open")
        self.assertEqual(self.c.execute("SELECT COUNT(*) FROM campaign_audit").fetchone()[0],0)


