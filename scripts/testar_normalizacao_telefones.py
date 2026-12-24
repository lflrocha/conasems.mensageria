"""Testes sem conexão com a base em produção e sem envios."""

# Entrada padronizada: instala as proteções antes de importar a aplicação.
if __name__ == "__main__":
    from suporte_testes import executar_arquivo
    raise SystemExit(executar_arquivo(__file__))

import sqlite3
import unittest
from conasems.mensageria.services.contacts import ContactService
from conasems.mensageria.exceptions import InvalidPhoneError, MensageriaError

class Tests(unittest.TestCase):
    def test_formats(self):
        for raw in ("+55 (61) 99876-5432", "5561998765432", "61998765432", "(61) 99876-5432"):
            with self.subTest(raw=raw):
                self.assertEqual(ContactService.normalize_input_phone_info(raw), ("5561998765432", False))
        self.assertEqual(ContactService.normalize_input_phone("(55) 99876-5432"), "5555998765432")

    def test_legacy(self):
        for raw in ("6198765432", "556198765432", "+55 (61) 9876-5432"):
            with self.subTest(raw=raw):
                self.assertEqual(ContactService.normalize_input_phone_info(raw), ("5561998765432", True))
        with self.assertRaises(InvalidPhoneError):
            ContactService.normalize_phone("556198765432")

    def test_fixed(self):
        for raw in ("6133211234", "556133211234", "+55 (61) 3321-1234"):
            with self.subTest(raw=raw):
                self.assertEqual(ContactService.normalize_input_phone_info(raw), ("556133211234", False))

    def test_foreign_and_invalid(self):
        self.assertEqual(ContactService.normalize_input_phone_info("+1 202-555-0123"), ("12025550123", False))
        for raw in ("998765432", "98765432", "0098765432", "+55 00 9876-5432", "61 9876A5432", "", "+55 61 1234-5678"):
            with self.subTest(raw=raw), self.assertRaises(InvalidPhoneError):
                ContactService.normalize_input_phone(raw)

    def test_identity_guard(self):
        conn=sqlite3.connect(":memory:")
        conn.row_factory=sqlite3.Row
        try:
            conn.executescript("""
            CREATE TABLE contacts(id INTEGER PRIMARY KEY, wa_id TEXT, phone TEXT,
                name TEXT, created_at TEXT, updated_at TEXT, opt_in INTEGER DEFAULT 0);
            CREATE TABLE contact_aliases(contact_id INTEGER, alias TEXT UNIQUE, source TEXT, created_at TEXT);
            """)
            old="556198765432"
            new=ContactService.normalize_input_phone(old)
            conn.execute("INSERT INTO contacts(id,wa_id,phone,opt_in) VALUES(1,?,?,1)", (old,old))
            with self.assertRaises(MensageriaError):
                ContactService._upsert(conn,new,"Teste")
            self.assertEqual(conn.execute("SELECT phone,opt_in FROM contacts").fetchone()[:], (old,1))
            conn.execute("DELETE FROM contacts")
            first=ContactService._upsert(conn,new,"Teste")
            second=ContactService._upsert(conn,ContactService.normalize_input_phone("6198765432"),"Outro")
            self.assertTrue(first["created"])
            self.assertFalse(second["created"])
            self.assertEqual(first["contact"]["id"],second["contact"]["id"])
            self.assertEqual(second["contact"]["opt_in"],0)
        finally:
            conn.close()

