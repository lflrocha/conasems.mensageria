"""Inicialização real de banco vazio em diretório descartável."""
if __name__=="__main__":
    from suporte_testes import executar_arquivo
    raise SystemExit(executar_arquivo(__file__))

import os
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch
from inicializar_base_nova import initialize_new, EMPTY_TABLES


class Tests(unittest.TestCase):
    def test_complete_new_database_and_no_reinitialization(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ,{},clear=False):
            for k in list(os.environ):
                if k.startswith("META_"): del os.environ[k]
            p=Path(tmp)/"mensageria.db"
            report=initialize_new(p)
            self.assertEqual(report["integridade"],"ok")
            self.assertTrue(report["mfa_criada"])
            self.assertFalse(report["capacidade_inicializada"])
            self.assertEqual(set(report["contagens"].values()),{0})
            key=p.parent/".admin_mfa.key"
            original=key.read_bytes()
            self.assertEqual(len(original),32)
            self.assertEqual(key.stat().st_mode&0o777,0o600)
            c=sqlite3.connect(p)
            try:
                for table in EMPTY_TABLES:
                    self.assertEqual(c.execute("SELECT COUNT(*) FROM "+table).fetchone()[0],0)
                self.assertEqual(c.execute("PRAGMA integrity_check").fetchone()[0],"ok")
                self.assertIsNone(c.execute("PRAGMA foreign_key_check").fetchone())
            finally:
                c.close()
            with self.assertRaises(ValueError): initialize_new(p)
            self.assertEqual(key.read_bytes(),original)

    def test_existing_key_or_meta_credentials_blocks(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ,{},clear=False):
            p=Path(tmp)/"db"
            key=p.parent/".admin_mfa.key";key.write_bytes(b"synthetic")
            with self.assertRaises(ValueError): initialize_new(p)
            self.assertFalse(p.exists())
            key.unlink()
            os.environ["META_ACCESS_TOKEN"]="synthetic_for_test"
            with self.assertRaises(ValueError): initialize_new(p)
            self.assertFalse(p.exists())
