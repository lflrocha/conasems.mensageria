"""Testes isolados da proteção de login, com relógio e verificador simulados."""
if __name__ == "__main__":
    from suporte_testes import executar_arquivo
    raise SystemExit(executar_arquivo(__file__))

import json
import sqlite3
import tempfile
import threading
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from conasems.mensageria.admin_schema import ADMIN_SCHEMA
from conasems.mensageria.services import login_protection as p
from conasems.mensageria.exceptions import MensageriaError


class Tests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "login.db"
        self.time = datetime(2026, 1, 1, tzinfo=timezone.utc)
        self.checked = []
        c = self.connect()
        try:
            c.executescript(ADMIN_SCHEMA)
            for username, active in [("admin", 1), ("outro", 1), ("inativo", 0)]:
                c.execute("""INSERT INTO admin_users(username,name,password_hash,role,active,created_at,updated_at)
                             VALUES (?,?,?,'admin',?,?,?)""",
                          (username, username, "simulated", active, self.time.isoformat(), self.time.isoformat()))
            c.commit()
        finally:
            c.close()

    def connect(self):
        c = sqlite3.connect(self.path, timeout=5)
        c.row_factory = sqlite3.Row
        return c

    def audit(self, conn, action, outcome, user_id=None, username=None, ip_address=None, details=None):
        conn.execute("""INSERT INTO admin_audit(user_id,username,action,outcome,ip_address,details,created_at)
                        VALUES (?,?,?,?,?,?,?)""",
                     (user_id,username,action,outcome,ip_address,json.dumps(details),self.time.isoformat()))

    def verify(self, hashed, password):
        self.checked.append(hashed)
        return hashed == "simulated" and password == "correct"

    def login(self, username="admin", password="wrong", **overrides):
        kwargs = dict(connect=self.connect, verify=self.verify, dummy_hash="dummy",
                      audit=self.audit, clock=lambda: self.time)
        kwargs.update(overrides)
        return p.authenticate(username, password, "192.0.2.1", **kwargs)

    def rows(self, sql, params=()):
        c = self.connect()
        try:
            return [dict(row) for row in c.execute(sql, params)]
        finally:
            c.close()

    def execute(self, sql, params=()):
        c = self.connect()
        try:
            c.execute(sql, params)
            c.commit()
        finally:
            c.close()

    def limit(self, username="admin"):
        rows = self.rows("SELECT * FROM admin_login_limits WHERE username=?", (username,))
        return rows[0] if rows else None

    def fail(self, n=5):
        for _ in range(n):
            self.assertIsNone(self.login())

    def test_fixed_lock_and_expiration(self):
        self.fail(4)
        self.assertIsNone(self.limit()["locked_until"])
        self.fail(1)
        before = self.limit()
        self.assertEqual(before["locked_until"], (self.time + timedelta(minutes=15)).isoformat())
        self.time += timedelta(minutes=14)
        self.assertIsNone(self.login(password="correct"))
        self.assertEqual(self.checked[-1], "dummy")
        self.assertEqual(before, self.limit())
        self.time += timedelta(minutes=1)
        self.assertIsNotNone(self.login(password="correct"))
        self.assertIsNone(self.limit())
        self.assertEqual(len(self.rows("SELECT * FROM admin_audit WHERE action='login_lock'")), 1)

    def test_rolling_window(self):
        self.fail(1)
        self.time += timedelta(minutes=14)
        self.fail(3)
        self.time += timedelta(minutes=2)
        self.fail(1)
        self.assertEqual(self.limit()["failures"], 4)
        self.assertIsNone(self.limit()["locked_until"])
        self.fail(1)
        self.assertIsNotNone(self.limit()["locked_until"])

    def test_success_resets_and_accounts_independent(self):
        self.fail(4)
        result = self.login(password="correct")
        self.assertNotIn("password_hash", result)
        self.assertIsNone(self.limit())
        self.fail()
        self.assertIsNotNone(self.login("outro", "correct"))
        self.assertIsNotNone(self.limit())
        self.assertIsNone(self.limit("outro"))

    def test_unknown_inactive_and_secret_free_audit(self):
        for username in ("inexistente", "inativo"):
            self.assertIsNone(self.login(username, "secret"))
            self.assertEqual(self.checked[-1], "dummy")
            self.assertIsNone(self.limit(username))
        audit = self.rows("SELECT * FROM admin_audit ORDER BY id")
        self.assertIsNone(audit[0]["username"])
        self.assertNotIn("secret", str(audit))
        self.assertNotIn("inexistente", str(audit))

    def test_migration_and_legacy_lock(self):
        self.execute("ALTER TABLE admin_login_limits DROP COLUMN failure_times")
        self.execute("INSERT INTO admin_login_limits VALUES(?,?,?,?)",
                     ("admin",5,self.time.isoformat(),(self.time+timedelta(minutes=10)).isoformat()))
        self.execute("INSERT INTO admin_login_limits VALUES(?,?,?,?)",
                     ("outro",4,self.time.isoformat(),None))
        c = self.connect()
        try:
            self.assertTrue(p.migration_needed(c))
            c.execute("BEGIN IMMEDIATE")
            self.assertTrue(p.migrate_schema(c))
            self.assertFalse(p.migrate_schema(c))
            c.commit()
        finally:
            c.close()
        self.assertIsNone(self.login(password="correct"))
        self.assertEqual(self.limit()["failures"], 5)
        self.assertIsNone(self.login("outro"))
        self.assertIsNotNone(self.limit("outro")["locked_until"])
        self.time += timedelta(minutes=10)
        self.assertIsNotNone(self.login(password="correct"))

    def test_unlock_and_audit_rollback(self):
        self.fail()
        c = self.connect()
        try:
            locks = p.active_locks(c, self.time)
            self.assertEqual([r["username"] for r in locks], ["admin"])
        finally:
            c.close()
        def broken(*args, **kwargs):
            raise RuntimeError("simulated audit failure")
        with self.assertRaises(RuntimeError):
            p.unlock_login("admin","maintenance",connect=self.connect,audit=broken)
        self.assertIsNotNone(self.limit())
        with self.assertRaises(MensageriaError):
            p.unlock_login("admin","",connect=self.connect,audit=self.audit)
        result = p.unlock_login("admin","maintenance",connect=self.connect,audit=self.audit)
        self.assertTrue(result["cleared"])
        self.assertIsNone(self.limit())
        self.assertEqual(self.rows("SELECT username FROM admin_audit WHERE action='unlock_login'"),
                         [{"username":"maintenance"}])
        self.assertIsNotNone(self.login(password="correct"))

    def test_audit_failure_atomic(self):
        self.fail(4)
        before = self.limit()
        def broken(*args, **kwargs):
            raise RuntimeError("audit error")
        with self.assertRaises(RuntimeError):
            self.login(audit=broken)
        self.assertEqual(self.limit(), before)

    def test_password_change_during_verification(self):
        def verify(hashed, password):
            self.execute("UPDATE admin_users SET session_version=session_version+1,password_hash='changed' WHERE username='admin'")
            return True
        self.assertIsNone(self.login(password="correct", verify=verify))
        self.assertIsNone(self.limit())

    def test_concurrent_fifth_failure(self):
        self.fail(4)
        barrier = threading.Barrier(2, timeout=5)
        outcomes = []
        errors = []
        def verify(hashed, password):
            barrier.wait()
            return False
        def worker():
            try:
                outcomes.append(self.login(verify=verify))
            except Exception as exc:
                errors.append(exc)
        threads = [threading.Thread(target=worker) for _ in range(2)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(10)
        self.assertFalse(any(t.is_alive() for t in threads))
        self.assertEqual(errors, [])
        self.assertEqual(outcomes, [None, None])
        self.assertEqual(self.limit()["failures"], 5)
        self.assertEqual(len(self.rows("SELECT * FROM admin_audit WHERE action='login_lock'")), 1)

    def test_lock_created_during_valid_password_verification(self):
        self.fail(4)
        def verify(hashed, password):
            self.fail(1)
            return True
        self.assertIsNone(self.login(password="correct", verify=verify))
        self.assertIsNotNone(self.limit()["locked_until"])

    def test_proxy_ip(self):
        self.assertEqual(p.trusted_client_ip("127.0.0.1","192.0.2.5"), "192.0.2.5")
        self.assertEqual(p.trusted_client_ip("::1","2001:db8::1"), "2001:db8::1")
        self.assertEqual(p.trusted_client_ip("192.0.2.6","192.0.2.5"), "192.0.2.6")
        self.assertEqual(p.trusted_client_ip("127.0.0.1","192.0.2.5, 192.0.2.6"), "127.0.0.1")
        self.assertIsNone(p.trusted_client_ip(None,"192.0.2.5"))
