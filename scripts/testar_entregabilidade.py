"""Testes com SQLite temporário, sem API, sem acesso à base em uso."""

# Entrada padronizada: instala as proteções antes de importar a aplicação.
if __name__ == "__main__":
    from suporte_testes import executar_arquivo
    raise SystemExit(executar_arquivo(__file__))

import os
import tempfile
import unittest
from datetime import datetime, timezone
from unittest.mock import patch
from conasems.mensageria.database import initialize
from conasems.mensageria.storage import get_connection
from conasems.mensageria.services import contact_delivery as d
from conasems.mensageria.services.campaign_status import CampaignStatusService
from conasems.mensageria.services import messaging_quota as q
from conasems.mensageria.services.recipients import RecipientService
from conasems.mensageria.services.admin_recipients import AdminRecipientService
from conasems.mensageria.exceptions import MensageriaError

class Tests(unittest.TestCase):
    def setUp(self):
        t=tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        patcher=patch.dict(os.environ,{"MENSAGERIA_DB_PATH":t.name+"/test.db"})
        patcher.start()
        self.addCleanup(patcher.stop)
        initialize()
        self.c=get_connection()
        self.addCleanup(self.c.close)
        self.c.execute("PRAGMA foreign_keys=ON")
        for i in range(1,5):
            self.c.execute("""INSERT INTO contacts(id,wa_id,phone,name,opt_in,created_at,updated_at)
            VALUES(?,?,?,?,1,'2026-12-01','2026-12-01')""",(i,"556199999999"+str(i),"556199999999"+str(i),"Teste "+str(i)))
        self.c.commit()

    def message(self, contact, state, day, code=None):
        stamp=f"2026-12-{day:02d}T12:00:00+00:00"
        mid=self.c.execute("""INSERT INTO messages(wamid,contact_id,direction,status,status_at,event_at,created_at,updated_at)
            VALUES(?,?,'outbound',?,?,?,?,?)""",(f"wamid.{contact}.{day}",contact,state,stamp,stamp,stamp,stamp)).lastrowid
        if code:
            self.c.execute("""INSERT INTO message_status(message_id,status,event_at,error_code,created_at)
                VALUES(?,'failed',?,?,?)""",(mid,stamp,code,stamp))
        return mid

    def campaign(self,contact,status="draft",recipient_status="pending"):
        new=self.c.execute("""INSERT INTO campaigns(name,template_name,status,created_by,created_at,updated_at)
            VALUES('Teste','template',?,'teste','2026-12-01','2026-12-01')""",(status,)).lastrowid
        rid=self.c.execute("""INSERT INTO campaign_recipients(campaign_id,contact_id,status,attempts,created_at,updated_at)
            VALUES(?,?,?,?, '2026-12-01','2026-12-01')""",(new,contact,recipient_status,int(recipient_status=="processing"))).lastrowid
        return new,rid

    def test_consecutive_unique_messages_and_sticky_block(self):
        mid=self.message(1,"failed",1,"131026")
        self.c.execute("""INSERT INTO message_status(message_id,status,event_at,error_code,created_at)
            VALUES(?,'failed','2026-12-02T00:00:00+00:00','131026','2026-12-02')""",(mid,))
        self.message(1,"failed",2,"131026")
        self.assertEqual(d.refresh_contact(self.c,1)["consecutive_failures"],2)
        self.message(1,"read",3)
        self.assertEqual(d.refresh_contact(self.c,1)["consecutive_failures"],0)
        self.message(1,"failed",4,"131026")
        self.message(1,"failed",5,"131016")
        self.message(1,"failed",6,"131026")
        self.message(1,"failed",7,"131026")
        health=d.refresh_contact(self.c,1)
        self.assertEqual((health["failed"],health["delivery_failures"],health["consecutive_failures"],health["block_kind"]),(6,5,3,"error"))
        self.message(1,"delivered",8)
        after=d.refresh_contact(self.c,1)
        self.assertEqual((after["delivered"],after["read_count"],after["consecutive_failures"],after["block_kind"]),(2,1,0,"error"))
        self.assertEqual(after["blocked_at"],health["blocked_at"])
        self.assertEqual(self.c.execute("SELECT opt_in FROM contacts WHERE id=1").fetchone()[0],1)

    def test_non_delivery_errors_and_unconfirmed(self):
        for day,code in enumerate(["130429","131016","131047","132001"],1):
            self.message(1,"failed",day,code)
        self.message(1,"sent",5)
        r=d.refresh_contact(self.c,1)
        self.assertEqual((r["failed"],r["consecutive_failures"],r["block_kind"]),(4,0,None))

    def test_webhook_sync_and_recipient_eligibility(self):
        for day in range(1,4):
            mid=self.message(1,"failed",day,"131026")
            CampaignStatusService.sync_message(self.c,mid)
        contact=dict(self.c.execute("SELECT * FROM contacts WHERE id=1").fetchone())
        self.assertEqual(RecipientService.eligibility(self.c,contact),(False,"blocked_error"))
        with self.assertRaises(d.DeliveryBlocked):
            d.assert_campaign_allowed(self.c,1)

    def test_migration_rollback_idempotent_and_status(self):
        for day in range(1,4): self.message(1,"failed",day,"131026")
        self.c.commit()
        self.assertEqual(d.migrate()["bloqueados_por_erro"],1)
        self.assertIsNone(d.block_kind(self.c,1))
        self.assertEqual(d.migrate(True)["bloqueados_por_erro"],1)
        before=self.c.execute("SELECT blocked_at FROM contact_delivery_health WHERE contact_id=1").fetchone()[0]
        d.migrate(True)
        self.assertEqual(before,self.c.execute("SELECT blocked_at FROM contact_delivery_health WHERE contact_id=1").fetchone()[0])
        self.c.execute("UPDATE contacts SET opt_in=0,opt_out_at='2026-12-12' WHERE id=1")
        self.c.execute("UPDATE contacts SET opt_in=0 WHERE id=2")
        states=[r[0] for r in self.c.execute("SELECT "+d.STATUS_SQL+" FROM contacts c LEFT JOIN contact_delivery_health h ON c.id=h.contact_id ORDER BY c.id")]
        self.assertEqual(states,["opt_out","no_consent","active","active"])

    def test_final_http_gate_and_reply_branch(self):
        for day in range(1,4): self.message(1,"failed",day,"131026")
        d.refresh_contact(self.c,1)
        _,rid=self.campaign(1,"running","processing")
        self.c.commit()
        class Scope: scope=("b","w","p")
        class Quota: limits=Scope()
        recipient={"recipient_id":rid,"phone":"5561999999991","template_name":"x","language":"pt_BR"}
        with patch.object(q,"MessagingQuotaService",return_value=Quota()),patch.object(q,"quota_check",return_value=1):
            with q.quota_send_context(recipient):
                with self.assertRaises(d.DeliveryBlocked):
                    q.authorize_http_send("p/messages",{"type":"template","to":recipient["phone"],"template":{"name":"x","language":{"code":"pt_BR"}}})
            # Atendimento segue seu fluxo próprio, não o gate de campanhas.
            with patch("conasems.mensageria.services.inbox_replies.authorize_reply") as reply:
                with q.inbox_reply_context("test"):
                    q.authorize_http_send("p/messages",{"type":"text"})
                    reply.assert_called_once()

    def test_bulk_draft_remove_only_blocked(self):
        for day in range(1,4): self.message(1,"failed",day,"131026")
        d.refresh_contact(self.c,1)
        camp,rid=self.campaign(1)
        self.c.execute("""INSERT INTO campaign_recipients(campaign_id,contact_id,status,created_at,updated_at)
            VALUES(?,2,'pending','2026-12-01','2026-12-01')""",(camp,))
        self.c.commit()
        service=AdminRecipientService()
        with patch.object(service,"_audit") as audit:
            with self.assertRaises(MensageriaError): service.remove_blocked(camp,2,{"id":1,"username":"teste"})
            self.assertEqual(service.remove_blocked(camp,1,{"id":1,"username":"teste"}),1)
            audit.assert_called_once()
        self.assertEqual(self.c.execute("SELECT COUNT(*) FROM campaign_recipients WHERE campaign_id=?",(camp,)).fetchone()[0],1)
        self.assertEqual(self.c.execute("SELECT COUNT(*) FROM messages WHERE contact_id=1").fetchone()[0],3)
        self.assertEqual(d.block_kind(self.c,1),"error")

