"""Política de acesso e auditoria de exportações, sem banco de produção."""

# Entrada padronizada: instala as proteções antes de importar a aplicação.
if __name__ == "__main__":
    from suporte_testes import executar_arquivo
    raise SystemExit(executar_arquivo(__file__))

import json
import re
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from conasems.mensageria.access_policy import (
    GROUPS, KNOWN, ADMIN_ONLY, ROLE_PERMISSIONS, role_allowed, export_allowed,
    EXPORT_REQUIREMENTS,
)
from conasems.mensageria.admin_schema import ADMIN_SCHEMA
from conasems.mensageria.exceptions import MensageriaError
from conasems.mensageria.services import export_audit
from conasems.mensageria.services.admin_sessions import SessionService


class PolicyTests(unittest.TestCase):
    def test_catalog(self):
        keys=[key for _,rows in GROUPS for key,_ in rows]
        self.assertEqual(len(keys),len(KNOWN))
        self.assertEqual(ROLE_PERMISSIONS["admin"],KNOWN)
        self.assertFalse(role_allowed("admin","unknown.permission"))
        self.assertFalse(role_allowed("unknown","dashboard.view"))
        for kind in EXPORT_REQUIREMENTS:
            self.assertTrue(export_allowed("admin",kind))
        self.assertFalse(export_allowed("admin","unknown"))

    def test_profiles(self):
        self.assertEqual(ROLE_PERMISSIONS["operator"],
            {"messages.view","messages.workflow","messages.reply","account.password"})
        self.assertEqual(ROLE_PERMISSIONS["viewer"],
            {"dashboard.view","analytics.view","reports.view","account.password"})
        for role in ("operator","viewer","manager"):
            self.assertFalse(ADMIN_ONLY & ROLE_PERMISSIONS[role])
        for role in ("operator","viewer"):
            for kind in ("contacts","messages","recipients","set_recipients","quality","quality_errors"):
                self.assertFalse(export_allowed(role,kind))
        for kind in EXPORT_REQUIREMENTS:
            self.assertTrue(export_allowed("manager",kind))
        self.assertTrue(export_allowed("viewer","campaigns"))
        self.assertTrue(export_allowed("viewer","sets"))
        self.assertFalse(export_allowed("operator","campaigns"))

    def test_http_permissions(self):
        try:
            from flask import Flask, Blueprint
            from flask_login import LoginManager, UserMixin
        except ImportError:
            self.skipTest("Flask indisponível neste ambiente de desenvolvimento")
        from conasems.mensageria.admin.permissions import permission_required, can_export
        app=Flask(__name__)
        app.secret_key="synthetic-test"
        lm=LoginManager(app)
        class User(UserMixin):
            def __init__(self,role):
                self.id=role
                self.role=role
        @lm.user_loader
        def load(role):
            return User(role)
        bp=Blueprint("test",__name__)
        @bp.get("/users")
        @permission_required("users.manage")
        def users():
            return "ok"
        @bp.get("/personal")
        @permission_required("reports.personal.export")
        def personal():
            return "ok"
        app.register_blueprint(bp)
        client=app.test_client()
        self.assertEqual(client.get("/users").status_code,401)
        for role in ROLE_PERMISSIONS:
            with client.session_transaction() as session:
                session["_user_id"]=role
                session["_fresh"]=True
            self.assertEqual(client.get("/users").status_code,200 if role=="admin" else 403)
            self.assertEqual(client.get("/personal").status_code,200 if role in ("admin","manager") else 403)
            self.assertEqual(can_export(User(role),"contacts"),role in ("admin","manager"))

    def test_catalog_covers_interface(self):
        directory=Path(__file__).resolve().parents[1]/"src/conasems/mensageria/admin"
        pattern=r"""['"]((?:dashboard|analytics|reports|audit|campaigns|contacts|groups|templates|messages|finance|operation|occurrences|users|account)\.[a-z_]+(?:\.[a-z_]+)?)['"]"""
        found=set()
        for path in directory.rglob("*"):
            if path.suffix in (".py",".html"):
                found.update(re.findall(pattern,path.read_text(encoding="utf-8")))
        self.assertFalse(found-KNOWN,found-KNOWN)


class AuditTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path=Path(tmp.name)/"test.db"
        self.conn=self.connect()
        self.addCleanup(self.conn.close)
        self.conn.executescript(ADMIN_SCHEMA)
        self.conn.execute("""INSERT INTO admin_users
            (username,name,password_hash,role,created_at,updated_at)
            VALUES ('gestor','Gestor','unused','manager','test','test')""")
        self.conn.execute("INSERT INTO admin_mfa_factors VALUES(1,'synthetic',0,0)")
        self.conn.commit()
        self.sessions=SessionService(export_audit.AdminUserService.audit,connect=self.connect)
        self.token=self.sessions.issue({"user":{"id":1,"session_version":1},"verified":True})
        self.conn.execute("DELETE FROM admin_audit")
        self.conn.commit()
        p=patch.object(export_audit,"get_connection",self.connect)
        p.start()
        self.addCleanup(p.stop)

    def connect(self):
        conn=sqlite3.connect(self.path)
        conn.row_factory=sqlite3.Row
        return conn

    def record(self,version=1):
        export_audit.record("quality",1,version,"export_contact_quality",
                            {"records":3,"filter":"todos"},"127.0.0.1",token=self.token)

    def test_success(self):
        self.record()
        row=self.conn.execute("SELECT * FROM admin_audit").fetchone()
        self.assertEqual(row["username"],"gestor")
        self.assertEqual(row["action"],"export_contact_quality")
        self.assertEqual(json.loads(row["details"]),{"records":3,"filter":"todos"})

    def test_downgrade_or_stale_session(self):
        with self.assertRaises(MensageriaError):
            self.record(2)
        for profile in ("viewer","operator"):
            self.conn.execute("UPDATE admin_users SET role=?",(profile,))
            self.conn.commit()
            with self.assertRaises(MensageriaError):
                self.record()
        self.conn.execute("UPDATE admin_users SET role='manager',active=0")
        self.conn.commit()
        with self.assertRaises(MensageriaError):
            self.record()
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM admin_audit").fetchone()[0],0)

    def test_audit_failure(self):
        self.conn.execute("""CREATE TRIGGER reject_audit BEFORE INSERT ON admin_audit
            BEGIN SELECT RAISE(ABORT,'test'); END""")
        self.conn.commit()
        with self.assertRaises(sqlite3.IntegrityError):
            self.record()
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM admin_audit").fetchone()[0],0)

    def test_revoked_session(self):
        self.conn.execute("DELETE FROM admin_sessions")
        self.conn.commit()
        with self.assertRaises(MensageriaError):
            self.record()
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM admin_audit").fetchone()[0],0)

    def test_expired_session(self):
        self.conn.execute("UPDATE admin_sessions SET last_seen=0")
        self.conn.commit()
        with self.assertRaises(MensageriaError):
            self.record()

    def test_missing_or_wrong_token(self):
        for token in (None, "", "invalid"):
            with self.assertRaises(MensageriaError):
                export_audit.record("quality",1,1,"export_contact_quality",{"records":3},token=token)

    def test_mfa_removed(self):
        self.conn.execute("DELETE FROM admin_mfa_factors")
        self.conn.commit()
        with self.assertRaises(MensageriaError):
            self.record()
