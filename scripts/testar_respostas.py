"""Sem rede; usa exclusivamente banco temporário e transporte simulado."""

# Entrada padronizada: instala as proteções antes de importar a aplicação.
if __name__ == "__main__":
    from suporte_testes import executar_arquivo
    raise SystemExit(executar_arquivo(__file__))

import json
import os
import sqlite3
import tempfile
import unittest
import uuid
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from conasems.mensageria.services import inbox_replies as r
from conasems.mensageria.services import messaging_quota as q

class Tests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.db=Path(self.tmp.name)/"test.db"
        self.env=patch.dict(os.environ,{"MENSAGERIA_INBOX_REPLY_ENABLED":"true",
            "MENSAGERIA_INBOX_REPLY_TEST_CONTACT_ID":"","MENSAGERIA_DB_PATH":str(self.db)})
        self.env.start()
        self.addCleanup(self.env.stop)
        self.clock=lambda:datetime.now(timezone.utc)
        self.quota=q.MessagingQuotaService(SimpleNamespace(scope=("b","w","p"),clock=self.clock,max_age=900,margin=100))
        self.qp=patch.object(q,"MessagingQuotaService",return_value=self.quota)
        self.qp.start()
        self.addCleanup(self.qp.stop)
        self.conn=sqlite3.connect(self.db)
        self.conn.row_factory=sqlite3.Row
        self.addCleanup(self.conn.close)
        self.conn.executescript("""
          CREATE TABLE contacts(id INTEGER PRIMARY KEY,wa_id TEXT,phone TEXT,opt_in INTEGER);
          CREATE TABLE contact_consents(id INTEGER PRIMARY KEY,contact_id INTEGER,action TEXT,created_at TEXT);
          CREATE TABLE contact_conflicts(status TEXT,phone_contact_id INTEGER,wa_contact_id INTEGER);
          CREATE TABLE contact_aliases(contact_id INTEGER,alias TEXT);
          CREATE TABLE messages(id INTEGER PRIMARY KEY,wamid TEXT,contact_id INTEGER,direction TEXT,status TEXT,message_type TEXT,event_at TEXT,payload TEXT,body TEXT);
          CREATE TABLE admin_users(id INTEGER PRIMARY KEY,username TEXT,role TEXT,active INTEGER,name TEXT);
          CREATE TABLE admin_audit(user_id INTEGER,username TEXT,action TEXT,outcome TEXT,ip_address TEXT,details TEXT,created_at TEXT);
          CREATE TABLE messaging_limit_snapshots(id INTEGER PRIMARY KEY,business_id TEXT,waba_id TEXT,phone_id TEXT,state TEXT,quality TEXT,checked_at TEXT,limit_count INTEGER);
          INSERT INTO contacts VALUES(1,'5511999999999','5511999999999',1),(2,'5511888888888','5511888888888',1);
          INSERT INTO admin_users VALUES(1,'teste','admin',1,'Teste');
        """)
        self.conn.executescript(r.DDL)
        self.conn.execute(q.DDL)
        self.conn.execute(q.BOOT)
        self.conn.execute("INSERT INTO messaging_quota_bootstrap VALUES('b',1,0)")
        self.conn.execute("INSERT INTO messaging_limit_snapshots VALUES(1,'b','w','p','ok','GREEN',?,2000)",(self.clock().isoformat(),))
        self.conn.commit()
        self.inbound()
        self.calls=0
        self.fail=False
        self.corrupt=False
        self.api=SimpleNamespace(send_text=self.http)
        self.sender=SimpleNamespace(api=self.api,_register_message=self.register)
        self.sp=patch("conasems.mensageria.services.sender.Sender",return_value=self.sender)
        self.sp.start()
        self.addCleanup(self.sp.stop)

    def inbound(self, age=60, kind="text", timestamp=True):
        ts=int(self.clock().timestamp())-age
        mid=uuid.uuid4().hex
        payload={"id":mid,"type":kind,"from":"5511999999999"}
        if timestamp: payload["timestamp"]=str(ts)
        self.conn.execute("INSERT INTO messages(wamid,contact_id,direction,status,message_type,event_at,payload) VALUES(?,1,'inbound','received',?,?,?)",
            (mid,kind,datetime.fromtimestamp(ts,timezone.utc).isoformat(),json.dumps(payload)))
        self.conn.commit()

    def http(self,phone,message):
        payload={"messaging_product":"whatsapp","recipient_type":"individual",
                 "type":"text","to":phone,"text":{"body":message,"preview_url":False}}
        if self.corrupt: payload["text"]["body"]="outro"
        q.authorize_http_send("p/messages",payload)
        self.calls+=1
        if self.fail: raise RuntimeError("timeout")
        return {"messages":[{"id":"wamid."+uuid.uuid4().hex}]}

    def register(self,phone,response,kind,body=None):
        self.conn.execute("INSERT INTO messages(wamid,contact_id,direction,status,message_type,event_at,payload,body) VALUES(?,1,'outbound','accepted',?,?,?,?)",
            (response["messages"][0]["id"],kind,self.clock().isoformat(),json.dumps(response),body))
        self.conn.commit()
        return {"identity_conflict":False}

    def send(self,token=None,body="Olá!") :
        return r.send(1,token or uuid.uuid4().hex,body,1,"teste","127.0.0.1",self.api)

    def test_accepted_and_duplicate(self):
        token=uuid.uuid4().hex
        self.assertEqual(self.send(token),"accepted")
        self.assertEqual(self.send(token),"accepted")
        self.assertEqual(self.calls,1)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM messaging_quota_events").fetchone()[0],1)
        self.assertEqual(self.conn.execute("SELECT status FROM inbox_replies").fetchone()[0],"accepted")
        with self.assertRaises(r.ReplyError): self.send()
        self.assertTrue(self.conn.execute("SELECT 1 FROM admin_audit WHERE action='inbox.reply_accepted'").fetchone())

    def test_uncertain_no_retry(self):
        self.fail=True
        token=uuid.uuid4().hex
        self.assertEqual(self.send(token),"uncertain")
        self.assertEqual(self.send(token),"uncertain")
        with self.assertRaises(r.ReplyError): self.send(body="Outra")
        self.assertEqual(self.calls,1)

    def test_window(self):
        self.conn.execute("DELETE FROM messages")
        self.conn.commit()
        self.inbound(86401)
        self.inbound(kind="reaction")
        self.inbound(timestamp=False)
        self.inbound(age=-120)
        self.assertFalse(r.eligibility(self.conn,1)["allowed"])
        self.inbound()
        self.assertTrue(r.eligibility(self.conn,1)["allowed"])

    def test_consent_conflict_and_allowlist(self):
        self.conn.execute("UPDATE contacts SET opt_in=0 WHERE id=1")
        self.conn.commit()
        with self.assertRaises(r.ReplyError): self.send()
        self.conn.execute("UPDATE contacts SET opt_in=1 WHERE id=1")
        self.conn.execute("INSERT INTO contact_conflicts VALUES('pending',1,2)")
        self.conn.commit()
        with self.assertRaises(r.ReplyError): self.send()
        self.conn.execute("DELETE FROM contact_conflicts")
        self.conn.commit()
        with patch.dict(os.environ,{"MENSAGERIA_INBOX_REPLY_TEST_CONTACT_ID":"2"}):
            with self.assertRaises(r.ReplyError): self.send()
        self.assertEqual(self.calls,0)

    def test_quota_and_payload(self):
        self.conn.execute("UPDATE messaging_limit_snapshots SET limit_count=100")
        self.conn.commit()
        self.assertEqual(self.send(),"blocked")
        self.assertEqual(self.calls,0)
        self.conn.execute("UPDATE messaging_limit_snapshots SET limit_count=2000")
        self.conn.commit()
        self.corrupt=True
        self.assertEqual(self.send(),"blocked")
        self.assertEqual(self.calls,0)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM messaging_quota_events").fetchone()[0],0)

    def test_direct_blocked(self):
        with self.assertRaises(q.QuotaBlockError):
            q.authorize_http_send("p/messages",{})
        self.assertEqual(self.calls,0)

    def test_audit_rollback(self):
        self.conn.execute("DROP TABLE admin_audit")
        self.conn.commit()
        with self.assertRaises(sqlite3.OperationalError): self.send()
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM inbox_replies").fetchone()[0],0)
        self.assertEqual(self.calls,0)

