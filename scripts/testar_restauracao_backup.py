"""Restauração com dados sintéticos e systemd simulado, sem acesso à produção."""
if __name__ == "__main__":
    from suporte_testes import executar_arquivo
    raise SystemExit(executar_arquivo(__file__))

import hashlib
import io
import json
import os
from pathlib import Path
import sqlite3
import tarfile
import tempfile
import unittest
from unittest.mock import patch

import backup_mensageria as backup
import restaurar_backup as restore
from conasems.mensageria.admin_schema import ADMIN_SCHEMA
from conasems.mensageria.services.mfa import seal


def simulated_age(source, target, *, recipients=None, identity=None):
    # Mock deliberadamente não criptográfico; somente dados sintéticos.
    if recipients is None:
        raise AssertionError("Mock somente para criação.")
    backup.write_private(target, b"test-only\n" + source.read_bytes()[::-1])


class Tests(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root=Path(temp.name)
        self.prepared=self.root/"prepared"
        self.prepared.mkdir(mode=0o700)
        self.db=self.root/"live.sqlite"
        self.key=self.root/"live.key"
        self.env=self.root/"live.env"
        self.pub=self.root/"recipient.txt"
        for p,data in ((self.key,b"x"*32),(self.pub,b"synthetic"),
                       (self.env,b"META_ACCESS_TOKEN=SYNTHETIC_ONLY\nMENSAGERIA_DISPATCHER_ENABLED=true\n")):
            backup.write_private(p,data)
        backup.write_private(self.db,b"")
        c=sqlite3.connect(self.db)
        try:
            c.executescript(ADMIN_SCHEMA+"""
                CREATE TABLE campaigns(id INTEGER PRIMARY KEY,status TEXT,updated_at TEXT);
                CREATE TABLE campaign_recipients(id INTEGER PRIMARY KEY,status TEXT);
                CREATE TABLE inbox_replies(id INTEGER PRIMARY KEY,status TEXT);
                INSERT INTO campaigns VALUES(1,'running','old'),(2,'completed','old');
                INSERT INTO campaign_recipients VALUES(1,'queued'),(2,'delivered');
            """)
            exists={r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            for name in sorted(backup.REQUIRED-exists):
                c.execute("CREATE TABLE "+name+"(id INTEGER PRIMARY KEY)")
            c.execute("""INSERT INTO admin_users(id,username,name,password_hash,role,created_at,updated_at)
                VALUES(1,'synthetic','Synthetic','unused','admin','old','old')""")
            c.execute("INSERT INTO admin_mfa_factors VALUES(1,?,0,0)",(seal(b"x"*32,1,"SYNTHETIC"),))
            c.execute("INSERT INTO messages VALUES(1)")
            c.commit()
        finally:
            c.close()
        self.created=backup.utcnow().replace(microsecond=0)
        self.source="backup-"+self.created.strftime("%Y%m%dT%H%M%SZ")+"-0123456789ab"
        backup.snapshot(self.db,self.prepared/"banco.sqlite")
        # A chave MFA da cópia pode ser diferente da atual.
        c=sqlite3.connect(self.prepared/"banco.sqlite")
        try:
            c.execute("UPDATE admin_mfa_factors SET secret_box=?",(seal(b"y"*32,1,"SYNTHETIC"),))
            c.commit()
        finally:
            c.close()
        backup.write_private(self.prepared/"admin_mfa.key",b"y"*32)
        backup.prepare_db(self.prepared/"banco.sqlite",self.source)
        backup.write_private(self.prepared/"recuperacao.json",backup.json_bytes({
            "backup":self.source,"criado_em":self.created.isoformat(),"modo":"preparacao_isolada",
            "envios_bloqueados":True,"arquivos_autenticados_e_vinculados":True
        }))
        backup.write_private(self.prepared/"configuracao-original.env",b"NEVER_TRANSFER_THIS=synthetic")
        c=sqlite3.connect(self.db)
        try:
            c.execute("INSERT INTO messages VALUES(2)")
            c.commit()
        finally:
            c.close()

    def packaged(self):
        target=self.root/"recovery.tar"
        report=restore.package(self.prepared,target)
        return target,report["sha256"]

    def extract(self):
        path,sha=self.packaged()
        work=self.root/"stage"
        work.mkdir(mode=0o700)
        m,counts=restore.read_package(path,sha,work,check_key=backup.check_mfa_key)
        return work,m,counts

    def saved(self):
        job=self.root/"job"
        job.mkdir(mode=0o700)
        state={"id":"test","backup":self.source}
        with patch.object(backup,"RECIPIENTS",self.pub):
            restore.preserve(job,state,os.geteuid(),os.getegid(),db=self.db,key=self.key,env=self.env,encrypt=simulated_age)
        return job,state

    def query(self,db,sql):
        with backup.ro_connection(db) as conn:
            return conn.execute(sql).fetchall()

    def test_package_minimum_and_hash(self):
        path,sha=self.packaged()
        self.assertEqual(sha,backup.digest(path))
        with tarfile.open(path,"r:") as t:
            self.assertEqual(set(t.getnames()),set(restore.PACKAGE_NAMES))
        self.assertNotIn(b"NEVER_TRANSFER_THIS",path.read_bytes())
        self.assertEqual(path.stat().st_mode&0o777,0o600)
        with self.assertRaises(restore.RestoreError):
            restore.package(self.prepared,path)
        work=self.root/"bad"
        work.mkdir(mode=0o700)
        with self.assertRaises(restore.RestoreError):
            restore.read_package(path,"0"*64,work)

    def test_tampered_tar_and_traversal(self):
        path,sha=self.packaged()
        # Tar diferente, com hash válido mas membro proibido.
        bad=self.root/"harmful.tar"
        with bad.open("xb") as f:
            os.fchmod(f.fileno(),0o600)
            with tarfile.open(fileobj=f,mode="w") as t:
                item=tarfile.TarInfo("../forbidden")
                item.size=1
                t.addfile(item,io.BytesIO(b"x"))
        work=self.root/"extract"
        work.mkdir(mode=0o700)
        with self.assertRaises(restore.RestoreError):
            restore.read_package(bad,backup.digest(bad),work)
        self.assertFalse((self.root/"forbidden").exists())

    def test_reject_unprepared_and_wrong_mfa_key(self):
        path,sha=self.packaged()
        work=self.root/"extract"
        work.mkdir(mode=0o700)
        meta,_=restore.read_package(path,sha,work)
        restore.atomic_bytes(work/"admin_mfa.key",b"z"*32)
        with self.assertRaises(backup.BackupError):
            restore.inspect_candidate(work/"banco.sqlite",work/"admin_mfa.key",meta["backup"],check_key=backup.check_mfa_key)
        conn=sqlite3.connect(work/"banco.sqlite")
        conn.execute("DELETE FROM recovery_dispatch_hold")
        conn.commit()
        conn.close()
        with self.assertRaises(restore.RestoreError):
            restore.inspect_candidate(work/"banco.sqlite",work/"admin_mfa.key",meta["backup"])

    def test_disable_flags_preserve_other_config(self):
        original=self.env.read_bytes()
        new=restore.disabled_env(original)
        self.assertIn(b"META_ACCESS_TOKEN=SYNTHETIC_ONLY\n",new)
        for flag in restore.FLAGS:
            self.assertIn((flag+"=false").encode(),new)
        self.assertEqual(restore.disabled_env(new),new)
        self.assertEqual(self.env.read_bytes(),original)

    def test_snapshot_promotion_and_reversal(self):
        stage,meta,counts=self.extract()
        job,state=self.saved()
        self.assertEqual(state["fase"],"original_preservado")
        self.assertEqual(state["contagens_anteriores"]["mensagens"],2)
        self.assertTrue((job/"backup-seguranca"/state["backup_seguranca"]/"banco.sqlite.age").exists())
        self.assertEqual(counts["mensagens"],1)
        restore.swap(job,state,stage,meta,db=self.db,key=self.key,env=self.env)
        self.assertEqual(state["fase"],"promovida")
        self.assertEqual(self.key.read_bytes(),b"y"*32)
        self.assertEqual(self.query(self.db,"SELECT COUNT(*) FROM messages"),[(1,)])
        self.assertEqual(self.query(self.db,"SELECT source_backup FROM recovery_dispatch_hold"),[(self.source,)])
        self.assertEqual(self.query(self.db,"SELECT status FROM campaigns WHERE id=1"),[("paused",)])
        self.assertIn(b"MENSAGERIA_DISPATCHER_ENABLED=false",self.env.read_bytes())
        restore.rollback(job,state,db=self.db,key=self.key,env=self.env)
        self.assertEqual(state["fase"],"revertida")
        self.assertEqual(self.query(self.db,"SELECT COUNT(*) FROM messages"),[(2,)])
        self.assertEqual(self.key.read_bytes(),b"x"*32)
        self.assertIn(b"MENSAGERIA_DISPATCHER_ENABLED=false",self.env.read_bytes())

    def test_schema_mismatch_no_swap(self):
        stage,meta,_=self.extract()
        job,state=self.saved()
        conn=sqlite3.connect(stage/"banco.sqlite")
        try:
            conn.execute("ALTER TABLE messages ADD COLUMN unexpected TEXT")
            conn.commit()
        finally:
            conn.close()
        before=self.db.read_bytes(),self.key.read_bytes(),self.env.read_bytes()
        with self.assertRaises(restore.RestoreError):
            restore.swap(job,state,stage,meta,db=self.db,key=self.key,env=self.env)
        self.assertEqual((self.db.read_bytes(),self.key.read_bytes(),self.env.read_bytes()),before)
        self.assertEqual(state["fase"],"original_preservado")

    def test_interrupted_swap_can_reverse_from_saved_copy(self):
        stage,meta,_=self.extract()
        job,state=self.saved()
        original_copy=restore.atomic_copy
        def fail_key(source,target,**kw):
            if target == self.key:
                raise OSError("synthetic")
            return original_copy(source,target,**kw)
        with patch.object(restore,"atomic_copy",side_effect=fail_key):
            with self.assertRaises(OSError):
                restore.swap(job,state,stage,meta,db=self.db,key=self.key,env=self.env)
        self.assertEqual(json.loads((job/"estado.json").read_text())["fase"],"troca_iniciada")
        restore.rollback(job,state,db=self.db,key=self.key,env=self.env)
        self.assertEqual(self.query(self.db,"SELECT COUNT(*) FROM messages"),[(2,)])
        self.assertEqual(self.key.read_bytes(),b"x"*32)

    def test_dropins_are_persistent_and_no_restart(self):
        conf=self.root/"systemd"
        conf.mkdir(mode=0o700)
        marker=self.root/"marker"
        calls=[]
        def fake_ctl(*args,**kw):
            calls.append(args)
            if args[0]=="show":
                return str(conf/(args[1]+".d")/restore.GATE_NAME)+"\n"
            return ""
        with patch.object(restore,"CONF_DIR",conf),patch.object(restore,"MARKER",marker),patch.object(restore,"ctl",side_effect=fake_ctl):
            restore.install_gates()
            restore.install_gates()
            for unit in restore.UNITS:
                text=(conf/(unit+".d")/restore.GATE_NAME).read_text()
                self.assertIn("ConditionPathExists=!"+str(marker),text)
            self.assertFalse(any(call[0] in ("start","restart") for call in calls))
            (conf/(restore.WEB+".d")/restore.GATE_NAME).write_text("unexpected")
            with self.assertRaises(restore.RestoreError):
                restore.install_gates()

    def test_apt_scheduler_in_maintenance_gate(self):
        self.assertIn(restore.PREFIX+"-apt-update.timer",restore.TIMERS)
        self.assertIn(restore.PREFIX+"-apt-update.service",restore.SERVICES)
        self.assertIn(restore.PREFIX+"-apt-update.service",restore.UNITS)
        self.assertIn(restore.PREFIX+"-updates.path",restore.PATHS)
        self.assertIn(restore.PREFIX+"-updates.path",restore.UNITS)

    def test_resume_never_starts_dispatcher(self):
        stage,meta,_=self.extract()
        job,state=self.saved()
        restore.swap(job,state,stage,meta,db=self.db,key=self.key,env=self.env)
        state["unidades_anteriores"]={u:"active" for u in restore.UNITS}
        marker=self.root/"marker"
        restore.atomic_bytes(marker,b"test\n")
        calls=[]
        from contextlib import nullcontext
        with patch.multiple(restore,DB=self.db,KEY=self.key,ENV=self.env,BASE=self.root,MARKER=marker), \
             patch.object(restore,"preflight",return_value=(os.geteuid(),os.getegid())), \
             patch.object(restore,"operation_lock",side_effect=nullcontext), \
             patch.object(restore,"active_job",return_value=(job,state)), \
             patch.object(restore,"install_gates"),patch.object(restore,"stop_all"), \
             patch.object(restore,"no_open_db"),patch.object(restore,"ctl",side_effect=lambda *a,**k:calls.append(a)):
            result=restore.resume()
        self.assertEqual(result["fase"],"retomada")
        self.assertFalse(marker.exists())
        self.assertIn(restore.WEB,calls[0])
        self.assertNotIn(restore.DISPATCH,calls[0])
        self.assertTrue((job/"backup-seguranca").is_dir())
        self.assertFalse((job/"original").exists())
