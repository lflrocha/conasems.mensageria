"""Testes com SQLite sintético, sem Meta, systemd ou subprocessos reais.
A criptografia age é validada separadamente na homologação com a chave real.
"""
if __name__ == "__main__":
    from suporte_testes import executar_arquivo
    raise SystemExit(executar_arquivo(__file__))

from datetime import timedelta
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest

import backup_mensageria as backup
from conasems.mensageria.admin_schema import ADMIN_SCHEMA
from conasems.mensageria.exceptions import MensageriaError
from conasems.mensageria.services import recovery_hold
from conasems.mensageria.services.messaging_quota import quota_check, QuotaBlockError
from conasems.mensageria.services.continuous_dispatch import ContinuousDispatchService, DispatchSafetyError
from conasems.mensageria.services.inbox_replies import eligibility


def simulated_age(source, target, *, recipients=None, identity=None):
    # Transformação deliberadamente não criptográfica, SOMENTE dados sintéticos.
    if recipients is not None:
        data = b"test-only\n" + source.read_bytes()[::-1]
    else:
        data = source.read_bytes()
        if not data.startswith(b"test-only\n"):
            raise backup.BackupError("Mock inválido.")
        data = data[10:][::-1]
    backup.write_private(target,data)


class Tests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.parent = Path(self.tmp.name)
        self.root = self.parent / "backups"
        self.root.mkdir(mode=0o700)
        self.db = self.parent / "source.db"
        self.env = self.parent / ".env"
        self.key = self.parent / ".admin_mfa.key"
        self.pub = self.parent / "recipient.txt"
        self.identity = self.parent / "identity.txt"
        for p, data in ((self.env,b"SYNTHETIC_ONLY=1\n"),(self.key,b"x"*32),
                        (self.pub,b"recipient-test"),(self.identity,b"identity-test")):
            backup.write_private(p,data)
        self.conn = sqlite3.connect(self.db)
        self.addCleanup(self.conn.close)
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.executescript(ADMIN_SCHEMA + """
            CREATE TABLE campaigns(id INTEGER PRIMARY KEY,status TEXT,updated_at TEXT);
            CREATE TABLE campaign_recipients(id INTEGER PRIMARY KEY,status TEXT);
            CREATE TABLE inbox_replies(id INTEGER PRIMARY KEY,status TEXT);
            INSERT INTO campaigns VALUES(1,'running','old'),(2,'completed','old');
            INSERT INTO campaign_recipients VALUES(1,'queued'),(2,'delivered');
        """)
        tables = {r[0] for r in self.conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        for name in sorted(backup.REQUIRED-tables):
            self.conn.execute("CREATE TABLE " + name + "(id INTEGER PRIMARY KEY)")
        self.conn.execute("""INSERT INTO admin_users(id,username,name,password_hash,role,created_at,updated_at)
            VALUES(1,'synthetic','Synthetic','unused','admin','old','old')""")
        self.conn.execute("INSERT INTO admin_mfa_factors VALUES(1,'fakebox',0,0)")
        self.conn.execute("INSERT INTO admin_mfa_recovery VALUES(1,'old-code')")
        self.conn.execute("INSERT INTO admin_mfa_resets VALUES(1,'old-reset',9999999999)")
        self.conn.execute("INSERT INTO admin_mfa_challenges VALUES(1,'old-challenge',1,'setup',NULL,9999999999)")
        self.conn.execute("INSERT INTO admin_sessions(id,user_id,token_hash,session_version,mfa_verified,created_at,last_seen,idle_seconds,absolute_seconds,ip_address) VALUES(1,1,'old-session',1,1,0,0,60,60,NULL)")
        self.conn.execute("INSERT INTO admin_password_resets VALUES(1,1,'synthetic-digest','synthetic-box',1,9999999999,'queued')")
        self.conn.execute("INSERT INTO admin_password_reset_limits VALUES('synthetic',1,1)")
        self.conn.execute("INSERT INTO messages VALUES(1)")
        self.conn.commit()

    def create(self, encrypt=simulated_age):
        report = backup.create(self.root,self.db,self.env,self.key,self.pub,encrypt=encrypt)
        return self.root/report["backup"]

    def test_snapshot_wal_and_no_production_mutation(self):
        before = self.conn.total_changes
        out = self.create()
        summary = backup.verify(out,self.identity,decrypt=simulated_age)
        self.assertEqual(summary["contagens"]["mensagens"],1)
        self.assertEqual(self.conn.total_changes,before)
        self.assertEqual({p.name for p in out.iterdir()}, {*backup.FILES,"manifesto.json"})
        self.assertEqual(out.stat().st_mode & 0o777,0o700)
        for p in out.iterdir():
            self.assertEqual(p.stat().st_mode & 0o777,0o600)

    def test_abort_on_failure_no_publish_or_prune(self):
        prior = self.create()
        def fail(src,dst,**kw):
            if dst.name == backup.FILES[1]:
                raise backup.BackupError("falha sintética")
            simulated_age(src,dst,**kw)
        with self.assertRaises(backup.BackupError):
            self.create(fail)
        self.assertEqual([p for p,_ in backup.scan(self.root)[0]],[prior])
        self.assertFalse(any(p.name.startswith(".parcial-") for p in self.root.iterdir()))

    def test_tamper_and_mixed_snapshot(self):
        a,b = self.create(),self.create()
        target=b/backup.FILES[1]
        target.write_bytes((a/backup.FILES[1]).read_bytes())
        with self.assertRaises(backup.BackupError):
            backup.verify(b,self.identity,decrypt=simulated_age)
        manifest=b/"manifesto.json"
        meta=json.loads(manifest.read_bytes())
        meta["arquivos"][backup.FILES[1]]=backup.file_entry(target)
        manifest.write_bytes(backup.json_bytes(meta))
        with self.assertRaises(backup.BackupError):
            backup.verify(b,self.identity,decrypt=simulated_age)

    def test_restore_revokes_and_blocks(self):
        out=self.create()
        dest=self.parent/"restored"
        summary=backup.verify(out,self.identity,destination=dest,decrypt=simulated_age)
        self.assertTrue(summary["envios_bloqueados"])
        self.assertFalse((dest/".env").exists())
        self.assertEqual((dest/"admin_mfa.key").read_bytes(),self.key.read_bytes())
        c=sqlite3.connect(dest/"banco.sqlite")
        try:
            for name in ("admin_sessions","admin_mfa_challenges","admin_mfa_recovery","admin_password_resets","admin_password_reset_limits"):
                self.assertEqual(c.execute("SELECT COUNT(*) FROM "+name).fetchone()[0],0)
            self.assertEqual(c.execute("SELECT expires_at FROM admin_mfa_resets").fetchone()[0],0)
            self.assertEqual(c.execute("SELECT session_version FROM admin_users").fetchone()[0],2)
            self.assertEqual(c.execute("SELECT status FROM campaigns WHERE id=1").fetchone()[0],"paused")
            self.assertTrue(recovery_hold.active(c))
            with self.assertRaises(DispatchSafetyError):
                ContinuousDispatchService.assert_safe(c)
            c.execute("BEGIN")
            with self.assertRaises(QuotaBlockError):
                quota_check(c,None)
            c.rollback()
            self.assertEqual(eligibility(c,1)["reason"],recovery_hold.REASON)
            self.assertEqual(self.conn.execute("SELECT status FROM campaigns WHERE id=1").fetchone()[0],"running")
        finally:
            c.close()
        with self.assertRaises(backup.BackupError):
            backup.verify(out,self.identity,destination=dest,decrypt=simulated_age)

    def test_release_needs_review_and_transaction(self):
        dest=self.parent/"restore2"
        backup.verify(self.create(),self.identity,destination=dest,decrypt=simulated_age)
        c=sqlite3.connect(dest/"banco.sqlite")
        try:
            with self.assertRaises(MensageriaError):
                recovery_hold.release(c,"admin","sintetico",outbound_disabled=True)
            c.execute("BEGIN IMMEDIATE")
            with self.assertRaises(MensageriaError):
                recovery_hold.release(c,"admin","sintetico",outbound_disabled=True)
            c.execute("UPDATE campaign_recipients SET status='cancelled' WHERE status='queued'")
            with self.assertRaises(MensageriaError):
                recovery_hold.release(c,"admin","sintetico",outbound_disabled=False)
            self.assertFalse(recovery_hold.release(c,"admin","sintetico",outbound_disabled=True)["bloqueado"])
            c.rollback()
            self.assertTrue(recovery_hold.active(c))
            c.execute("BEGIN IMMEDIATE")
            c.execute("UPDATE campaign_recipients SET status='cancelled' WHERE status='queued'")
            recovery_hold.release(c,"admin","sintetico",outbound_disabled=True)
            c.commit()
            self.assertFalse(recovery_hold.active(c))
            self.assertEqual(c.execute("SELECT COUNT(*) FROM admin_audit WHERE action='release_restore'").fetchone()[0],1)
        finally:
            c.close()

    def test_retention_preserves_three_and_invalid(self):
        originals=[self.create() for _ in range(5)]
        invalid=self.root/"backup-20200101T000000Z-aaaaaaaaaaaa"
        invalid.mkdir(mode=0o700)
        removed, bad, retained, deferred=backup.prune(self.root,now=backup.utcnow()+timedelta(days=15))
        self.assertEqual(removed,[])
        self.assertEqual(len(retained),2)
        self.assertTrue(deferred)
        self.assertEqual(len(backup.scan(self.root)[0]),5)
        self.assertIn(invalid.name,bad)
        self.assertTrue(invalid.exists())

    def test_permissions_and_key(self):
        out=self.create()
        self.identity.chmod(0o644)
        with self.assertRaises(backup.BackupError):
            backup.verify(out,self.identity,decrypt=simulated_age)
        self.key.chmod(0o644)
        with self.assertRaises(backup.BackupError):
            self.create()

    def test_missing_database_does_not_create_file(self):
        missing=self.parent/"missing.db"
        with self.assertRaises(FileNotFoundError):
            backup.create(self.root,missing,self.env,self.key,self.pub,encrypt=simulated_age)
        self.assertFalse(missing.exists())
