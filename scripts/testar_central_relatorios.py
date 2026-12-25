"""Tests on temporary SQLite fixtures, not production."""

# Entrada padronizada: instala as proteções antes de importar a aplicação.
if __name__ == "__main__":
    from suporte_testes import executar_arquivo
    raise SystemExit(executar_arquivo(__file__))

import csv
import json
import io
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from conasems.mensageria.services import report_exports as svc
from conasems.mensageria.services import export_audit
from conasems.mensageria.services.admin_sessions import SessionService
from conasems.mensageria.admin_schema import ADMIN_SCHEMA
import testar_analytics_campanha as analytics_fixture

def rows(payload):
    return list(csv.reader(io.StringIO(payload.decode("utf-8-sig")),delimiter=";"))

class Tests(unittest.TestCase):
    def setUp(self):
        self.fixture=analytics_fixture.Tests()
        self.fixture.setUp()
        self.c=self.fixture.c
        self.c.execute("PRAGMA query_only=OFF")
        self.c.executescript("""
        ALTER TABLE campaigns ADD COLUMN scheduled_at TEXT;
        ALTER TABLE campaigns ADD COLUMN started_at TEXT;
        ALTER TABLE campaigns ADD COLUMN finished_at TEXT;
        UPDATE campaigns SET started_at='2026-01-02T01:00:00+00:00',finished_at='2026-01-02T02:00:00+00:00';
        CREATE TABLE contacts(id INTEGER PRIMARY KEY, name TEXT, phone TEXT,wa_id TEXT,opt_in INTEGER,created_at TEXT);
        INSERT INTO contacts VALUES(1,'=2+2','5511999999999','1',1,'2026-01-02T01:00:00+00:00'),
          (2,'Ana','5521999999999','2',0,'2026-01-02T04:00:00+00:00'),
          (3,'Bia','5531999999999','3',1,'2026-01-02T01:00:00+00:00'),
          (4,'Eva','5541999999999','4',1,'2026-01-02T01:00:00+00:00'),
          (5,'Outra','5551999999999','5',1,'2026-01-02T01:00:00+00:00');
        ALTER TABLE messages ADD COLUMN message_type TEXT;
        ALTER TABLE messages ADD COLUMN template_name TEXT;
        ALTER TABLE messages ADD COLUMN body TEXT;
        ALTER TABLE messages ADD COLUMN status TEXT;
        UPDATE messages SET body='  =HYPERLINK("bad")',status='read',message_type='text';
        """)
        self.c.executescript(ADMIN_SCHEMA)
        self.c.execute("""INSERT INTO admin_users(id,username,name,password_hash,role,created_at,updated_at)
                          VALUES(1,'manager','Gestor','unused','manager','test','test')""")
        self.c.execute("INSERT INTO admin_mfa_factors VALUES(1,'synthetic',0,0)")
        self.c.commit()
        self.c.execute("PRAGMA query_only=ON")
    def tearDown(self):
        self.fixture.tearDown()
    def test_local_date_and_scope(self):
        self.assertEqual(svc.selected_ids(self.c,start="2026-01-01",end="2026-01-01"),[1])
        self.assertEqual(svc.selected_ids(self.c,start="2026-01-02",end="2026-01-02"),[])
        with self.assertRaises(ValueError): svc.bounds("2026-01-02","2026-01-01")
        with self.assertRaises(ValueError): svc.date_filter("c.unknown", "2026-01-01", "")
        self.assertEqual(svc.campaign_list(self.c)[0]["timing"]["start"],"01/01/2026 22:00:00")
    def test_campaign_csv_finance_visibility(self):
        p,n=svc.campaign_csv(self.c)
        self.assertEqual(n,1)
        table=rows(p)
        self.assertNotIn("Apurado provisório (BRL)",table[0])
        self.assertEqual(table[1][table[0].index("Destinatários")],"5")
        p,n=svc.campaign_csv(self.c,sets=True)
        self.assertEqual(n,2)
        self.assertIn("ID conjunto",rows(p)[0])
        with patch("conasems.mensageria.services.collection_analytics.finance_summary") as summary:
            def finance(conn,sets):
                for s in sets: s["finance"]={k:35000 for k in svc.FINANCE}
                return {k:70000 for k in svc.FINANCE}
            summary.side_effect=finance
            p,n=svc.campaign_csv(self.c,finance=True)
            self.assertEqual(rows(p)[1][-1],"0,070000")
    def test_private_exports(self):
        p,n=svc.contacts_csv(self.c,cid=1,start="2026-01-01",end="2026-01-01",consent="1")
        self.assertEqual(n,3)
        self.assertEqual(rows(p)[1][1],"'=2+2")
        p,n=svc.messages_csv(self.c,cid=1)
        self.assertEqual(n,3)
        self.assertTrue(all(r[4]=="Enviada" for r in rows(p)[1:]))
        p,n=svc.messages_csv(self.c,direction="inbound")
        self.assertEqual(n,6)
        self.assertNotIn("Mensagem",rows(p)[0])
        self.assertNotIn(b"HYPERLINK",p)
        with self.assertRaises(ValueError): svc.messages_csv(self.c,direction="inbound",include_body=True)
        p,n=svc.messages_csv(self.c,direction="inbound",include_body=True,start="2026-01-01",end="2026-01-01")
        self.assertEqual(n,6)
        self.assertTrue(rows(p)[1][7].startswith("'"))
        p,n=svc.messages_csv(self.c,cid=1,include_body=True)
        self.assertEqual(n,3)
        self.assertIn("Mensagem",rows(p)[0])
        with self.assertRaises(ValueError): svc.messages_csv(self.c,cid=1,direction="inbound")
    def test_csv_safety_limits(self):
        p,n=svc.csv_bytes(["A"],[["a; b\n\""],["@SUM(A1)"],["\t=1"]])
        self.assertTrue(p.startswith(b"\xef\xbb\xbf"))
        self.assertEqual(rows(p)[1][0],'a; b\n"')
        self.assertEqual(rows(p)[2][0],"'@SUM(A1)")
        self.assertEqual(rows(p)[3][0],"'\t=1")
        with patch.object(svc,"MAX_ROWS",1):
            with self.assertRaises(ValueError): svc.csv_bytes(["A"],[[1],[2]])
        with patch.object(svc,"MAX_BYTES",8):
            with self.assertRaises(ValueError): svc.csv_bytes(["A"],[["large text"]])
    def test_permissions_and_audit(self):
        try:
            from flask import Flask, Blueprint
            from flask_login import LoginManager, UserMixin
        except ImportError:
            self.skipTest("Flask indisponível neste ambiente de desenvolvimento")
        from conasems.mensageria.admin.views import reports as views
        # Use actual permission table and login decorator, and a separate DB file.
        with tempfile.TemporaryDirectory() as td:
            path=str(Path(td)/"test.sqlite")
            target=sqlite3.connect(path); self.c.backup(target); target.close()
            def connect():
                c=sqlite3.connect(path); c.row_factory=sqlite3.Row; return c
            token=SessionService(export_audit.AdminUserService.audit,connect=connect).issue(
                {"user":{"id":1,"session_version":1},"verified":True})
            app=Flask(__name__); app.secret_key="test-only"; app.testing=True
            app.config.update(ADMIN_IDLE_MINUTES=60,ADMIN_ABSOLUTE_MINUTES=480)
            lm=LoginManager(app)
            class User(UserMixin):
                def __init__(self,role):
                    self.id=1; self.role=role; self.username="test-"+role; self.session_version=1
                def get_id(self): return self.role
            @lm.user_loader
            def load(role): return User(role)
            bp=Blueprint("admin",__name__)
            views.register_reports(bp); app.register_blueprint(bp)
            client=app.test_client()
            def login(role):
                with client.session_transaction() as s:
                    s["_user_id"]=role; s["_fresh"]=True; s["admin_session_token"]=token
            with patch.object(views,"get_connection",connect), patch.object(export_audit,"get_connection",connect):
                self.assertEqual(client.get("/relatorios/csv/campaigns").status_code,401)
                login("viewer")
                self.assertEqual(client.get("/relatorios/csv/campaigns").status_code,200)
                self.assertEqual(client.post("/relatorios/dados/contacts",data={"confirmar":"yes"}).status_code,403)
                login("operator")
                self.assertEqual(client.get("/relatorios/csv/campaigns").status_code,403)
                login("manager")
                self.assertEqual(client.post("/relatorios/dados/contacts").status_code,400)
                with patch.object(export_audit.AdminUserService,"audit",wraps=export_audit.AdminUserService.audit) as audit:
                    response=client.post("/relatorios/dados/contacts",data={"confirmar":"yes"})
                    self.assertEqual(response.status_code,200)
                    self.assertEqual(response.headers["Cache-Control"],"no-store")
                    self.assertEqual(audit.call_count,1)
                response=client.post("/relatorios/dados/messages",data={"confirmar":"yes"})
                self.assertEqual(response.status_code,200)
                self.assertNotIn(b"HYPERLINK",response.data)
                response=client.post("/relatorios/dados/messages",data={"confirmar":"yes","incluir_texto":"yes","campanha":"1"})
                self.assertEqual(response.status_code,200)
                self.assertIn(b"HYPERLINK",response.data)
                with patch.object(export_audit.AdminUserService,"audit",side_effect=RuntimeError("audit unavailable")):
                    with self.assertRaises(RuntimeError):
                        client.post("/relatorios/dados/contacts",data={"confirmar":"yes"})
            c=connect()
            self.assertEqual(c.execute("SELECT COUNT(*) FROM admin_audit WHERE action='export_contacts'").fetchone()[0],1)
            details=[json.loads(r[0]) for r in c.execute("SELECT details FROM admin_audit WHERE action='export_messages' ORDER BY id")]
            self.assertEqual([d["include_body"] for d in details],[False,True])
            self.assertNotIn("HYPERLINK",str(details))
            c.execute("DELETE FROM admin_sessions"); c.commit(); c.close()
            with patch.object(views,"get_connection",connect), patch.object(export_audit,"get_connection",connect):
                self.assertEqual(client.post("/relatorios/dados/contacts",data={"confirmar":"yes"}).status_code,403)
