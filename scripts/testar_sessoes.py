"""Sessões reais em SQLite; relógio, dados e auditoria sintéticos."""
if __name__=="__main__":
    from suporte_testes import executar_arquivo
    raise SystemExit(executar_arquivo(__file__))

import json
import secrets
import sqlite3
import tempfile
import unittest
from pathlib import Path

from conasems.mensageria.admin_schema import ADMIN_SCHEMA
from conasems.mensageria.session_schema import migrate,missing_tables
from conasems.mensageria.exceptions import MensageriaError
from conasems.mensageria.services.admin_sessions import SessionService
from conasems.mensageria.services.mfa import MFAService,totp


class Tests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path=Path(self.tmp.name)/"test.db"
        self.now=1800000000
        self.service=SessionService(self.audit,connect=self.connect,clock=lambda:self.now,
                                    idle_minutes=5,absolute_minutes=10)
        key=secrets.token_bytes(32)
        self.mfa=MFAService(self.audit,connect=self.connect,clock=lambda:self.now,key=lambda:key)
        c=self.connect()
        try:
            c.executescript(ADMIN_SCHEMA)
            for i,role in enumerate(("admin","viewer","manager","viewer"),1):
                c.execute("""INSERT INTO admin_users(id,username,name,password_hash,role,created_at,updated_at)
                    VALUES(?,?,?,'synthetic',?,'test','test')""",(i,"user"+str(i),role,role))
            c.commit()
        finally:
            c.close()

    def connect(self):
        c=sqlite3.connect(self.path)
        c.row_factory=sqlite3.Row
        return c

    def audit(self,c,action,outcome,user_id=None,username=None,ip_address=None,details=None):
        c.execute("""INSERT INTO admin_audit(user_id,username,action,outcome,ip_address,details,created_at)
            VALUES(?,?,?,?,?,?,?)""",(user_id,username,action,outcome,ip_address,json.dumps(details),"test"))

    def db(self,sql,args=()):
        c=self.connect()
        try:
            cursor=c.execute(sql,args); rows=cursor.fetchall();c.commit();return rows
        finally:
            c.close()

    def start(self,i=2,enroll=False):
        user=dict(self.db("SELECT * FROM admin_users WHERE id=?",(i,))[0])
        result=self.mfa.start(user,force_setup=enroll)
        if "token" in result:
            token=result["token"]
            state=self.mfa.inspect(token)
            result=self.mfa.finish(token,totp(state["secret"],self.now//30))
        token=self.service.issue(result,"192.0.2.1")
        identity=f'{i}:{result["user"]["session_version"]}' + (":mfa" if result["verified"] else "")
        return token,identity

    def test_migration_idempotent(self):
        c=self.connect()
        try:
            c.execute("DROP TABLE admin_sessions")
            self.assertEqual(missing_tables(c),["admin_sessions"])
            c.execute("BEGIN IMMEDIATE")
            self.assertEqual(migrate(c),["admin_sessions"])
            self.assertEqual(migrate(c),[])
            c.rollback()
            self.assertEqual(missing_tables(c),["admin_sessions"])
        finally:c.close()

    def test_tokens_only_hash_and_correct_identity(self):
        token,identity=self.start()
        data=self.service.validate(token,identity)
        self.assertEqual(data["id"],2)
        row=self.db("SELECT * FROM admin_sessions")[0]
        self.assertNotIn(token,str(dict(row)))
        self.assertEqual(len(row["token_hash"]),64)
        self.assertIsNone(self.service.validate("bad",identity))
        self.assertIsNone(self.service.validate(token,"4:1"))
        self.assertIsNone(self.service.validate(token,"2:1:mfa"))
        self.assertIsNone(self.service.validate(row["token_hash"],identity))
        self.assertNotIn(token,str([dict(x) for x in self.db("SELECT * FROM admin_audit")]))

    def test_required_mfa(self):
        user=dict(self.db("SELECT * FROM admin_users WHERE id=1")[0])
        for verified in (True,False):
            with self.assertRaises(MensageriaError):
                self.service.issue({"user":user,"verified":verified})
        token,identity=self.start(1)
        self.assertTrue(self.service.validate(token,identity)["mfa_verified"])
        self.db("DELETE FROM admin_mfa_factors WHERE user_id=1")
        self.assertIsNone(self.service.validate(token,identity))

    def test_idle_boundary_and_background(self):
        token,identity=self.start()
        self.now+=299
        self.assertIsNotNone(self.service.validate(token,identity,touch=False))
        self.now+=1
        self.assertIsNone(self.service.validate(token,identity))
        self.assertEqual(self.service.cleanup(),0)

    def test_active_but_absolute_expires(self):
        token,identity=self.start()
        for _ in range(2):
            self.now+=250
            self.assertIsNotNone(self.service.validate(token,identity))
        self.now+=100
        self.assertIsNone(self.service.validate(token,identity))

    def test_activity_throttle(self):
        token,identity=self.start()
        self.now+=29
        self.assertIsNotNone(self.service.validate(token,identity))
        self.assertEqual(self.db("SELECT last_seen FROM admin_sessions")[0][0],self.now-29)
        self.now+=1
        self.assertIsNotNone(self.service.validate(token,identity))
        self.assertEqual(self.db("SELECT last_seen FROM admin_sessions")[0][0],self.now)

    def test_logout_and_copied_token(self):
        a,ai=self.start()
        b,bi=self.start()
        self.assertNotEqual(a,b)
        self.service.logout(a)
        self.assertIsNone(self.service.validate(a,ai))
        self.assertIsNotNone(self.service.validate(b,bi))
        self.assertEqual(len(self.db("SELECT id FROM admin_sessions")),1)

    def test_own_others_and_cross_account(self):
        a,ai=self.start()
        b,bi=self.start()
        x,xi=self.start(4)
        _,items=self.service.list(x)
        with self.assertRaises(MensageriaError):self.service.list(a,target=4)
        with self.assertRaises(MensageriaError):self.service.revoke(a,target=4,all_target=True)
        self.assertEqual(self.service.revoke(a,session_id=items[0]["id"]),(0,False))
        self.assertEqual(self.service.revoke(a,others=True),(1,False))
        self.assertIsNotNone(self.service.validate(a,ai))
        self.assertIsNone(self.service.validate(b,bi))
        self.assertIsNotNone(self.service.validate(x,xi))
        _,items=self.service.list(a)
        self.assertEqual(len(items),1)
        self.assertTrue(items[0]["current"])
        self.assertNotIn("token_hash",items[0])
        self.assertEqual(self.service.revoke(a,session_id=items[0]["id"]),(1,True))
        self.assertIsNone(self.service.validate(a,ai))

    def test_admin_revoke_all_and_pending(self):
        a,ai=self.start(1)
        x,xi=self.start(2)
        y,yi=self.start(2)
        user=dict(self.db("SELECT * FROM admin_users WHERE id=2")[0])
        challenge=self.mfa.start(user,force_setup=True)["token"]
        self.assertEqual(self.service.revoke(a,target=2,all_target=True),(2,False))
        self.assertIsNone(self.service.validate(x,xi))
        self.assertIsNone(self.service.validate(y,yi))
        self.assertIsNone(self.mfa.inspect(challenge))
        self.assertIsNotNone(self.service.validate(a,ai))

    def test_version_changes_and_deactivation(self):
        token,identity=self.start()
        self.db("UPDATE admin_users SET session_version=2 WHERE id=2")
        self.assertIsNone(self.service.validate(token,identity))
        token,identity=self.start()
        self.db("UPDATE admin_users SET active=0 WHERE id=2")
        self.assertIsNone(self.service.validate(token,identity))

    def test_optional_mfa_invalidates_legacy_session(self):
        a,ai=self.start()
        b,bi=self.start(2,enroll=True)
        self.assertIsNone(self.service.validate(a,ai))
        self.assertIsNotNone(self.service.validate(b,bi))
        self.mfa.reset("user2","local")
        self.assertIsNone(self.service.validate(b,bi))

    def test_cli_revoke_preserves_mfa(self):
        token,identity=self.start(1)
        self.assertEqual(self.service.terminal_revoke("user1","operador"),1)
        self.assertIsNone(self.service.validate(token,identity))
        self.assertTrue(self.mfa.status(1)[0]["enrolled"])
        self.assertEqual(self.mfa.status(1)[0]["recovery_count"],10)

    def test_audit_failure_rolls_back(self):
        a,ai=self.start()
        self.service.audit=lambda *a,**kw: (_ for _ in ()).throw(RuntimeError("test"))
        with self.assertRaises(RuntimeError):self.service.logout(a)
        self.assertIsNotNone(self.service.validate(a,ai))

    def test_stale_authentication_result_not_issued(self):
        result=self.mfa.start(dict(self.db("SELECT * FROM admin_users WHERE id=2")[0]))
        self.db("UPDATE admin_users SET session_version=2 WHERE id=2")
        with self.assertRaises(MensageriaError): self.service.issue(result)
        self.assertEqual(self.db("SELECT id FROM admin_sessions"),[])

    def test_config_extension_never_renews_old_limits(self):
        token,identity=self.start()
        extended=SessionService(self.audit,connect=self.connect,clock=lambda:self.now,
                                idle_minutes=10,absolute_minutes=20)
        self.now+=300
        self.assertIsNone(extended.validate(token,identity))
        self.assertEqual(self.db("SELECT id FROM admin_sessions"),[])
        self.now-=100
        self.assertIsNone(extended.validate(token,identity))
