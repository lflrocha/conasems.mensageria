"""Testes do MFA com SQLite, AES-GCM real e relógio controlado."""
if __name__ == "__main__":
    from suporte_testes import executar_arquivo
    raise SystemExit(executar_arquivo(__file__))

import base64
import json
import os
import secrets
import sqlite3
import tempfile
import threading
import unittest
from pathlib import Path

from conasems.mensageria.admin_schema import ADMIN_SCHEMA
from conasems.mensageria.exceptions import MensageriaError
from conasems.mensageria.mfa_schema import TABLES, migrate, missing_tables
from conasems.mensageria.services import mfa as m


class Tests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name)/"db.sqlite"
        self.time = 1800000000
        self.key = secrets.token_bytes(32)
        self.s = m.MFAService(self.audit,connect=self.connect,key=lambda:self.key,clock=lambda:self.time)
        c = self.connect()
        try:
            c.executescript(ADMIN_SCHEMA)
            for i,role in enumerate(("admin","manager","operator","viewer"),1):
                c.execute("""INSERT INTO admin_users(id,username,name,password_hash,role,created_at,updated_at)
                    VALUES(?,?,?,'test-password-hash',?,'test','test')""",(i,role,role,role))
            c.commit()
        finally:
            c.close()

    def connect(self):
        c=sqlite3.connect(self.path,timeout=5)
        c.row_factory=sqlite3.Row
        return c

    def audit(self,conn,action,outcome,user_id=None,username=None,ip_address=None,details=None):
        conn.execute("""INSERT INTO admin_audit(user_id,username,action,outcome,ip_address,details,created_at)
                        VALUES(?,?,?,?,?,?,?)""",(user_id,username,action,outcome,ip_address,json.dumps(details),"test"))

    def row(self,sql,args=()):
        c=self.connect()
        try:
            return c.execute(sql,args).fetchone()
        finally:
            c.close()

    def write(self,sql,args=()):
        c=self.connect()
        try:
            c.execute(sql,args)
            c.commit()
        finally:
            c.close()

    def user(self,i=1):
        return dict(self.row("SELECT * FROM admin_users WHERE id=?",(i,)))

    def start(self,i=1,force=False):
        return self.s.start(self.user(i),force_setup=force)["token"]

    def setup(self,i=1,force=False,reset_code=""):
        token=self.start(i,force)
        state=self.s.inspect(token)
        result=self.s.finish(token,m.totp(state["secret"],self.time//30),reset_code)
        self.assertIsNotNone(result)
        return result,state["secret"],token

    def test_rfc_6238_vectors(self):
        secret=base64.b32encode(b"12345678901234567890").decode()
        for ts,expected in [(59,"94287082"),(1111111109,"07081804"),(1111111111,"14050471"),
                            (1234567890,"89005924"),(2000000000,"69279037"),(20000000000,"65353130")]:
            self.assertEqual(m.totp(secret,ts//30,digits=8),expected)

    def test_required_profiles_and_viewer(self):
        for i in (1,2,3):
            self.assertIsNone(self.s.session_user(i,1,False))
            self.assertIsNone(self.s.session_user(i,1,True))
            self.assertIn("token",self.s.start(self.user(i)))
            self.assertIsNone(self.row("SELECT last_login_at FROM admin_users WHERE id=?",(i,))[0])
        result=self.s.start(self.user(4))
        self.assertFalse(result["verified"])
        self.assertIsNotNone(self.s.session_user(4,1,False))
        self.assertIsNone(self.s.session_user(4,1,True))

    def test_enrollment_and_encryption(self):
        result,secret,token=self.setup()
        self.assertTrue(result["verified"])
        self.assertEqual(result["user"]["session_version"],2)
        self.assertEqual(len(set(result["codes"])),10)
        self.assertNotIn("password_hash",result["user"])
        box=self.row("SELECT secret_box FROM admin_mfa_factors")[0]
        self.assertNotIn(secret,box)
        self.assertEqual(m.unseal(self.key,1,box),secret)
        with self.assertRaises(MensageriaError):
            m.unseal(secrets.token_bytes(32),1,box)
        with self.assertRaises(MensageriaError):
            m.unseal(self.key,2,box)
        self.assertNotIn(result["codes"][0],self.row("SELECT digest FROM admin_mfa_recovery")[0])
        self.assertIsNone(self.s.inspect(token))
        self.assertIsNone(self.s.session_user(1,1,True))
        self.assertIsNone(self.s.session_user(1,2,False))
        self.assertIsNotNone(self.s.session_user(1,2,True))
        self.assertEqual(self.s.status(1)[0]["recovery_count"],10)
        content=" ".join(map(str,self.row("SELECT GROUP_CONCAT(details) FROM admin_audit")))
        self.assertNotIn(secret,content)
        self.assertNotIn(result["codes"][0],content)

    def test_replay_and_expiry(self):
        _,secret,old=self.setup()
        code=m.totp(secret,self.time//30)
        token=self.start()
        self.assertIsNone(self.s.finish(token,code))
        self.time+=30
        self.assertTrue(self.s.finish(token,m.totp(secret,self.time//30))["verified"])
        self.assertIsNone(self.s.finish(old,code))
        token=self.start()
        self.time+=m.CHALLENGE_SECONDS
        self.assertIsNone(self.s.inspect(token))
        self.assertIsNone(self.s.finish(token,m.totp(secret,self.time//30)))

    def test_one_use_recovery(self):
        result,_,_=self.setup()
        code=result["codes"][0]
        token=self.start()
        self.assertTrue(self.s.finish(token,code.lower().replace("-",""))["verified"])
        self.assertEqual(self.s.status(1)[0]["recovery_count"],9)
        self.assertIsNone(self.s.finish(self.start(),code))

    def test_lock_persists_across_challenges(self):
        _,secret,_=self.setup()
        for _ in range(5):
            token=self.start()
            self.assertIsNone(self.s.finish(token,"invalid"))
        deadline=self.s.status(1)[0]["locked_until"]
        self.assertEqual(deadline,self.time+900)
        self.assertIsNone(self.s.start(self.user()))
        self.assertIsNone(self.s.finish(token,m.totp(secret,self.time//30)))
        self.time+=60
        self.assertIsNone(self.s.start(self.user()))
        self.assertEqual(self.s.status(1)[0]["locked_until"],deadline)
        self.time=deadline
        self.assertTrue(self.s.finish(self.start(),m.totp(secret,self.time//30))["verified"])
        self.assertIsNone(self.s.status(1)[0]["locked_until"])

    def test_new_challenge_supersedes_old_and_cancel(self):
        old=self.start()
        new=self.start()
        self.assertIsNone(self.s.inspect(old))
        self.assertIsNotNone(self.s.inspect(new))
        self.s.cancel(old)
        self.assertIsNotNone(self.s.inspect(new))
        self.s.cancel(new)
        self.assertIsNone(self.s.inspect(new))

    def test_password_change_and_role_change(self):
        token=self.start()
        state=self.s.inspect(token)
        self.write("UPDATE admin_users SET session_version=2 WHERE id=1")
        self.assertIsNone(self.s.finish(token,m.totp(state["secret"],self.time//30)))
        self.write("UPDATE admin_users SET role='manager',session_version=2 WHERE id=4")
        self.assertIsNone(self.s.session_user(4,2,False))
        token=self.start(4)
        self.write("UPDATE admin_users SET active=0 WHERE id=4")
        self.assertIsNone(self.s.inspect(token))

    def test_optional_viewer(self):
        self.assertFalse(self.s.start(self.user(4))["verified"])
        result,_,_=self.setup(4,force=True)
        self.assertTrue(result["verified"])
        self.assertIsNone(self.s.session_user(4,1,False))
        self.assertIsNone(self.s.session_user(4,2,False))
        self.assertIsNotNone(self.s.session_user(4,2,True))
        self.assertIn("token",self.s.start(self.user(4)))
        self.s.reset("viewer","maintenance",disable=True)
        self.assertIsNone(self.s.session_user(4,2,True))
        self.assertIsNotNone(self.s.session_user(4,3,False))
        with self.assertRaises(MensageriaError):
            self.s.reset("admin","maintenance",disable=True)

    def test_reset_requires_temporary_code(self):
        result,old_secret,_=self.setup()
        reset=self.s.reset("admin","maintenance")
        self.assertIsNone(self.s.session_user(1,2,True))
        self.assertEqual(self.s.status(1)[0]["recovery_count"],0)
        self.assertTrue(self.s.status(1)[0]["reset_pending"])
        token=self.start()
        state=self.s.inspect(token)
        self.assertTrue(state["reset"])
        new=m.totp(state["secret"],self.time//30)
        self.assertIsNone(self.s.finish(token,new,result["codes"][0]))
        self.assertIsNone(self.s.finish(token,new))
        final=self.s.finish(token,new,reset["code"])
        self.assertTrue(final["verified"])
        self.assertEqual(final["user"]["session_version"],4)
        self.assertNotEqual(state["secret"],old_secret)
        self.assertFalse(self.s.status(1)[0]["reset_pending"])
        self.assertIsNone(self.s.finish(token,new,reset["code"]))

    def test_reset_expiry_requires_terminal_reissue_even_for_viewer(self):
        self.setup(4,force=True)
        self.s.reset("viewer","maintenance")
        self.time+=m.RESET_SECONDS
        self.assertIsNone(self.s.start(self.user(4)))
        self.assertIsNone(self.s.session_user(4,3,False))
        reset=self.s.reset("viewer","maintenance")
        result,_,_=self.setup(4,reset_code=reset["code"])
        self.assertTrue(result["verified"])

    def test_concurrent_consumption(self):
        result,_,_=self.setup()
        token=self.start()
        barrier=threading.Barrier(2)
        outcomes=[]
        errors=[]
        def worker():
            try:
                barrier.wait(5)
                outcomes.append(self.s.finish(token,result["codes"][0]))
            except Exception as exc:
                errors.append(exc)
        threads=[threading.Thread(target=worker) for _ in range(2)]
        for t in threads:t.start()
        for t in threads:t.join(10)
        self.assertFalse(any(t.is_alive() for t in threads))
        self.assertEqual(errors,[])
        self.assertEqual(sum(x is not None for x in outcomes),1)
        self.assertEqual(self.s.status(1)[0]["recovery_count"],9)

    def test_audit_failure_rolls_back(self):
        result,_,_=self.setup()
        token=self.start()
        def broken(*args,**kwargs):
            raise RuntimeError("audit failure")
        failing=m.MFAService(broken,connect=self.connect,key=lambda:self.key,clock=lambda:self.time)
        with self.assertRaises(RuntimeError):
            failing.finish(token,result["codes"][0])
        self.assertEqual(self.s.status(1)[0]["recovery_count"],10)
        self.assertIsNotNone(self.s.inspect(token))
        self.assertTrue(self.s.finish(token,result["codes"][0])["verified"])

    def test_key_creation_and_migration(self):
        c=self.connect()
        try:
            self.assertFalse(missing_tables(c))
            for name in reversed(TABLES):
                c.execute(f"DROP TABLE {name}")
            c.commit()
            c.execute("BEGIN IMMEDIATE")
            self.assertEqual(migrate(c),sorted(TABLES))
            self.assertEqual(migrate(c),[])
            c.commit()
            keyfile=Path(self.tmp.name)/"mfa.key"
            self.assertTrue(m.prepare_key(c,keyfile))
            key=m.read_key(keyfile)
            self.assertFalse(m.prepare_key(c,keyfile))
            self.assertEqual(m.read_key(keyfile),key)
            self.assertEqual(keyfile.stat().st_mode & 0o777,0o600)
            os.chmod(keyfile,0o644)
            with self.assertRaises(MensageriaError):
                m.read_key(keyfile)
            os.chmod(keyfile,0o600)
            keyfile.unlink()
            self.setup()
            with self.assertRaises(MensageriaError):
                m.prepare_key(c,keyfile)
        finally:
            c.close()

    def test_missing_key_fails_closed(self):
        def missing():
            raise MensageriaError("missing key")
        s=m.MFAService(self.audit,connect=self.connect,key=missing,clock=lambda:self.time)
        with self.assertRaises(MensageriaError):
            s.start(self.user())
        self.assertIsNone(s.session_user(1,1,False))
        self.assertFalse(s.start(self.user(4))["verified"])

    def test_provisioning_uri(self):
        uri=m.provisioning_uri("lflrocha",m.new_secret())
        self.assertTrue(uri.startswith("otpauth://totp/Conasems%20Mensageria%3Alflrocha?"))
        self.assertIn("digits=6",uri)
        self.assertIn("period=30",uri)
