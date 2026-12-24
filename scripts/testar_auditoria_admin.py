"""Consulta de auditoria: banco isolado e nenhuma chamada externa."""

# Entrada padronizada: instala as proteções antes de importar a aplicação.
if __name__ == "__main__":
    from suporte_testes import executar_arquivo
    raise SystemExit(executar_arquivo(__file__))

import json
import sqlite3
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import patch
from conasems.mensageria.database import SCHEMA
from conasems.mensageria.services import admin_audit_view as audit
from conasems.mensageria.access_policy import role_allowed


class Tests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path=Path(self.tmp.name)/"test.sqlite"
        self.conn=self.connect()
        self.addCleanup(self.conn.close)
        self.conn.executescript(SCHEMA)
        self.conn.execute("""INSERT INTO admin_users(id,username,name,password_hash,role,created_at,updated_at)
            VALUES(1,'admin','Admin','unused','admin','test','test')""")
        self.conn.commit()

    def connect(self):
        c=sqlite3.connect(self.path)
        c.row_factory=sqlite3.Row
        return c

    def event(self,action="login",outcome="success",actor="admin",stamp="2026-12-23T14:00:00+00:00",details=None):
        self.conn.execute("""INSERT INTO admin_audit(username,action,outcome,created_at,details)
            VALUES(?,?,?,?,?)""",(actor,action,outcome,stamp,json.dumps(details)))
        self.conn.commit()

    def query(self,**kw):
        f=audit.read_filters({"inicio":"2026-12-23","fim":"2026-12-23",**kw},date(2026,12,23))
        return audit.listing(self.conn,f)

    def test_all_sources(self):
        self.event()
        for table,columns,values in [
            ("campaign_collection_audit","collection_id,action,previous_state,new_state,operator,reason,details,created_at",
             (7,"pause","open","paused","admin","test","{}", "2026-12-23T14:01:00+00:00")),
            ("campaign_audit","campaign_id,action,previous_status,new_status,operator,reason,created_at",
             (8,"approve","draft","ready","admin","test","2026-12-23T14:02:00+00:00")),
            ("financial_audit","entity_type,entity_id,action,operator,reason,created_at",
             ("rate",9,"create_rate","admin","test","2026-12-23T14:03:00+00:00")),
            ("dispatch_audit","campaign_id,recipient_id,action,operator,reason,created_at",
             (8,4,"recover_interrupted","admin","test","2026-12-23T14:04:00+00:00")),
            ("contact_delivery_actions","contact_id,action,reason_code,reason,previous_streak,operator,operator_id,created_at",
             (3,"block","manual","test",0,"admin",1,"2026-12-23T14:05:00+00:00")),
        ]:
            self.conn.execute(f"INSERT INTO {table}({columns}) VALUES({','.join('?' for _ in values)})",values)
        self.conn.commit()
        rows,p=self.query()
        self.assertEqual(p["total"],6)
        self.assertEqual([r["source"] for r in rows],
            ["contacts","dispatch","finance","campaigns","collections","admin"])
        self.assertEqual(self.query(origem="finance")[1]["total"],1)
        self.assertEqual(self.query(resultado="recorded")[1]["total"],5)
        self.assertEqual(self.query(operacao="aprovação")[1]["total"],1)

    def test_timezone_and_filters(self):
        self.event(stamp="2026-12-23T02:59:59+00:00")
        self.event(stamp="2026-12-23T03:00:00+00:00",actor="Gestor",outcome="failed")
        self.event(stamp="2026-12-24T02:59:59+00:00",actor="Gestor",outcome="failure")
        self.event(stamp="2026-12-24T03:00:00+00:00")
        self.assertEqual(self.query()[1]["total"],2)
        self.assertEqual(self.query(resultado="failure",responsavel="gestor")[1]["total"],2)
        self.assertEqual(self.query(responsavel="' OR 1=1 --")[1]["total"],0)

    def test_pagination_stable(self):
        for _ in range(61): self.event()
        a,p=self.query()
        b,q=self.query(page="2")
        self.assertEqual((len(a),len(b),p["total"],q["first"],q["last"]),(50,11,61,51,61))
        self.assertEqual(len({r["id"] for r in a+b}),61)
        self.assertEqual(self.query(page="999999")[1]["page"],2)

    def test_minimized_details_and_read_only(self):
        self.event(details={"contact_id":4,"records":10,"password":"SECRET","token":"SECRET",
                            "phone":"SECRET","reply_token":"SECRET","body":"SECRET","role":"operator"})
        before=self.conn.total_changes
        self.conn.execute("PRAGMA query_only=ON")
        rows,_=self.query()
        self.assertNotIn("SECRET",repr(rows))
        self.assertIn(("Contato",4),rows[0]["summary"])
        self.assertIn(("Perfil","Atendente"),rows[0]["summary"])
        self.assertEqual(self.conn.total_changes,before)

    def test_invalid_and_missing(self):
        for kw in ({"origem":"unknown"},{"fim":"2028-01-01"},{"inicio":"bad"},
                   {"resultado":"whatever"},{"page":"bad"}):
            with self.assertRaises(ValueError): self.query(**kw)
        self.conn.execute("DROP TABLE financial_audit")
        with self.assertRaises(ValueError): self.query()
        self.assertEqual(self.query(origem="admin")[1]["total"],0)

    def test_permission(self):
        self.assertTrue(role_allowed("admin","audit.view"))
        for role in ("manager","operator","viewer"):
            self.assertFalse(role_allowed(role,"audit.view"))

    def test_http_access(self):
        try:
            from flask import Flask,Blueprint
            from flask_login import LoginManager,UserMixin
        except ImportError:
            self.skipTest("Flask indisponível neste ambiente de desenvolvimento")
        from conasems.mensageria.admin.views import audit as views
        app=Flask(__name__)
        app.secret_key="test"
        lm=LoginManager(app)
        class User(UserMixin):
            def __init__(self,role):
                self.role=role
                self.id=1
                self.session_version=1
        @lm.user_loader
        def load(role): return User(role)
        bp=Blueprint("admin",__name__)
        views.register_audit(bp)
        app.register_blueprint(bp)
        client=app.test_client()
        route="/administracao/auditoria"
        with patch.object(views,"get_connection",self.connect),patch.object(views,"render_template",return_value="Auditoria"):
            self.assertEqual(client.get(route).status_code,401)
            for role in ("manager","operator","viewer","admin"):
                with client.session_transaction() as s:
                    s["_user_id"]=role
                    s["_fresh"]=True
                self.assertEqual(client.get(route).status_code,200 if role=="admin" else 403)
            self.assertEqual(client.post(route).status_code,405)
            self.conn.execute("UPDATE admin_users SET session_version=2 WHERE id=1")
            self.conn.commit()
            self.assertEqual(client.get(route).status_code,403)


