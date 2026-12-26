"""Testes em banco temporário, sem contas nem envios de produção."""

# Entrada padronizada: instala as proteções antes de importar a aplicação.
if __name__ == "__main__":
    from suporte_testes import executar_arquivo
    raise SystemExit(executar_arquivo(__file__))

import os
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from conasems.mensageria.admin_schema import ADMIN_SCHEMA
from conasems.mensageria.user_permissions_schema import DDL
from conasems.mensageria.services import user_management as u
from conasems.mensageria.services import inbox_replies as r
from conasems.mensageria.services import inbox_workflow as w
from conasems.mensageria.exceptions import MensageriaError
from werkzeug.security import generate_password_hash,check_password_hash

class Tests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path=Path(self.tmp.name)/"test.db"
        self.patch=patch.object(u,"get_connection",self.connect)
        self.patch.start()
        self.addCleanup(self.patch.stop)
        self.c=self.connect()
        self.addCleanup(self.c.close)
        self.c.executescript(ADMIN_SCHEMA+DDL+"""
            CREATE TABLE inbox_conversation_state(contact_id INTEGER PRIMARY KEY,
                assigned_user_id INTEGER REFERENCES admin_users(id),version INTEGER,updated_at TEXT);
        """)
        self.c.execute("""INSERT INTO admin_users(username,name,password_hash,role,created_at,updated_at)
            VALUES('admin','Admin',?,'admin','2026-12-21','2026-12-21')""",(generate_password_hash("initial-strong-123",method="scrypt"),))
        self.c.commit()

    def connect(self):
        c=sqlite3.connect(self.path)
        c.row_factory=sqlite3.Row
        c.execute("PRAGMA foreign_keys=ON")
        return c

    def create(self,role="operator",reply=True,actor=1):
        return u.create(actor,"atendente","Atendente","atendente@example.org",role,reply,"strong-password-123","strong-password-123")

    def test_create_permissions_and_password(self):
        i=self.create()
        item=u.users(self.c)[1]
        self.assertEqual(item["role"],"operator")
        self.assertNotIn("password_hash",item)
        self.assertTrue(item["reply_enabled"])
        self.assertTrue(check_password_hash(self.c.execute("SELECT password_hash FROM admin_users WHERE id=?",(i,)).fetchone()[0],"strong-password-123"))
        with self.assertRaises(MensageriaError): self.create(actor=i)
        with self.assertRaises(MensageriaError): self.create()
        with self.assertRaises(MensageriaError): self.create(role="viewer")

    def test_edit_revokes_session_and_owner(self):
        i=self.create()
        self.c.execute("INSERT INTO inbox_conversation_state VALUES(1,?,1,'old')",(i,))
        self.c.commit()
        u.edit(1,i,1,"Novo nome","", "viewer",True,False)
        item=self.c.execute("SELECT role,session_version FROM admin_users WHERE id=?",(i,)).fetchone()
        self.assertEqual(tuple(item),("viewer",2))
        self.assertIsNone(self.c.execute("SELECT assigned_user_id FROM inbox_conversation_state").fetchone()[0])
        self.assertIsNone(self.c.execute("SELECT 1 FROM admin_reply_permissions WHERE user_id=?",(i,)).fetchone())
        with self.assertRaises(MensageriaError): u.edit(1,i,1,"Novo nome","","operator",True,True)
        with self.assertRaises(MensageriaError): u.edit(1,1,1,"Admin","","viewer",True,False)
        with self.assertRaises(MensageriaError): u.edit(1,1,1,"Admin","","admin",False,False)

    def test_deactivation_and_reactivation(self):
        i=self.create()
        self.c.execute("INSERT INTO inbox_conversation_state VALUES(1,?,1,'old')",(i,))
        self.c.commit()
        old=next(item for item in u.users(self.c) if item["id"]==i)
        u.edit(1,i,old["session_version"],old["name"],old["email"],
               old["role"],False,True)
        inactive=next(item for item in u.users(self.c) if item["id"]==i)
        self.assertFalse(inactive["active"])
        self.assertFalse(inactive["reply_enabled"])
        self.assertEqual(inactive["session_version"],old["session_version"]+1)
        self.assertIsNone(self.c.execute("SELECT assigned_user_id FROM inbox_conversation_state").fetchone()[0])
        u.edit(1,i,inactive["session_version"],inactive["name"],inactive["email"],
               inactive["role"],True,False)
        restored=next(item for item in u.users(self.c) if item["id"]==i)
        self.assertTrue(restored["active"])
        self.assertFalse(restored["reply_enabled"])
        self.assertEqual(restored["username"],old["username"])
        self.assertEqual(restored["session_version"],inactive["session_version"]+1)
        self.assertEqual(self.c.execute("SELECT COUNT(*) FROM admin_audit WHERE action='update_user'").fetchone()[0],2)

    def test_password_reset(self):
        i=self.create()
        with self.assertRaises(MensageriaError): u.password(i,i,1,"new-password-123","new-password-123","errada")
        with self.assertRaises(MensageriaError): u.password(i,1,1,"new-password-123","new-password-123")
        u.password(1,i,1,"new-password-123","new-password-123")
        row=self.c.execute("SELECT password_hash,session_version FROM admin_users WHERE id=?",(i,)).fetchone()
        self.assertTrue(check_password_hash(row["password_hash"],"new-password-123"))
        self.assertEqual(row["session_version"],2)
        u.password(i,i,2,"other-password-123","other-password-123","new-password-123")

    def test_audit_atomic(self):
        self.c.execute("CREATE TRIGGER reject_audit BEFORE INSERT ON admin_audit BEGIN SELECT RAISE(ABORT,'audit'); END;")
        self.c.commit()
        with self.assertRaises(sqlite3.IntegrityError): self.create()
        self.assertEqual(self.c.execute("SELECT COUNT(*) FROM admin_users").fetchone()[0],1)
        self.assertEqual(self.c.execute("SELECT COUNT(*) FROM admin_reply_permissions").fetchone()[0],0)

    def test_reply_permission_and_owner(self):
        i=self.create(reply=False)
        with patch.dict(os.environ,{"MENSAGERIA_INBOX_REPLY_STAFF_ENABLED":"true"}):
            self.assertTrue(r.actor_gate(self.c,1,i))
            u.edit(1,i,1,"Atendente","","operator",True,True)
            with patch.object(w,"state",return_value={"workflow_status":"open","owner_id":i}):
                self.assertIsNone(r.actor_gate(self.c,1,i))
            with patch.object(w,"state",return_value={"workflow_status":"open","owner_id":None}):
                self.assertTrue(r.actor_gate(self.c,1,i))
            u.edit(1,i,2,"Atendente","","operator",True,False)
            self.assertTrue(r.actor_gate(self.c,1,i))

    def test_profile_partition(self):
        from conasems.mensageria.admin.permissions import ROLE_PERMISSIONS
        permissions=ROLE_PERMISSIONS["operator"]
        self.assertEqual(permissions,{"messages.view","messages.workflow","messages.reply","account.password"})
        self.assertNotIn("users.manage",ROLE_PERMISSIONS["manager"])
        self.assertIn("analytics.view",ROLE_PERMISSIONS["viewer"])

