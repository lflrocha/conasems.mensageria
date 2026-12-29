"""Dados sintéticos e cliente falso; nenhuma chamada ao Google ou banco real."""
if __name__ == "__main__":
    from suporte_testes import executar_arquivo
    raise SystemExit(executar_arquivo(__file__))

from datetime import timedelta
import base64
import hashlib
import json
import os
import stat
from types import SimpleNamespace
from unittest.mock import patch
from pathlib import Path
import tarfile
import tempfile
import unittest

import backup_mensageria as backup
import backup_externo as external


def mock_checksum(path):
    # CRC32C Castagnoli de referência, apenas sobre os pequenos TARs dos testes.
    data = path.read_bytes()
    value = 0xffffffff
    for byte in data:
        value ^= byte
        for _ in range(8):
            value = (value >> 1) ^ (0x82f63b78 if value & 1 else 0)
    return {"bytes": len(data), "sha256": hashlib.sha256(data).hexdigest(),
            "crc32c": base64.b64encode((value ^ 0xffffffff).to_bytes(4, "big")).decode("ascii")}


class Writer:
    def __init__(self):
        self.objects = {}
        self.attempts = []
        self.error = None

    def put(self, path, name, checks, backup_id):
        self.attempts.append(name)
        if name in self.objects:
            raise external.Collision("exists")
        if self.error:
            raise self.error
        with tarfile.open(path) as tar:
            assert set(tar.getnames()) == {backup_id, *(backup_id + "/" + n
                for n in (*backup.FILES, "manifesto.json"))}
            assert all(item.isdir() or item.isfile() for item in tar)
        self.objects[name] = path.read_bytes()
        return {"objeto": name, "geracao": "123", **checks}


class Precondition(Exception):
    pass


class FakeBlob:
    def __init__(self):
        self.calls = []

    def upload_from_filename(self, filename, **kw):
        self.calls.append(kw)
        self.generation = "4321"
        self.size = Path(filename).stat().st_size
        self.crc32c = kw["crc32c_checksum_value"]


class FakeBucket:
    def __init__(self, blob):
        self.test_blob = blob

    def blob(self, name, **kw):
        self.name = name
        return self.test_blob


class Tests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name) / "local"
        self.state = Path(self.tmp.name) / "state"
        self.root.mkdir(mode=0o700)
        self.state.mkdir(mode=0o700)
        self.writer = Writer()

    def make(self, suffix="000000000001", age_days=0):
        created = backup.utcnow().replace(microsecond=0) - timedelta(days=age_days)
        name = "backup-" + created.strftime("%Y%m%dT%H%M%SZ") + "-" + suffix
        path = self.root / name
        path.mkdir(mode=0o700)
        for n in backup.FILES:
            backup.write_private(path / n, b"synthetic ciphertext:" + n.encode())
        meta = {"formato": 1, "id": name, "criado_em": created.isoformat(),
                "arquivos": {n: backup.file_entry(path / n) for n in backup.FILES}}
        backup.write_private(path / "manifesto.json", backup.json_bytes(meta))
        return path

    def run_batch(self, **kw):
        return external.run_upload(self.root, self.state, self.writer, checksum=mock_checksum, **kw)

    def test_success_and_no_duplicate(self):
        p = self.make()
        result = self.run_batch()
        self.assertEqual(len(result["enviados"]), 1)
        self.assertEqual(result["falhas"], [])
        rec = external.receipt(self.state, p.name)
        self.assertEqual(rec["estado"], "enviado")
        self.assertEqual(len(self.writer.objects), 1)
        self.assertEqual(self.run_batch()["ja_enviados"], 1)
        self.assertEqual(len(self.writer.attempts), 1)
        status = external.status(self.root, self.state)
        self.assertEqual(status["ultimo_envio_confirmado"], rec)
        self.assertEqual(status["pendentes"], 0)
        self.assertEqual((self.state / (p.name + ".json")).stat().st_mode & 0o777, 0o600)

    def test_retry_after_failure(self):
        p = self.make()
        self.writer.error = TimeoutError("PRIVATE_TEST_VALUE")
        failure = self.run_batch()
        self.assertEqual(len(failure["falhas"]), 1)
        rec = external.receipt(self.state, p.name)
        self.assertEqual(rec["estado"], "erro")
        self.assertNotIn("PRIVATE_TEST_VALUE", json.dumps(rec))
        self.writer.error = None
        success = self.run_batch()
        self.assertEqual(len(success["enviados"]), 1)
        self.assertEqual(external.receipt(self.state, p.name)["tentativas"], 2)

    def test_collision_does_not_infer_success_or_overwrite(self):
        p = self.make()
        name = "backups/" + p.name + ".tar"
        self.writer.objects[name] = b"existing"
        result = self.run_batch()
        self.assertEqual(len(result["enviados"]), 1)
        self.assertEqual(self.writer.objects[name], b"existing")
        self.assertIn("-reenvio-", result["enviados"][0]["objeto"])
        self.assertEqual(len(self.writer.objects), 2)

    def test_invalid_and_linked_snapshots_not_transferred(self):
        p = self.make()
        (p / backup.FILES[0]).write_bytes(b"tampered")
        p2 = self.make("000000000002")
        file = p2 / backup.FILES[0]
        file.unlink()
        file.symlink_to(p / backup.FILES[0])
        result = self.run_batch()
        self.assertEqual(len(result["falhas"]), 2)
        self.assertEqual(self.writer.attempts, [])

    def test_receipt_preserved_when_manifest_changes(self):
        p = self.make()
        self.run_batch()
        rec = external.receipt(self.state, p.name)
        (p / "manifesto.json").write_bytes(b'{}')
        result = self.run_batch()
        self.assertEqual(len(result["falhas"]), 1)
        self.assertEqual(external.receipt(self.state, p.name), rec)
        self.assertEqual(len(self.writer.attempts), 1)

    def test_corrupt_receipt_not_overwritten(self):
        p = self.make()
        path = self.state / (p.name + ".json")
        backup.write_private(path, b"broken")
        self.assertEqual(len(self.run_batch()["falhas"]), 1)
        self.assertEqual(path.read_bytes(), b"broken")
        self.assertFalse(self.writer.attempts)

    def test_limit_and_independent_history(self):
        self.make()
        latest = self.make("000000000002")
        self.assertEqual(self.run_batch(limit=1)["nao_tentados"], 1)
        self.assertTrue(external.receipt(self.state, latest.name))
        self.run_batch(limit=1)
        self.assertEqual(external.status(self.root, self.state)["registros_historicos"], 2)
        self.assertFalse(self.run_batch()["sem_backups"])

    def prune(self, *, now=None):
        with backup.locked(self.root):
            return backup.prune(self.root, upload_state=self.state, now=now)

    def test_retention_only_confirmed_and_minimum_three(self):
        old = [self.make(age_days=i) for i in (21, 20, 19, 18, 17)]
        self.run_batch()
        removed, invalid, retained, deferred = self.prune()
        self.assertEqual(set(removed), {p.name for p in old[:2]})
        self.assertFalse(invalid or retained or deferred)
        self.assertEqual(set(external.directories(self.root)), set(old[2:]))
        self.assertEqual(external.status(self.root,self.state)["registros_historicos"],5)

    def test_retention_mixed_missing_error_and_corrupt_receipts(self):
        old=[self.make(age_days=i) for i in (25,24,23,22,21,20)]
        recent=[self.make(age_days=i) for i in (2,1,0)]
        self.run_batch(limit=20)
        # Ausente, erro, ilegível, hash divergente, permissões incorretas.
        (self.state/(old[0].name+".json")).unlink()
        external.atomic_receipt(self.state, {"backup":old[1].name,"bucket":external.BUCKET,
                                "estado":"erro","tentativas":1})
        (self.state/(old[2].name+".json")).write_bytes(b"invalid")
        record=external.receipt(self.state,old[3].name)
        record["manifesto_sha256"]="0"*64
        external.atomic_receipt(self.state,record)
        (self.state/(old[4].name+".json")).chmod(0o640)
        (self.state/(recent[0].name+".json")).unlink()
        removed, invalid, retained, deferred=self.prune()
        self.assertEqual(removed,[old[5].name])
        self.assertEqual(set(retained),{p.name for p in old[:5]})
        self.assertFalse(invalid or deferred)
        self.assertTrue(all(p.exists() for p in old[:5]+recent))
        status=external.status(self.root,self.state)
        self.assertEqual(status["retencao_sem_confirmacao"],5)
        self.assertTrue(status["alerta"])

    def test_retention_stale_or_invalid_confirmation(self):
        a,b,c=[self.make(age_days=i) for i in (100,99,98)]
        for i in (2,1,0): self.make(age_days=i)
        self.run_batch()
        for p, date in [(a,(backup.utcnow()-timedelta(days=84)).isoformat()),
                        (b,"bad"),(c,(backup.utcnow()+timedelta(days=1)).isoformat())]:
            rec=external.receipt(self.state,p.name)
            rec["confirmado_em"]=date
            external.atomic_receipt(self.state,rec)
        removed, invalid, retained, deferred=self.prune()
        self.assertEqual(removed,[])
        self.assertEqual(set(retained),{a.name,b.name,c.name})
        self.assertFalse(deferred)
        self.assertTrue(external.status(self.root,self.state)["alerta"])

    def test_retention_defers_when_state_is_unavailable_or_locked(self):
        old=self.make(age_days=20)
        for i in (2,1,0): self.make(age_days=i)
        removed, invalid, retained, deferred=self.prune()
        self.assertTrue(deferred)
        self.assertEqual(retained,[old.name])
        self.run_batch()
        with backup.locked(self.state):
            removed, invalid, retained, deferred=self.prune()
            self.assertTrue(deferred)
            self.assertEqual(removed,[])
        self.assertTrue(old.exists())
        removed, invalid, retained, deferred=self.prune()
        self.assertEqual(removed,[old.name])

    def test_retention_does_not_delete_tampered_ciphertext(self):
        old=self.make(age_days=20)
        for i in (2,1,0): self.make(age_days=i)
        self.run_batch()
        (old/backup.FILES[0]).write_bytes(b"tampered")
        removed, invalid, retained, deferred=self.prune()
        self.assertEqual(removed,[])
        self.assertIn(old.name,invalid)
        self.assertTrue(old.exists())

    def test_old_pending_alert_even_with_recent_confirmation(self):
        old=self.make(age_days=15)
        recent=self.make()
        self.run_batch(limit=1)
        info=external.status(self.root,self.state)
        self.assertEqual(info["ultimo_envio_confirmado"]["backup"],recent.name)
        self.assertEqual(info["retencao_sem_confirmacao"],1)
        self.assertTrue(info["alerta"])
        self.assertTrue(old.exists())

    def test_archive_is_reproducible(self):
        p = self.make()
        a, b = Path(self.tmp.name)/"a.tar", Path(self.tmp.name)/"b.tar"
        self.assertEqual(external.build_archive(p, a), external.build_archive(p, b))
        self.assertEqual(a.read_bytes(), b.read_bytes())

    def test_sdk_precondition_and_checksum_validation(self):
        p = Path(self.tmp.name) / "sample.tar"
        p.write_bytes(b"123456789")
        checks = mock_checksum(p)
        self.assertEqual(checks["crc32c"], "4waSgw==")
        blob = FakeBlob()
        writer = external.GCSWriter(FakeBucket(blob), Precondition)
        info = writer.put(p, "backups/x.tar", checks, "x")
        self.assertEqual(info["geracao"], "4321")
        call = blob.calls[0]
        self.assertEqual(call["if_generation_match"], 0)
        self.assertEqual(call["checksum"], "crc32c")
        self.assertEqual(call["crc32c_checksum_value"], checks["crc32c"])
        def invalid(*args, **kwargs):
            FakeBlob.upload_from_filename(blob,*args,**kwargs)
            blob.crc32c = "invalid"
        blob.upload_from_filename = invalid
        with self.assertRaises(external.TransferError):
            writer.put(p, "backups/x.tar", checks, "x")
        def already(*args, **kwargs):
            raise Precondition()
        blob.upload_from_filename = already
        with self.assertRaises(external.Collision):
            writer.put(p, "backups/x.tar", checks, "x")

    def test_systemd_credential_named_acl(self):
        def meta(mode, uid=0, gid=0):
            return SimpleNamespace(st_mode=mode, st_uid=uid, st_gid=gid)
        expected = external.SYSTEMD_CREDENTIAL
        file = meta(stat.S_IFREG | 0o440)
        directory = meta(stat.S_IFDIR | 0o550)
        with patch.dict(os.environ, {"CREDENTIALS_DIRECTORY": str(expected.parent)}):
            self.assertTrue(external.credential_mode_allowed(expected, file, directory))
            self.assertFalse(external.credential_mode_allowed(Path("/tmp/gcs.json"), file, directory))
            self.assertFalse(external.credential_mode_allowed(expected, meta(stat.S_IFREG | 0o444), directory))
            self.assertFalse(external.credential_mode_allowed(expected, file, meta(stat.S_IFDIR | 0o555)))
            self.assertFalse(external.credential_mode_allowed(expected, file, meta(stat.S_IFDIR | 0o750)))
            self.assertFalse(external.credential_mode_allowed(expected, meta(stat.S_IFREG | 0o440, gid=123), directory))
            self.assertFalse(external.credential_mode_allowed(expected, file, meta(stat.S_IFLNK | 0o550)))
        with patch.dict(os.environ, {"CREDENTIALS_DIRECTORY": "/tmp"}):
            self.assertFalse(external.credential_mode_allowed(expected, file, directory))

    def test_only_expected_credentials(self):
        p = Path(self.tmp.name)/"gcs.json"
        data = {"project_id":external.PROJECT,"client_email":external.ACCOUNT,
                "type":"service_account","token_uri":"https://oauth2.googleapis.com/token",
                "private_key":"synthetic only"}
        backup.write_private(p, backup.json_bytes(data))
        self.assertEqual(external.credential_info(p), data)
        data["project_id"] = "wrong-project"
        p.write_bytes(backup.json_bytes(data))
        with self.assertRaises(external.TransferError):
            external.credential_info(p)


if __name__ == "__main__":
    unittest.main()
