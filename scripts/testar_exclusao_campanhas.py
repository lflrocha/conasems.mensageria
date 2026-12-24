"""Exclusão e proteções, em SQLite temporário. Nunca acessa a API."""

# Entrada padronizada: instala as proteções antes de importar a aplicação.
if __name__ == "__main__":
    from suporte_testes import executar_arquivo
    raise SystemExit(executar_arquivo(__file__))

import json
import os
import tempfile
import unittest
from unittest.mock import patch
from conasems.mensageria.database import initialize
from conasems.mensageria.storage import get_connection
from conasems.mensageria.services import campaign_deletion as d
from conasems.mensageria.services.campaign_collection_creation import create_collection,create_set,timestamp
from conasems.mensageria.services.collection_finance import set_budget
from conasems.mensageria.services.dispatch_lock import dispatch_lock
from conasems.mensageria.services.messaging_quota import migrate as migrate_quota
from conasems.mensageria.services.occurrences import migrate as migrate_occurrences
from conasems.mensageria.exceptions import MensageriaError

class Tests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory(); self.addCleanup(tmp.cleanup)
        env=patch.dict(os.environ,{"MENSAGERIA_DB_PATH":tmp.name+"/test.db"})
        env.start(); self.addCleanup(env.stop)
        initialize(); migrate_quota()
        self.c=get_connection(); self.addCleanup(self.c.close)
        self.c.execute("PRAGMA foreign_keys=ON")
        migrate_occurrences(self.c)
        self.stamp=timestamp()
        self.c.execute("""INSERT INTO admin_users(id,username,name,password_hash,role,created_at,updated_at)
            VALUES(1,'admin','Admin','x','admin',?,?),(2,'gestor','Gestor','x','manager',?,?)""",(self.stamp,)*4)
        self.c.execute("""INSERT INTO templates(meta_id,name,category,language,status,components,updated_at)
            VALUES('1','aula','UTILITY','pt_BR','APPROVED','[]',?)""",(self.stamp,))
        self.c.execute("""INSERT INTO contacts(id,wa_id,phone,name,opt_in,created_at,updated_at)
            VALUES(1,'5561999999999','5561999999999','Teste',1,?,?)""",(self.stamp,)*2)
        self.c.commit()
        self.actor={"id":1,"username":"admin"}
        self.parent=create_collection(self.c,name="Curso",template_id=1,actor=self.actor)
        self.cid=create_set(self.c,collection_id=self.parent,label="Lote A",actor=self.actor)

    def recipient(self,cid=None):
        rid=self.c.execute("INSERT INTO campaign_recipients(campaign_id,contact_id,created_at,updated_at) VALUES(?,1,?,?)",
            (cid or self.cid,self.stamp,self.stamp)).lastrowid
        self.c.commit(); return rid

    def delete(self,kind,ident,actor=None):
        p=d.preview(kind,ident)
        return d.delete(kind,ident,p["token"],"Teste",actor or self.actor)

    def test_empty_parent(self):
        self.delete("set",self.cid)
        self.delete("collection",self.parent)
        self.assertEqual(self.c.execute("SELECT COUNT(*) FROM campaign_collections").fetchone()[0],0)
        self.assertEqual(self.c.execute("SELECT COUNT(*) FROM contacts").fetchone()[0],1)

    def test_budget_and_audit_preservation(self):
        self.recipient()
        set_budget(self.c,self.parent,"20","admin","Teste")
        # Usa valores válidos, com orçamento não utilizado.
        self.c.execute("""INSERT INTO financial_campaign_budgets(campaign_id,limit_micros,approved_by,reason,created_at,updated_at)
            VALUES(?,10000000,'admin','Teste',?,?)""",(self.cid,self.stamp,self.stamp))
        self.c.execute("""INSERT INTO financial_monthly_budgets(month,limit_micros,approved_by,reason,created_at,updated_at)
            VALUES('2026-12',400000000,'admin','Teste',?,?)""",(self.stamp,self.stamp))
        self.c.execute("""INSERT INTO campaign_audit(campaign_id,action,previous_status,new_status,operator,reason,created_at)
            VALUES(?,'cancel','draft','cancelled','admin','Teste',?)""",(self.cid,self.stamp))
        self.c.execute("UPDATE campaigns SET status='cancelled' WHERE id=?",(self.cid,))
        self.c.commit()
        self.delete("collection",self.parent)
        for table in ("campaign_collections","campaign_collection_sets","campaigns","campaign_recipients","financial_collection_budgets","financial_campaign_budgets"):
            self.assertEqual(self.c.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0],0)
        self.assertEqual(self.c.execute("SELECT limit_micros FROM financial_monthly_budgets").fetchone()[0],400000000)
        self.assertEqual(self.c.execute("SELECT COUNT(*) FROM contacts").fetchone()[0],1)
        self.assertEqual(self.c.execute("SELECT COUNT(*) FROM financial_audit WHERE action='delete_budget'").fetchone()[0],2)
        audit=json.loads(self.c.execute("SELECT details FROM admin_audit WHERE action='campaign.delete'").fetchone()[0])
        self.assertEqual(audit["sets"][0]["events"][0]["action"],"cancel")
        self.assertEqual(audit["recipient_count"],1)
        self.assertEqual(self.c.execute("PRAGMA foreign_key_check").fetchall(),[])

    def test_individual_and_other_sets(self):
        self.recipient()
        other=create_set(self.c,collection_id=self.parent,label="Lote B",actor=self.actor)
        self.recipient(other)
        self.c.execute("UPDATE campaign_recipients SET attempts=1 WHERE campaign_id=?",(other,)); self.c.commit()
        self.assertFalse(d.preview("collection",self.parent)["allowed"])
        with self.assertRaises(MensageriaError): self.delete("collection",self.parent)
        self.assertEqual(self.c.execute("SELECT COUNT(*) FROM campaigns").fetchone()[0],2)
        self.delete("set",self.cid)
        self.assertEqual(self.c.execute("SELECT id FROM campaigns").fetchone()[0],other)
        self.assertEqual(self.c.execute("SELECT COUNT(*) FROM campaign_collections").fetchone()[0],1)

    def test_status_attempt_message_and_capacity(self):
        rid=self.recipient()
        for change,reset in [
            ("UPDATE campaigns SET status='scheduled'","UPDATE campaigns SET status='draft'"),
            ("UPDATE campaigns SET started_at='2026-12-01'","UPDATE campaigns SET started_at=NULL"),
            ("UPDATE campaign_recipients SET attempts=1","UPDATE campaign_recipients SET attempts=0"),
            ("UPDATE campaign_recipients SET status='uncertain'","UPDATE campaign_recipients SET status='pending'"),
            ("UPDATE campaign_recipients SET last_attempt_at='2026-12-01'","UPDATE campaign_recipients SET last_attempt_at=NULL"),
        ]:
            self.c.execute(change); self.c.commit()
            self.assertFalse(d.preview("set",self.cid)["allowed"])
            self.c.execute(reset); self.c.commit()
        self.c.execute("""INSERT INTO messaging_quota_events(business_id,source_key,contact_id,occurred_at,units,source)
            VALUES('1',?,1,1,1,'campaign_history')""",("recipient:"+str(rid),)); self.c.commit()
        self.assertFalse(d.preview("set",self.cid)["allowed"])
        self.c.execute("DELETE FROM messaging_quota_events"); self.c.commit()
        mid=self.c.execute("""INSERT INTO messages(wamid,contact_id,direction,status,created_at,updated_at)
            VALUES('wamid.x',1,'outbound','failed',?,?)""",(self.stamp,)*2).lastrowid
        self.c.execute("UPDATE campaign_recipients SET message_id=?",(mid,)); self.c.commit()
        self.assertFalse(d.preview("set",self.cid)["allowed"])
        with self.assertRaises(MensageriaError): self.delete("set",self.cid)
        self.assertEqual(self.c.execute("SELECT COUNT(*) FROM messages").fetchone()[0],1)

    def test_ledger_blocks_even_released(self):
        rid=self.recipient()
        rate=self.c.execute("""INSERT INTO financial_rates(category,amount_micros,effective_from,source,created_by,created_at)
            VALUES('UTILITY',35000,'2026-12-01','Teste','admin',?)""",(self.stamp,)).lastrowid
        self.c.execute("""INSERT INTO financial_ledger(campaign_id,recipient_id,rate_id,category,accounting_month,
            estimated_micros,status,reserved_at,updated_at) VALUES(?,?,?,'UTILITY','2026-12',35000,'released',?,?)""",
            (self.cid,rid,rate,self.stamp,self.stamp)); self.c.commit()
        self.assertFalse(d.preview("set",self.cid)["allowed"])

    def test_permission_staleness_and_lock(self):
        p=d.preview("set",self.cid)
        with self.assertRaises(MensageriaError): self.delete("set",self.cid,{"id":2,"username":"gestor"})
        self.recipient()
        with self.assertRaises(MensageriaError): d.delete("set",self.cid,p["token"],"Teste",self.actor)
        with dispatch_lock():
            with self.assertRaises(MensageriaError): self.delete("set",self.cid)
        self.assertEqual(self.c.execute("SELECT COUNT(*) FROM campaigns").fetchone()[0],1)

    def test_retry_draft_preserves_original(self):
        rid=self.recipient()
        mid=self.c.execute("""INSERT INTO messages(wamid,contact_id,direction,status,created_at,updated_at)
            VALUES('wamid.old',1,'outbound','failed',?,?)""",(self.stamp,)*2).lastrowid
        self.c.execute("UPDATE campaign_recipients SET status='failed',attempts=1,message_id=? WHERE id=?",(mid,rid))
        event=self.c.execute("""INSERT INTO message_status(message_id,status,event_at,error_code,created_at)
            VALUES(?,'failed',?,'131016',?)""",(mid,self.stamp,self.stamp)).lastrowid
        self.c.commit()
        retry=create_set(self.c,collection_id=self.parent,label="Retry",actor=self.actor)
        rr=self.recipient(retry)
        self.c.execute("INSERT INTO campaign_retry_sets VALUES(?,?,?,?,?)",(retry,self.parent,"Teste","admin",self.stamp))
        self.c.execute("INSERT INTO campaign_retry_links VALUES(?,?,?,?,?,?,?,?)",
            (rr,rid,mid,"131016",event,"5561999999999","hash",self.stamp)); self.c.commit()
        self.delete("set",retry)
        self.assertEqual(self.c.execute("SELECT COUNT(*) FROM campaign_retry_links").fetchone()[0],0)
        self.assertEqual(self.c.execute("SELECT message_id FROM campaign_recipients WHERE id=?",(rid,)).fetchone()[0],mid)
        self.assertEqual(self.c.execute("SELECT COUNT(*) FROM messages").fetchone()[0],1)

    def test_unknown_cascade_blocked(self):
        self.c.execute("CREATE TABLE custom_cascade(campaign_id INTEGER REFERENCES campaigns(id) ON DELETE CASCADE)")
        self.c.execute("INSERT INTO custom_cascade VALUES(?)",(self.cid,)); self.c.commit()
        with self.assertRaises(MensageriaError): self.delete("set",self.cid)
        self.assertEqual(self.c.execute("SELECT COUNT(*) FROM custom_cascade").fetchone()[0],1)

    def test_unknown_fk_rolls_back(self):
        self.recipient()
        self.c.execute("CREATE TABLE custom_reference(campaign_id INTEGER REFERENCES campaigns(id) ON DELETE RESTRICT)")
        self.c.execute("INSERT INTO custom_reference VALUES(?)",(self.cid,)); self.c.commit()
        with self.assertRaises(MensageriaError): self.delete("collection",self.parent)
        self.assertEqual(self.c.execute("SELECT COUNT(*) FROM campaigns").fetchone()[0],1)
        self.assertEqual(self.c.execute("SELECT COUNT(*) FROM campaign_recipients").fetchone()[0],1)
        self.assertEqual(self.c.execute("SELECT COUNT(*) FROM admin_audit WHERE action='campaign.delete'").fetchone()[0],0)

