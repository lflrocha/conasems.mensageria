"""Testes em SQLite temporário; não disparam mensagens."""

# Entrada padronizada: instala as proteções antes de importar a aplicação.
if __name__ == "__main__":
    from suporte_testes import executar_arquivo
    raise SystemExit(executar_arquivo(__file__))

import os
import json
import tempfile
import unittest
from unittest.mock import patch
from datetime import datetime, timedelta, timezone
from conasems.mensageria.database import initialize
from conasems.mensageria.storage import get_connection
from conasems.mensageria.services import campaign_retries as service
from conasems.mensageria.services.retry_gate import retry_allowed,assert_retry_allowed,RetryBlocked
from conasems.mensageria.services.campaign_collection_creation import create_collection,create_set
from conasems.mensageria.services.campaign_validation import CampaignValidationService
from conasems.mensageria.services.recipients import RecipientService
from conasems.mensageria.exceptions import MensageriaError

class Tests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        env=patch.dict(os.environ,{"MENSAGERIA_DB_PATH":tmp.name+"/test.db"})
        env.start(); self.addCleanup(env.stop)
        initialize()
        self.c=get_connection(); self.addCleanup(self.c.close)
        self.c.execute("PRAGMA foreign_keys=ON")
        self.stamp=(datetime.now(timezone.utc)-timedelta(hours=2)).isoformat()
        self.c.execute("""INSERT INTO admin_users(id,username,name,password_hash,role,created_at,updated_at)
            VALUES(1,'teste','Teste','x','admin',?,?)""",(self.stamp,self.stamp))
        self.c.execute("""INSERT INTO templates(id,meta_id,name,category,language,status,components,updated_at)
            VALUES(1,'1','aula','UTILITY','pt_BR','APPROVED',?,?)""",
            (json.dumps([{"type":"BODY","text":"Olá {{1}}"}]),self.stamp))
        self.c.commit()
        self.actor={"id":1,"username":"teste"}
        self.parent=create_collection(self.c,name="Curso",template_id=1,actor=self.actor)
        self.origin=create_set(self.c,collection_id=self.parent,label="Lote",actor=self.actor)
        self.template=RecipientService._get_template(self.c,{"template_name":"aula","language":"pt_BR"})
        self.fp=CampaignValidationService._fingerprint(self.template)
        self.c.execute("UPDATE campaigns SET status='completed',template_fingerprint=? WHERE id=?",(self.fp,self.origin))
        self.c.commit()

    def failure(self,i,code="131016",status="failed",consent=1,recent=False):
        phone="55619876"+str(10000+i)
        stamp=datetime.now(timezone.utc).isoformat() if recent else self.stamp
        self.c.execute("INSERT INTO contacts(id,wa_id,phone,name,opt_in,created_at,updated_at) VALUES(?,?,?,?,?,?,?)",
            (i,phone,phone,"Teste",consent,stamp,stamp))
        mid=self.c.execute("""INSERT INTO messages(wamid,contact_id,direction,message_type,template_name,status,
            payload,body,created_at,updated_at) VALUES(?,?,'outbound','template','aula',?,?,?,?,?)""",
            ("wamid."+str(i),i,status,json.dumps({"contacts":[{"input":phone}]}),
             json.dumps({"parameters":["Teste"],"components":[]}),stamp,stamp)).lastrowid
        self.c.execute("INSERT INTO message_status(message_id,status,event_at,error_code,created_at) VALUES(?,'failed',?,?,?)",
            (mid,stamp,code,stamp))
        rid=self.c.execute("""INSERT INTO campaign_recipients(campaign_id,contact_id,parameters,status,attempts,message_id,error_code,created_at,updated_at)
            VALUES(?,?,?, ?,1,?,?,?,?)""",(self.origin,i,'["Teste"]',status,mid,code,stamp,stamp)).lastrowid
        self.c.commit()
        return rid,mid

    def create(self,p):
        return service.create(self.parent,"",None,"Reprocessar","Causa resolvida",p["token"],self.actor)

    def test_selection_and_preservation(self):
        rid,mid=self.failure(1); self.failure(2,"130429"); self.failure(3,"131026")
        self.failure(4,"131016","uncertain"); self.failure(5,consent=0); self.failure(6,recent=True)
        p=service.preview(self.parent)
        self.assertEqual(p["total"],2)
        self.assertEqual(p["excluded"],{"codigo_nao_permitido":1,"without_consent":1,"aguardando_intervalo":1})
        cid=self.create(p)
        self.assertEqual(self.c.execute("SELECT status FROM campaigns WHERE id=?",(cid,)).fetchone()[0],"draft")
        row=self.c.execute("SELECT * FROM campaign_recipients WHERE campaign_id=? ORDER BY id",(cid,)).fetchone()
        self.assertEqual((row["status"],row["attempts"],row["message_id"],row["parameters"]),("pending",0,None,'["Teste"]'))
        self.assertTrue(retry_allowed(self.c,row["id"],self.fp))
        self.assertTrue(CampaignValidationService()._validate(self.c,cid,self.template)["valid"])
        self.assertEqual(self.c.execute("SELECT COUNT(*) FROM campaign_retry_links").fetchone()[0],2)
        self.assertEqual(self.c.execute("SELECT COUNT(*) FROM financial_ledger").fetchone()[0],0)
        self.assertEqual(service.preview(self.parent)["total"],0)
        self.assertEqual(self.c.execute("SELECT status FROM campaign_recipients WHERE id=?",(rid,)).fetchone()[0],"failed")
        self.c.execute("UPDATE messages SET status='delivered' WHERE id=?",(mid,)); self.c.commit()
        self.assertFalse(retry_allowed(self.c,row["id"]))
        with self.assertRaises(RetryBlocked): assert_retry_allowed(self.c,row["id"])

    def test_bulk_remove(self):
        rid,mid=self.failure(1)
        self.failure(2)
        cid=self.create(service.preview(self.parent))
        self.c.execute("UPDATE messages SET status='delivered' WHERE id=?",(mid,)); self.c.commit()
        r=service.draft_review(self.c,cid)
        self.assertEqual(r["count"],1)
        with self.assertRaises(MensageriaError): service.remove_invalid(cid,"stale",self.actor)
        self.assertEqual(service.remove_invalid(cid,r["token"],self.actor),1)
        self.assertEqual(self.c.execute("SELECT COUNT(*) FROM campaign_recipients WHERE campaign_id=?",(cid,)).fetchone()[0],1)
        self.assertEqual(self.c.execute("SELECT COUNT(*) FROM campaign_recipients WHERE id=?",(rid,)).fetchone()[0],1)
        self.assertEqual(self.c.execute("SELECT COUNT(*) FROM messages").fetchone()[0],2)

    def test_stale_and_original_phone(self):
        rid,mid=self.failure(1)
        p=service.preview(self.parent)
        self.c.execute("UPDATE messages SET status='read' WHERE id=?",(mid,)); self.c.commit()
        with self.assertRaises(MensageriaError): self.create(p)
        self.assertEqual(self.c.execute("SELECT COUNT(*) FROM campaigns").fetchone()[0],1)
        self.c.execute("UPDATE messages SET status='failed' WHERE id=?",(mid,))
        self.c.execute("UPDATE contacts SET phone='5561999999999' WHERE id=1"); self.c.commit()
        self.assertEqual(service.preview(self.parent)["excluded"],{"dados_originais_divergentes":1})

    def test_template_and_duplicate(self):
        self.failure(1)
        second=create_set(self.c,collection_id=self.parent,label="Outro",actor=self.actor)
        self.c.execute("""INSERT INTO campaign_recipients(campaign_id,contact_id,created_at,updated_at)
            VALUES(?,1,?,?)""",(second,self.stamp,self.stamp)); self.c.commit()
        self.assertEqual(service.preview(self.parent)["excluded"],{"outro_envio_existente":1})
        self.c.execute("DELETE FROM campaign_recipients WHERE campaign_id=?",(second,))
        self.c.execute("UPDATE templates SET components=? WHERE id=1",(json.dumps([{"type":"BODY","text":"Oi {{1}}"}]),))
        self.c.commit()
        self.assertEqual(service.preview(self.parent)["excluded"],{"template_alterado":1})

