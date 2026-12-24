"""Testes isolados, sem chamadas reais nem banco de produção."""

# Entrada padronizada: instala as proteções antes de importar a aplicação.
if __name__ == "__main__":
    from suporte_testes import executar_arquivo
    raise SystemExit(executar_arquivo(__file__))

import os
import sqlite3
import unittest
import uuid
from unittest.mock import patch
import testar_respostas as fixture
from conasems.mensageria.services import inbox_replies as r, inbox_recovery as rec

class RecoveryTests(unittest.TestCase):
    setUp = fixture.Tests.setUp
    inbound = fixture.Tests.inbound
    http = fixture.Tests.http
    register = fixture.Tests.register
    send = fixture.Tests.send

    def prepare(self,status="prepared",wamid=None):
        token=uuid.uuid4().hex
        stamp=r.now().isoformat()
        self.conn.execute("""INSERT INTO inbox_replies(token,contact_id,user_id,username,phone,body,status,wamid,created_at,updated_at)
            VALUES(?,1,1,'teste','5511999999999','Olá!',?,?,?,?)""",(token,status,wamid,stamp,stamp))
        self.conn.commit()
        return token,stamp

    def review(self,t,s,a,status="prepared",user=1):
        return rec.review(t,status,s,a,"Verificação administrativa",user)

    def test_cancel_prepared_and_stale(self):
        self.conn.execute("ALTER TABLE contacts ADD COLUMN name TEXT")
        t,s=self.prepare()
        self.assertEqual(rec.listing(self.conn,1)["rows"][0]["action"],"cancel")
        self.assertEqual(self.review(t,s,"cancel"),"blocked")
        with self.assertRaises(r.ReplyError): self.review(t,s,"cancel")
        self.assertEqual(self.calls,0)

    def test_no_evidence_and_attempted(self):
        t,s=self.prepare()
        self.conn.execute("INSERT INTO admin_audit(action,details) VALUES('inbox.reply_attempt',?)",
                          ('{"reply_token":"'+t+'"}',))
        self.conn.commit()
        with self.assertRaises(r.ReplyError): self.review(t,s,"cancel")
        t,s=self.prepare("uncertain")
        with self.assertRaises(r.ReplyError): self.review(t,s,"confirm","uncertain")
        self.assertEqual(self.calls,0)

    def test_confirm_only_exact(self):
        t,s=self.prepare("uncertain","wamid.exact")
        self.conn.execute("INSERT INTO admin_audit(action,details) VALUES('inbox.reply_attempt',?)",
                          ('{"reply_token":"'+t+'"}',))
        self.conn.execute("INSERT INTO messages(wamid,contact_id,direction,status,message_type,body) VALUES('wamid.exact',1,'outbound','delivered','text','diferente')")
        self.conn.commit()
        with self.assertRaises(r.ReplyError): self.review(t,s,"confirm","uncertain")
        self.conn.execute("UPDATE messages SET body='Olá!' WHERE wamid='wamid.exact'")
        self.conn.commit()
        self.assertEqual(self.review(t,s,"confirm","uncertain"),"accepted")
        self.assertEqual(self.calls,0)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM messages WHERE wamid='wamid.exact'").fetchone()[0],1)

    def test_rollback_and_permissions(self):
        t,s=self.prepare()
        self.conn.execute("INSERT INTO admin_users VALUES(2,'op','operator',1,'Operador')")
        self.conn.commit()
        with self.assertRaises(r.ReplyError): rec.listing(self.conn,2)
        with self.assertRaises(r.ReplyError): self.review(t,s,"cancel",user=2)
        self.conn.execute("CREATE TRIGGER fail_audit BEFORE INSERT ON admin_audit BEGIN SELECT RAISE(ABORT,'test'); END;")
        self.conn.commit()
        with self.assertRaises(sqlite3.IntegrityError): self.review(t,s,"cancel")
        self.assertEqual(self.conn.execute("SELECT status FROM inbox_replies WHERE token=?",(t,)).fetchone()[0],"prepared")

    def test_staff_gates(self):
        self.conn.execute("INSERT INTO admin_users VALUES(2,'op','operator',1,'Operador')")
        self.conn.commit()
        self.assertIsNone(r.actor_gate(self.conn,1,1))
        from conasems.mensageria.user_permissions_schema import DDL
        self.conn.executescript(DDL)
        with patch.dict(os.environ,{"MENSAGERIA_INBOX_REPLY_STAFF_ENABLED":"true"}):
            self.assertTrue(r.actor_gate(self.conn,1,2))
        self.conn.execute("INSERT INTO admin_reply_permissions VALUES(2,1,?)",(r.now().isoformat(),))
        self.conn.commit()
        with patch.dict(os.environ,{"MENSAGERIA_INBOX_REPLY_STAFF_ENABLED":"false"}):
            self.assertTrue(r.actor_gate(self.conn,1,2))
        with patch.dict(os.environ,{"MENSAGERIA_INBOX_REPLY_STAFF_ENABLED":"true"}):
            with patch("conasems.mensageria.services.inbox_workflow.state",return_value={"workflow_status":"open","owner_id":3}):
                self.assertTrue(r.actor_gate(self.conn,1,2))
            with patch("conasems.mensageria.services.inbox_workflow.state",return_value={"workflow_status":"resolved","owner_id":2}):
                self.assertTrue(r.actor_gate(self.conn,1,2))
            with patch("conasems.mensageria.services.inbox_workflow.state",return_value={"workflow_status":"open","owner_id":2}):
                self.assertIsNone(r.actor_gate(self.conn,1,2))
                # Gate rechecked at authorization, not just preparation.
                with patch.object(r,"actor_gate",side_effect=[None,"Bloqueado"]):
                    self.assertEqual(r.send(1,uuid.uuid4().hex,"Oi",2,"op","127.0.0.1",self.api),"blocked")
                self.assertEqual(self.calls,0)
                self.assertEqual(r.send(1,uuid.uuid4().hex,"Oi",2,"op","127.0.0.1",self.api),"accepted")
        self.assertEqual(self.calls,1)

