"""Serviço: SQLite real, AES-GCM real, e-mail sintético, sem rede."""
if __name__ == "__main__":
    from suporte_testes import executar_arquivo
    raise SystemExit(executar_arquivo(__file__))

import os
from pathlib import Path
import re
import sqlite3
import tempfile
import unittest

from conasems.mensageria.admin_schema import ADMIN_SCHEMA
from conasems.mensageria.password_reset_schema import migrate, missing_tables
from conasems.mensageria.services.password_reset import ResetService, TTL, configured_origin
from conasems.mensageria.services.smtp_service import EmailError
from conasems.mensageria.exceptions import MensageriaError


class Tests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path=Path(self.tmp.name)/"test.sqlite"
        self.t=1800000000
        self.env={"MENSAGERIA_PASSWORD_RESET_ENABLED":"true","MENSAGERIA_SMTP_ENABLED":"true",
                  "MENSAGERIA_ADMIN_SECRET_KEY":"k"*96,"MENSAGERIA_PUBLIC_BASE_URL":"https://mensageria.example.test"}
        self.sent=[]
        self.error=None
        self.service=ResetService(connect=self.connect,clock=lambda:self.t,environ=self.env,
                                  hash_password=lambda p:"synthetic-hash:"+p,audit=self.audit)
        with self.connect() as c:
            c.executescript(ADMIN_SCHEMA)
            c.execute("""INSERT INTO admin_users(id,username,name,email,password_hash,role,active,created_at,updated_at)
                      VALUES(1,'admin.test','Admin','admin@example.test','old','admin',1,'test','test')""")
            c.execute("""INSERT INTO admin_users(id,username,name,email,password_hash,role,active,created_at,updated_at)
                      VALUES(2,'inactive.test','Inactive','inactive@example.test','old','viewer',0,'test','test')""")
            c.execute("""INSERT INTO admin_users(id,username,name,password_hash,role,active,created_at,updated_at)
                      VALUES(3,'noemail.test','No Email','old','viewer',1,'test','test')""")
            c.execute("INSERT INTO admin_mfa_factors VALUES(1,'box',12,1)")
            c.execute("INSERT INTO admin_mfa_recovery VALUES(1,'recovery')")
            c.execute("INSERT INTO admin_mfa_attempts VALUES(1,'[]',999)")
            c.execute("INSERT INTO admin_mfa_resets VALUES(1,'reset',999)")
            c.execute("INSERT INTO admin_mfa_challenges VALUES(1,'challenge',1,'verify',NULL,9999999999)")
            c.execute("INSERT INTO admin_sessions(user_id,token_hash,session_version,mfa_verified,created_at,last_seen,idle_seconds,absolute_seconds) VALUES(1,'session',1,1,1,1,60,60)")
        c.close()

    def connect(self):
        c=sqlite3.connect(self.path)
        c.row_factory=sqlite3.Row
        return c

    def audit(self,c,action,outcome,user_id=None,username=None,ip_address=None):
        c.execute("""INSERT INTO admin_audit(action,outcome,user_id,username,ip_address,created_at)
                    VALUES(?,?,?,?,?,'test')""",(action,outcome,user_id,username,ip_address))

    def rows(self,query):
        c=self.connect()
        try: return [tuple(r) for r in c.execute(query)]
        finally: c.close()

    def send(self,to,subject,body):
        self.sent.append((to,subject,body))
        if self.error: raise self.error
        return {"status":"aceito"}

    def request(self):
        self.service.request("admin.test","192.0.2.1")
        return self.rows("SELECT state,sealed_token,token_digest FROM admin_password_resets")[0]

    def deliver(self):
        self.assertEqual(self.service.deliver_one(self.send),"sent")
        return re.search(r"token=([0-9a-f]{64})",self.sent[-1][2]).group(1)

    def token(self):
        self.request()
        return self.deliver()

    def test_migration_is_idempotent(self):
        with self.connect() as c:
            c.execute("DROP TABLE admin_password_resets")
            c.execute("DROP TABLE admin_password_reset_limits")
            self.assertEqual(len(missing_tables(c)),2)
            self.assertEqual(len(migrate(c)),2)
            self.assertEqual(migrate(c),[])
        c.close()
        self.assertEqual(self.rows("SELECT COUNT(*) FROM admin_users"),[(3,)])

    def test_unknown_inactive_missing_mail_no_queue(self):
        for username in ("ghost.test","inactive.test","noemail.test","bad@x.test"):
            self.assertIsNone(self.service.request(username,"192.0.2.1"))
        self.assertEqual(self.rows("SELECT COUNT(*) FROM admin_password_resets"),[(0,)])
        self.assertEqual(self.service.deliver_one(self.send),"idle")
        self.assertEqual(self.sent,[])

    def test_email_only_to_registered_account_ciphertext_erased(self):
        state,sealed,digest=self.request()
        self.assertEqual(state,"queued")
        self.assertTrue(sealed)
        self.assertTrue(digest)
        self.assertEqual(self.sent,[])
        token=self.deliver()
        self.assertNotIn(token,sealed+digest)
        self.assertEqual(self.rows("SELECT state,sealed_token FROM admin_password_resets"),[("sent",None)])
        self.assertEqual(self.sent[0][0],"admin@example.test")
        self.assertIn("https://mensageria.example.test/admin/redefinir-senha?",self.sent[0][2])
        self.assertTrue(self.service.valid(token))
        self.assertEqual(self.service.deliver_one(self.send),"idle")
        self.assertEqual(len(self.sent),1)

    def test_single_use_preserves_mfa_revokes_sessions(self):
        token=self.token()
        factors=self.rows("SELECT * FROM admin_mfa_factors")
        recovery=self.rows("SELECT * FROM admin_mfa_recovery")
        resets=self.rows("SELECT * FROM admin_mfa_resets")
        attempts=self.rows("SELECT * FROM admin_mfa_attempts")
        self.assertTrue(self.service.consume(token,"new-password-123","new-password-123","192.0.2.1"))
        self.assertFalse(self.service.valid(token))
        self.assertFalse(self.service.consume(token,"second-password-123","second-password-123","192.0.2.1"))
        self.assertEqual(self.rows("SELECT password_hash,session_version FROM admin_users WHERE id=1"),[("synthetic-hash:new-password-123",2)])
        for table,original in (("admin_mfa_factors",factors),("admin_mfa_recovery",recovery),("admin_mfa_resets",resets),("admin_mfa_attempts",attempts)):
            self.assertEqual(self.rows("SELECT * FROM "+table),original)
        self.assertEqual(self.rows("SELECT * FROM admin_sessions"),[])
        self.assertEqual(self.rows("SELECT * FROM admin_mfa_challenges"),[])
        self.assertEqual(self.rows("SELECT token_digest,sealed_token,state FROM admin_password_resets"),[(None,None,"used")])
        self.assertEqual(self.rows("SELECT COUNT(*) FROM admin_audit WHERE action='password_reset_complete'"),[(1,)])

    def test_bad_password_does_not_consume(self):
        token=self.token()
        for password,confirm in (("short","short"),("a"*129,"a"*129),("valid-password","different-password")):
            with self.assertRaises(MensageriaError): self.service.consume(token,password,confirm)
        self.assertTrue(self.service.valid(token))

    def test_repeat_does_not_replace_live_token(self):
        token=self.token()
        self.t+=301
        self.request()
        self.assertTrue(self.service.valid(token))
        self.assertEqual(self.service.deliver_one(self.send),"idle")
        self.assertEqual(len(self.sent),1)

    def test_expiry_exact_and_new_request(self):
        token=self.token()
        self.t+=TTL
        self.assertFalse(self.service.valid(token))
        self.assertFalse(self.service.consume(token,"new-password-123","new-password-123"))
        self.request()
        new=self.deliver()
        self.assertNotEqual(token,new)

    def test_email_change_version_and_deactivation(self):
        token=self.token()
        with self.connect() as c:
            c.execute("UPDATE admin_users SET email='changed@example.test',session_version=session_version+1 WHERE id=1")
        c.close()
        self.assertFalse(self.service.valid(token))
        self.service.request("admin.test","192.0.2.2")
        with self.connect() as c:
            c.execute("UPDATE admin_users SET active=0,session_version=session_version+1 WHERE id=1")
        c.close()
        self.assertEqual(self.service.deliver_one(self.send),"cancelled")
        self.assertEqual(len(self.sent),1)

    def test_known_and_uncertain_failures_are_not_retried(self):
        self.request()
        self.error=EmailError("recusado","SECRET_MARKER")
        self.assertEqual(self.service.deliver_one(self.send),"failed")
        self.assertEqual(self.rows("SELECT token_digest,sealed_token FROM admin_password_resets"),[(None,None)])
        self.assertEqual(self.service.deliver_one(self.send),"idle")
        self.t+=301
        self.request()
        self.error=EmailError("incerto","SECRET_MARKER",uncertain=True)
        self.assertEqual(self.service.deliver_one(self.send),"uncertain")
        token=re.search(r"token=([0-9a-f]{64})",self.sent[-1][2]).group(1)
        self.assertTrue(self.service.valid(token))
        self.assertEqual(self.service.deliver_one(self.send),"idle")
        self.assertNotIn("SECRET_MARKER",str(self.rows("SELECT * FROM admin_audit")))

    def test_claim_interrupted_not_retried_and_crypto_tamper(self):
        self.request()
        item=self.service.claim()
        self.assertIsNotNone(item)
        self.assertTrue(self.service.valid(item["token"]))
        self.assertEqual(self.service.deliver_one(self.send),"idle")
        self.t+=TTL
        self.request()
        with self.connect() as c:
            c.execute("UPDATE admin_password_resets SET sealed_token='bad'")
        c.close()
        self.assertEqual(self.service.deliver_one(self.send),"failed")
        self.assertEqual(self.sent,[])

    def test_ip_and_global_throttle_bound_rows(self):
        for _ in range(5):
            self.service.request("unknown.test","192.0.2.1")
        self.service.request("admin.test","192.0.2.1")
        self.assertEqual(self.rows("SELECT * FROM admin_password_resets"),[])
        for i in range(100):
            self.service.request("unknown.test","192.0.3."+str(i))
        self.service.request("admin.test","192.0.2.2")
        self.assertEqual(self.rows("SELECT COUNT(*) FROM admin_password_resets"),[(0,)])
        self.assertLessEqual(self.rows("SELECT COUNT(*) FROM admin_password_reset_limits")[0][0],31)

    def test_disabled_recovery_hold_and_origin(self):
        self.env["MENSAGERIA_PASSWORD_RESET_ENABLED"]="false"
        self.service.request("admin.test")
        self.assertEqual(self.service.deliver_one(self.send),"disabled")
        self.env["MENSAGERIA_PASSWORD_RESET_ENABLED"]="true"
        with self.connect() as c:
            c.execute("CREATE TABLE recovery_dispatch_hold (id INTEGER)")
            c.execute("INSERT INTO recovery_dispatch_hold VALUES(1)")
        c.close()
        self.service.request("admin.test")
        self.assertEqual(self.service.deliver_one(self.send),"idle")
        for bad in ("http://example.test","https://a.test@evil.test","https://a.test/path","https://a.test?x=1","https://example.test:443"):
            with self.assertRaises(MensageriaError): configured_origin(bad)
        self.assertEqual(self.rows("SELECT * FROM admin_password_resets"),[])

    def test_finish_revalidates_after_hash_and_audit_rollback(self):
        token=self.token()
        def hash_changed(p):
            with self.connect() as c:
                c.execute("UPDATE admin_users SET session_version=session_version+1 WHERE id=1")
            c.close()
            return "never-applied"
        self.service.hash_password=hash_changed
        self.assertFalse(self.service.consume(token,"new-password-123","new-password-123"))
        self.assertEqual(self.rows("SELECT password_hash FROM admin_users WHERE id=1"),[("old",)])
        self.service.request("admin.test","192.0.2.2")
        second=self.deliver()
        self.service.hash_password=lambda p:"newhash"
        def failure(*a): raise sqlite3.OperationalError("synthetic audit error")
        self.service.audit=failure
        with self.assertRaises(sqlite3.Error): self.service.consume(second,"new-password-123","new-password-123")
        self.assertTrue(self.service.valid(second))
        self.assertEqual(self.rows("SELECT password_hash FROM admin_users WHERE id=1"),[("old",)])
