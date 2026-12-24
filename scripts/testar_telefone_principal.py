
# Entrada padronizada: instala as proteções antes de importar a aplicação.
if __name__ == "__main__":
    from suporte_testes import executar_arquivo
    raise SystemExit(executar_arquivo(__file__))

import sqlite3
import unittest
from unittest.mock import patch
from conasems.mensageria.database import SCHEMA
from conasems.mensageria.admin_schema import ADMIN_SCHEMA
from conasems.mensageria.services import legacy_phone as svc
from conasems.mensageria.services.contacts import ContactService
from conasems.mensageria.exceptions import MensageriaError

OLD="556198765432"
NEW="5561998765432"

class Tests(unittest.TestCase):
    def setUp(self):
        self.db=sqlite3.connect(":memory:")
        self.db.row_factory=sqlite3.Row
        self.db.executescript(SCHEMA)
        self.db.executescript(ADMIN_SCHEMA)
        self.db.executescript("""
        CREATE TABLE IF NOT EXISTS contact_delivery_actions(contact_id INTEGER, action TEXT);
        CREATE TABLE IF NOT EXISTS contact_delivery_health(contact_id INTEGER, block_kind TEXT);
        CREATE TABLE IF NOT EXISTS inbox_replies(contact_id INTEGER, status TEXT);
        INSERT INTO admin_users(id,username,name,password_hash,role,created_at,updated_at) VALUES(1,'teste','Teste','x','admin','x','x');
        """)
        self.db.execute("INSERT INTO contacts(id,wa_id,phone,opt_in,created_at,updated_at) VALUES(1,?,?,1,'x','x')",(OLD,OLD))
        self.db.executemany("INSERT INTO contact_aliases(contact_id,alias,source,created_at) VALUES(1,?,?,'x')",[(OLD,"whatsapp"),(NEW,"meta_input")])
        self.db.commit()
        self.db.execute("BEGIN IMMEDIATE")
    def tearDown(self):
        self.db.close()
    def contact(self):
        return self.db.execute("SELECT * FROM contacts WHERE id=1").fetchone()
    def audit_count(self):
        return self.db.execute("SELECT COUNT(*) FROM admin_audit").fetchone()[0]
    def test_import_promotes_and_preserves(self):
        self.assertTrue(svc.auto_promote(self.db,1,NEW))
        self.assertEqual((self.contact()["phone"],self.contact()["wa_id"],self.contact()["opt_in"]),(NEW,OLD,1))
        self.assertEqual(self.audit_count(),1)
        self.assertFalse(svc.auto_promote(self.db,1,NEW))
        self.assertEqual(self.audit_count(),1)
        self.assertEqual(svc.preferred_phone(self.db,1,OLD),NEW)
    def test_unverified_requires_manual(self):
        self.db.execute("UPDATE contact_aliases SET source='import' WHERE alias=?",(NEW,))
        self.assertFalse(svc.auto_promote(self.db,1,NEW))
        self.assertTrue(svc.promote(self.db,1,actor="teste",reason="Titular confirmou"))
        self.assertEqual(self.audit_count(),1)
    def test_active_and_conflict(self):
        self.db.execute("INSERT INTO inbox_replies(token,contact_id,user_id,username,phone,body,status,created_at,updated_at) VALUES('t',1,1,'teste',?,'x','sending','x','x')",(OLD,))
        self.assertFalse(svc.auto_promote(self.db,1,NEW))
        self.db.execute("DELETE FROM inbox_replies")
        self.db.execute("INSERT INTO contacts(id,wa_id,phone,created_at,updated_at) VALUES(2,?,?,'x','x')",(NEW,NEW))
        self.assertFalse(svc.auto_promote(self.db,1,NEW))
        with self.assertRaises(MensageriaError):
            svc.promote(self.db,1,actor="teste",reason="Confirmado")
        self.assertEqual(self.contact()["phone"],OLD)
        self.assertEqual(self.audit_count(),0)
    def test_no_alias_no_promotion(self):
        self.db.execute("DELETE FROM contact_aliases WHERE alias=?",(NEW,))
        self.assertFalse(svc.auto_promote(self.db,1,NEW))
        self.assertEqual(self.audit_count(),0)
    def test_rollback(self):
        self.db.execute("CREATE TRIGGER audit_error BEFORE INSERT ON admin_audit BEGIN SELECT RAISE(ABORT,'fail'); END")
        with self.assertRaises(sqlite3.IntegrityError):
            svc.auto_promote(self.db,1,NEW)
        self.db.rollback()
        self.assertEqual(self.contact()["phone"],OLD)

