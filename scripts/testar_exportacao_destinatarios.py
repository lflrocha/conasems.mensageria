"""Dados sintéticos; não acessa produção."""

# Entrada padronizada: instala as proteções antes de importar a aplicação.
if __name__ == "__main__":
    from suporte_testes import executar_arquivo
    raise SystemExit(executar_arquivo(__file__))

import csv
import io
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from conasems.mensageria.services.recipient_exports import recipients_csv, campaign_info
from conasems.mensageria.services import export_audit
from conasems.mensageria.services.admin_sessions import SessionService
from conasems.mensageria.admin_schema import ADMIN_SCHEMA

class Tests(unittest.TestCase):
    def setUp(self):
        self.c=sqlite3.connect(":memory:")
        self.c.row_factory=sqlite3.Row
        self.c.executescript("""
        CREATE TABLE campaign_collections(id INTEGER PRIMARY KEY,name TEXT);
        CREATE TABLE campaign_collection_sets(campaign_id INTEGER,collection_id INTEGER,label TEXT);
        CREATE TABLE campaign_recipients(id INTEGER PRIMARY KEY,campaign_id INTEGER,contact_id INTEGER,
            status TEXT,attempts INTEGER,message_id INTEGER,last_attempt_at TEXT,error_code TEXT,error_message TEXT);
        CREATE TABLE contacts(id INTEGER PRIMARY KEY,name TEXT,phone TEXT,wa_id TEXT);
        CREATE TABLE messages(id INTEGER PRIMARY KEY,contact_id INTEGER,direction TEXT);
        CREATE TABLE message_status(id INTEGER PRIMARY KEY,message_id INTEGER,status TEXT,event_at TEXT,
            error_code TEXT,error_message TEXT);
        INSERT INTO campaign_collections VALUES(1,'Campanha A'),(2,'Outra campanha');
        INSERT INTO campaign_collection_sets VALUES(3,1,'Manhã'),(4,1,'Tarde'),(5,2,'Outro');
        INSERT INTO contacts VALUES(1,'=1+1','5511999999999','1'),(2,'Bia','5521999999999','2'),
            (3,'Ana',NULL,'5531999999999'),(4,'Pedro','5541999999999','4'),(5,'Eva','5551999999999','5');
        INSERT INTO campaign_recipients VALUES
            (1,3,1,'read',1,11,'2026-12-17T14:00:00+00:00',NULL,NULL),
            (2,3,2,'delivered',1,12,NULL,NULL,NULL),
            (3,3,3,'failed',1,13,NULL,NULL,NULL),
            (4,4,4,'sent',1,14,NULL,NULL,NULL),
            (5,4,5,'queued',0,NULL,NULL,NULL,NULL),
            (6,4,1,'failed',1,15,NULL,'999','Erro atual'),
            (7,5,1,'read',1,16,NULL,NULL,NULL);
        INSERT INTO messages VALUES(11,1,'outbound'),(12,2,'outbound'),(13,3,'outbound'),
            (14,4,'outbound'),(15,1,'outbound'),(16,1,'outbound');
        INSERT INTO message_status VALUES
            (1,11,'sent','2026-12-17T14:00:02+00:00',NULL,NULL),
            (2,11,'read','2026-12-17T14:05:00+00:00',NULL,NULL),
            (3,11,'read','2026-12-17T14:07:00+00:00',NULL,NULL),
            (4,12,'delivered','2026-12-17T15:00:00+00:00',NULL,NULL),
            (5,13,'failed','2026-12-17T15:10:00+00:00','131026','Undeliverable'),
            (6,15,'delivered','2026-12-17T16:00:00+00:00',NULL,NULL),
            (7,16,'read','2026-12-17T17:00:00+00:00',NULL,NULL);
        """)
        self.c.executescript(ADMIN_SCHEMA)
        self.c.execute("""INSERT INTO admin_users(id,username,name,password_hash,role,created_at,updated_at)
                          VALUES(1,'manager','Gestor','unused','manager','test','test')""")
        self.c.execute("INSERT INTO admin_mfa_factors VALUES(1,'synthetic',0,0)")
        self.c.commit()
        self.c.execute("PRAGMA query_only=ON")
    def tearDown(self):
        self.c.close()
    def export(self,**kw):
        data,n=recipients_csv(self.c,1,**kw)
        self.assertTrue(data.startswith(b"\xef\xbb\xbf"))
        rows=list(csv.DictReader(io.StringIO(data.decode("utf-8-sig")),delimiter=";"))
        self.assertEqual(n,len(rows))
        return rows
    def test_all_and_events(self):
        rows=self.export()
        self.assertEqual(len(rows),6)
        r=rows[0]
        self.assertEqual(r["Nome"],"'=1+1")
        self.assertEqual(r["Entrega"],"Sim")
        self.assertEqual(r["Leitura"],"Sim")
        self.assertEqual(r["Envio confirmado (Brasília)"],"17/12/2026 11:00:02")
        self.assertEqual(r["Entrega confirmada (Brasília)"],"")
        self.assertEqual(r["Leitura confirmada (Brasília)"],"17/12/2026 11:05:00")
        self.assertEqual(rows[1]["Leitura"],"Não confirmada")
        self.assertEqual(rows[2]["Telefone"],"5531999999999")
        self.assertEqual(rows[2]["Entrega"],"Falha")
        self.assertEqual(rows[2]["Código do erro atual"],"131026")
        self.assertEqual(rows[3]["Entrega"],"Não confirmada")
        self.assertEqual(rows[4]["Entrega"],"Não enviada")
        self.assertEqual(rows[5]["Entrega"],"Sim")
        self.assertEqual(rows[5]["Situação atual"],"Falha")
        self.assertEqual(rows[5]["Código do erro atual"],"999")
    def test_filters(self):
        self.assertEqual(len(self.export(set_id=3)),3)
        self.assertEqual(len(self.export(status_filter="entregues")),3)
        self.assertEqual(len(self.export(status_filter="lidas")),1)
        self.assertEqual(len(self.export(status_filter="entregues_sem_leitura")),2)
        self.assertEqual(len(self.export(status_filter="sem_entrega")),3)
        self.assertEqual(len(self.export(status_filter="failed")),2)
        with self.assertRaises(ValueError): self.export(set_id=5)
        with self.assertRaises(ValueError): self.export(status_filter="X")
        with self.assertRaises(ValueError): recipients_csv(self.c,999)
    def test_no_writes(self):
        before=self.c.total_changes
        self.export()
        self.assertEqual(self.c.total_changes,before)
        self.assertEqual(len(campaign_info(self.c,1)["sets"]),2)
    def test_routes_permissions_and_audit(self):
        try:
            from flask import Flask, Blueprint
            from flask_login import LoginManager, UserMixin
        except ImportError:
            self.skipTest("Flask indisponível neste ambiente de desenvolvimento")
        from conasems.mensageria.admin.views import reports as views
        with tempfile.TemporaryDirectory() as td:
            path=str(Path(td)/"test.sqlite")
            target=sqlite3.connect(path)
            self.c.backup(target)
            target.close()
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
            url="/relatorios/destinatarios/1"
            def login(role):
                with client.session_transaction() as s:
                    s["_user_id"]=role; s["_fresh"]=True; s["admin_session_token"]=token
            with patch.object(views,"get_connection",connect), patch.object(export_audit,"get_connection",connect):
                self.assertEqual(client.post(url).status_code,401)
                for role in ("viewer","operator"):
                    login(role)
                    self.assertEqual(client.get(url).status_code,403)
                    self.assertEqual(client.post(url,data={"confirmar":"yes"}).status_code,403)
                login("manager")
                self.assertEqual(client.post(url).status_code,400)
                response=client.post(url,data={"confirmar":"yes","conjunto":"3","situacao":"failed"})
                self.assertEqual(response.status_code,200)
                self.assertIn(b"131026",response.data)
                self.assertEqual(response.headers["Cache-Control"],"no-store")
                with patch.object(export_audit.AdminUserService,"audit",side_effect=RuntimeError("audit unavailable")):
                    with self.assertRaises(RuntimeError):
                        client.post(url,data={"confirmar":"yes"})
            c=connect()
            self.assertEqual(c.execute("SELECT COUNT(*) FROM admin_audit WHERE action='export_campaign_recipients'").fetchone()[0],1)
            c.close()
