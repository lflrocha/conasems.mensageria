"""SQLite temporário, sem chamadas à Meta."""

# Entrada padronizada: instala as proteções antes de importar a aplicação.
if __name__ == "__main__":
    from suporte_testes import executar_arquivo
    raise SystemExit(executar_arquivo(__file__))

import os
import tempfile
import unittest
from unittest.mock import patch
from conasems.mensageria.database import initialize
from conasems.mensageria.storage import get_connection
from conasems.mensageria.services import contact_delivery as d
from conasems.mensageria.services import contact_corrections as c
from conasems.mensageria.services.contacts import ContactService
from conasems.mensageria.services.admin_contacts import AdminContactService
from conasems.mensageria.services.identity import resolve_contact, get_or_create_identity
from conasems.mensageria.services.recipients import RecipientService
from conasems.mensageria.exceptions import MensageriaError

ACTOR={"id":1,"username":"teste"}
OLD="5561999999991"
NEW="5561988888881"

class Tests(unittest.TestCase):
    def setUp(self):
        directory=tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        env=patch.dict(os.environ,{"MENSAGERIA_DB_PATH":directory.name+"/test.db"})
        env.start()
        self.addCleanup(env.stop)
        initialize()
        self.db=get_connection()
        self.addCleanup(self.db.close)
        self.db.execute("PRAGMA foreign_keys=ON")
        self.db.execute("""INSERT INTO admin_users(id,username,name,password_hash,role,created_at,updated_at)
            VALUES(1,'teste','Testador','inutilizado','admin','2026-12-01','2026-12-01')""")
        self.db.execute("""INSERT INTO contacts(id,wa_id,phone,name,opt_in,created_at,updated_at)
            VALUES(1,?,?,'Pessoa',1,'2026-12-01','2026-12-01')""",(OLD,OLD))
        self.db.execute("""INSERT INTO contact_aliases(contact_id,alias,source,created_at)
            VALUES(1,?,'import','2026-12-01')""",(OLD,))
        self.db.commit()

    def msg(self,day,state="failed"):
        stamp=f"2026-12-{day:02d}T12:00:00+00:00"
        mid=self.db.execute("""INSERT INTO messages(wamid,contact_id,direction,status,status_at,created_at,updated_at)
            VALUES(?,1,'outbound',?,?,?,?)""",(f"wamid.{day}",state,stamp,stamp,stamp)).lastrowid
        if state=="failed":
            self.db.execute("""INSERT INTO message_status(message_id,status,event_at,error_code,created_at)
                VALUES(?,'failed',?,'131026',?)""",(mid,stamp,stamp))
        d.refresh_contact(self.db,1)
        self.db.commit()
        return mid

    def block(self):
        c.apply(1,"block","Titular informou número errado",ACTOR,reason_code="wrong_number")

    def test_standard_block_without_reason(self):
        with self.assertRaises(MensageriaError):
            c.apply(1,"block","",ACTOR,reason_code="other")
        c.apply(1,"block","",ACTOR,reason_code="wrong_number")
        self.assertEqual(c.history(self.db,1)[0]["reason"],c.REASONS["wrong_number"])
        self.assertEqual(d.block_kind(self.db,1),"manual")
        with self.assertRaises(MensageriaError):
            c.apply(1,"reactivate","",ACTOR)

    def test_optout_without_observation(self):
        with self.assertRaises(MensageriaError):
            AdminContactService().set_consent(1,False,"","",ACTOR)
        AdminContactService().set_consent(1,False,"Solicitação do contato","",ACTOR)
        self.assertEqual(self.db.execute("SELECT opt_in FROM contacts WHERE id=1").fetchone()[0],0)
        with self.assertRaises(MensageriaError):
            AdminContactService().set_consent(1,True,"Solicitação do contato","",ACTOR)

    def test_manual_block_and_audit(self):
        self.block()
        self.assertEqual(d.block_kind(self.db,1),"manual")
        self.assertEqual(RecipientService.eligibility(self.db,dict(self.db.execute("SELECT * FROM contacts WHERE id=1").fetchone())),(False,"blocked_manual"))
        self.assertEqual(self.db.execute("SELECT opt_in FROM contacts WHERE id=1").fetchone()[0],1)
        self.assertEqual(c.history(self.db,1)[0]["reason_code"],"wrong_number")
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM admin_audit").fetchone()[0],1)
        self.msg(1,"read")
        self.assertEqual(d.block_kind(self.db,1),"manual")

    def test_reactivate_reset_old_failures_and_new_block(self):
        for i in range(1,4): self.msg(i)
        self.assertEqual(d.block_kind(self.db,1),"error")
        c.apply(1,"reactivate","Número validado",ACTOR,expected="error")
        self.assertIsNone(d.block_kind(self.db,1))
        r=d.refresh_contact(self.db,1)
        self.assertEqual((r["failed"],r["consecutive_failures"]),(3,0))
        self.db.commit()
        for i in range(4,7): self.msg(i)
        self.assertEqual(d.block_kind(self.db,1),"error")
        self.assertEqual(c.history(self.db,1)[0]["previous_streak"],3)

    def test_optout_never_reauthorized(self):
        self.block()
        self.db.execute("UPDATE contacts SET opt_in=0,opt_out_at='2026-12-01' WHERE id=1")
        self.db.commit()
        c.apply(1,"reactivate","Revisão",ACTOR)
        self.assertEqual(self.db.execute("SELECT "+d.STATUS_SQL+" FROM contacts c LEFT JOIN contact_delivery_health h ON h.contact_id=c.id WHERE c.id=1").fetchone()[0],"opt_out")

    def test_replace_preserves_history_and_moves_groups(self):
        self.msg(1)
        self.block()
        self.db.execute("""INSERT INTO contact_groups(id,name,created_by,created_at,updated_at)
            VALUES(1,'Grupo','teste','2026-12-01','2026-12-01')""")
        self.db.execute("""INSERT INTO contact_group_members VALUES(1,1,'teste','2026-12-01')""")
        self.db.commit()
        new=c.apply(1,"replace_phone","Telefone confirmado pelo call center",ACTOR,phone=NEW)
        self.assertNotEqual(new,1)
        self.assertEqual(resolve_contact(self.db,OLD),1)
        self.assertEqual(resolve_contact(self.db,NEW),new)
        self.assertEqual(get_or_create_identity(self.db,OLD),1)
        self.db.commit()
        self.assertEqual(self.db.execute("SELECT contact_id FROM messages").fetchone()[0],1)
        self.assertEqual(self.db.execute("SELECT opt_in FROM contacts WHERE id=?",(new,)).fetchone()[0],0)
        self.assertEqual(self.db.execute("SELECT contact_id FROM contact_group_members").fetchone()[0],new)
        self.assertEqual(c.history(self.db,new)[0]["contact_id"],1)
        self.assertEqual(d.block_kind(self.db,1),"manual")
        with self.assertRaises(MensageriaError):
            c.apply(1,"reactivate","Tentativa",ACTOR)
        with self.assertRaises(MensageriaError):
            AdminContactService().set_consent(1,True,"teste","teste",ACTOR)

    def test_duplicate_and_stale_state(self):
        self.block()
        with self.assertRaises(MensageriaError):
            c.apply(1,"replace_phone","Mesmo número",ACTOR,phone=OLD)
        with self.assertRaises(MensageriaError):
            c.apply(1,"reactivate","Estado anterior inválido",ACTOR,expected="error")
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM contacts").fetchone()[0],1)
        self.assertEqual(len(c.history(self.db,1)),1)

    def test_audit_rollback_and_migration(self):
        c.migrate()
        c.migrate()
        with patch.object(AdminContactService,"_audit",side_effect=RuntimeError("audit")):
            with self.assertRaises(RuntimeError): self.block()
        self.assertIsNone(d.block_kind(self.db,1))
        self.assertEqual(c.history(self.db,1),[])

    def test_queue_prevents_reactivation(self):
        self.block()
        cid=self.db.execute("""INSERT INTO campaigns(name,template_name,status,created_by,created_at,updated_at)
            VALUES('Teste','t','scheduled','teste','2026-12-01','2026-12-01')""").lastrowid
        self.db.execute("""INSERT INTO campaign_recipients(campaign_id,contact_id,status,created_at,updated_at)
            VALUES(?,1,'queued','2026-12-01','2026-12-01')""",(cid,))
        self.db.commit()
        with self.assertRaises(MensageriaError):
            c.apply(1,"reactivate","Revisado",ACTOR)
        self.assertEqual(d.block_kind(self.db,1),"manual")

