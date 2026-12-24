"""Testes do fluxo em lote, em SQLite temporário e sem API."""

# Entrada padronizada: instala as proteções antes de importar a aplicação.
if __name__ == "__main__":
    from suporte_testes import executar_arquivo
    raise SystemExit(executar_arquivo(__file__))

import csv
import io
import os
import tempfile
import unittest
from unittest.mock import patch
from conasems.mensageria.database import initialize
from conasems.mensageria.storage import get_connection
from conasems.mensageria.services import contact_quality_batch as q
from conasems.mensageria.services import contact_delivery as d
from conasems.mensageria.services import contact_corrections as c
from conasems.mensageria.services.identity import resolve_contact
from conasems.mensageria.exceptions import MensageriaError

ACTOR={"id":1,"username":"teste"}
NEW="5561987654321"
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
            VALUES(1,'teste','Teste','inutilizado','admin','2026-12-01','2026-12-01')""")
        for i in range(1,7):
            number=f"556199999999{i}"
            self.db.execute("""INSERT INTO contacts(id,wa_id,phone,name,opt_in,created_at,updated_at)
                VALUES(?,?,?,?,1,'2026-12-01','2026-12-01')""",(i,number,number,"=1+1" if i==1 else f"Teste {i}"))
        self.db.commit()
        for i,count in ((1,1),(2,2),(3,3),(4,1)):
            for n in range(count):
                self.fail(i,n+1)
        self.db.execute("UPDATE contacts SET opt_in=0,opt_out_at='2026-12-01' WHERE id=4")
        self.db.commit()
        c.apply(5,"block","Número errado",ACTOR,reason_code="wrong_number")

    def fail(self,i,n):
        stamp=f"2026-12-{n:02d}T12:00:00+00:00"
        mid=self.db.execute("""INSERT INTO messages(wamid,contact_id,direction,status,status_at,created_at,updated_at)
            VALUES(?,?,'outbound','failed',?,?,?)""",(f"wamid.{i}.{n}",i,stamp,stamp,stamp)).lastrowid
        self.db.execute("""INSERT INTO message_status(message_id,status,event_at,error_code,created_at)
            VALUES(?,'failed',?,'131026',?)""",(mid,stamp,stamp))
        d.refresh_contact(self.db,i)
        self.db.commit()

    def export(self):
        return list(csv.DictReader(io.StringIO(q.export_csv().decode("utf-8-sig")),delimiter=";"))

    def csv(self,rows):
        out=io.StringIO(newline="")
        writer=csv.DictWriter(out,fieldnames=q.FIELDS,delimiter=";")
        writer.writeheader()
        writer.writerows(rows)
        return out.getvalue().encode("utf-8-sig")

    def test_export_filters_and_formula(self):
        self.assertEqual(q.counts(),{"todos":4,"uma":1,"duas":1,"erro":1,"manual":1})
        rows=self.export()
        self.assertEqual([r["id_contato"] for r in rows],["1","2","3","5"])
        self.assertEqual(rows[0]["nome"],"'=1+1")
        self.assertEqual(rows[0]["acao"],"")
        self.assertEqual(rows[0]["ultima_falha"],"01/12/2026 09:00:00")
        self.assertEqual(len(q.list_problems("manual")),1)

    def test_batch_preview_and_apply(self):
        rows=self.export()
        rows[0].update(acao="CORRIGIR_TELEFONE",novo_telefone=NEW,justificativa="Número confirmado")
        rows[1].update(acao="NUMERO_VALIDADO",justificativa="Titular confirmou")
        rows[2].update(acao="BLOQUEAR",justificativa="Número de terceiro")
        p=q.preview(self.csv(rows),ACTOR)
        self.assertEqual((len(p["valid"]),len(p["errors"]),p["ignored"]),(3,0,1))
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM contacts").fetchone()[0],6)
        self.assertEqual(d.block_kind(self.db,1),None)
        self.assertEqual(q.confirm(p["valid"],ACTOR),{"CORRIGIR_TELEFONE":1,"NUMERO_VALIDADO":1,"BLOQUEAR":1})
        new=resolve_contact(self.db,NEW)
        self.assertIsNotNone(new)
        self.assertEqual(self.db.execute("SELECT opt_in FROM contacts WHERE id=?",(new,)).fetchone()[0],0)
        self.assertEqual(d.block_kind(self.db,1),"manual")
        self.assertEqual(d.block_kind(self.db,3),"manual")
        self.assertEqual(self.db.execute("SELECT consecutive_failures FROM contact_delivery_health WHERE contact_id=2").fetchone()[0],0)
        self.assertEqual(q.counts()["todos"],2)
        with self.assertRaises(MensageriaError):
            q.confirm(p["valid"],ACTOR)

    def test_invalid_rows_are_separate_and_valid_can_apply(self):
        rows=self.export()
        rows[0].update(acao="CORRIGIR_TELEFONE",novo_telefone="123",justificativa="Inválido")
        rows[1].update(acao="NUMERO_VALIDADO",justificativa="Confirmado")
        rows[2].update(acao="BLOQUEAR",justificativa="")
        p=q.preview(self.csv(rows),ACTOR)
        self.assertEqual((len(p["valid"]),len(p["errors"])),(1,2))
        self.assertIn(b"impedimento",q.errors_csv(p["errors"]))
        q.confirm(p["valid"],ACTOR)
        self.assertEqual(d.block_kind(self.db,3),"error")
        self.assertEqual(self.db.execute("SELECT consecutive_failures FROM contact_delivery_health WHERE contact_id=2").fetchone()[0],0)

    def test_duplicate_numbers_and_contact_ids(self):
        rows=self.export()
        for r in rows[:2]:
            r.update(acao="CORRIGIR_TELEFONE",novo_telefone=NEW,justificativa="Duplicado")
        rows.append(dict(rows[2],acao="BLOQUEAR",justificativa="Duplicado"))
        rows[2].update(acao="BLOQUEAR",justificativa="Duplicado")
        p=q.preview(self.csv(rows),ACTOR)
        self.assertEqual((len(p["valid"]),len(p["errors"])),(0,4))

    def test_stale_confirm_rolls_back_whole_batch(self):
        rows=self.export()
        for r in rows[:2]:
            r.update(acao="NUMERO_VALIDADO",justificativa="Confirmado")
        p=q.preview(self.csv(rows),ACTOR)
        self.assertEqual(len(p["valid"]),2)
        self.fail(2,3)
        with self.assertRaises(MensageriaError):
            q.confirm(p["valid"],ACTOR)
        self.assertEqual(self.db.execute("SELECT consecutive_failures FROM contact_delivery_health WHERE contact_id=1").fetchone()[0],1)
        self.assertEqual(c.history(self.db,1),[])
        self.assertEqual(d.block_kind(self.db,2),"error")

    def test_optout_and_existing_number_are_rejected(self):
        rows=self.export()
        rows[0].update(acao="CORRIGIR_TELEFONE",novo_telefone="5561999999996",justificativa="Já cadastrado")
        rows[1].update(acao="NUMERO_VALIDADO",justificativa="Confirmado")
        self.db.execute("UPDATE contacts SET opt_in=0,opt_out_at='2026-12-03' WHERE id=2")
        self.db.commit()
        p=q.preview(self.csv(rows),ACTOR)
        self.assertEqual((len(p["valid"]),len(p["errors"])),(0,2))

    def test_schema_and_unknown_action(self):
        with self.assertRaises(MensageriaError):
            q.preview(b"id;acao\n1;BLOQUEAR\n",ACTOR)
        rows=self.export()
        rows[0].update(acao="APAGAR",justificativa="Inválido")
        self.assertEqual(len(q.preview(self.csv(rows),ACTOR)["errors"]),1)

