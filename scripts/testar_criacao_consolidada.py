
# Entrada padronizada: instala as proteções antes de importar a aplicação.
if __name__ == "__main__":
    from suporte_testes import executar_arquivo
    raise SystemExit(executar_arquivo(__file__))

import sqlite3
import unittest
from unittest.mock import patch, MagicMock
from tempfile import TemporaryDirectory
from pathlib import Path
from conasems.mensageria.campaign_collections_schema import create_schema
from conasems.mensageria.services.campaign_collection_creation import (
    create_collection, create_set, approved_templates, collection_for_set, cross_set_duplicate
)
from conasems.mensageria.exceptions import MensageriaError


class Tests(unittest.TestCase):
    def setUp(self):
        self.c = sqlite3.connect(":memory:")
        self.c.row_factory = sqlite3.Row
        self.c.executescript("""
        CREATE TABLE campaigns(id INTEGER PRIMARY KEY,name TEXT,description TEXT,
            template_name TEXT,language TEXT,status TEXT,created_by TEXT,created_at TEXT,updated_at TEXT);
        CREATE TABLE templates(id INTEGER PRIMARY KEY,name TEXT,language TEXT,
            category TEXT,status TEXT,updated_at TEXT);
        CREATE TABLE campaign_recipients(id INTEGER PRIMARY KEY,campaign_id INTEGER,
            contact_id INTEGER, parameters TEXT,status TEXT DEFAULT 'pending',
            attempts INTEGER DEFAULT 0,message_id INTEGER,created_at TEXT,updated_at TEXT,
            UNIQUE(campaign_id,contact_id));
        CREATE TABLE contacts(id INTEGER PRIMARY KEY,name TEXT);
        CREATE TABLE contact_delivery_health(contact_id INTEGER PRIMARY KEY,block_kind TEXT);
        CREATE TABLE admin_users(id INTEGER PRIMARY KEY,username TEXT);
        INSERT INTO admin_users VALUES(1,'teste');
        CREATE TABLE admin_audit(user_id INTEGER REFERENCES admin_users(id),username TEXT,
            action TEXT,outcome TEXT,details TEXT,created_at TEXT);
        INSERT INTO templates VALUES(1,'aula','pt_BR','UTILITY','APPROVED','2026-12-17');
        INSERT INTO templates VALUES(2,'pendencia','en','UTILITY','REJECTED','2026-12-17');
        INSERT INTO templates VALUES(3,'aula','en','UTILITY','APPROVED','2026-12-17');
        """)
        create_schema(self.c)
        self.c.commit()
        self.actor = {"id":1,"username":"teste"}

    def tearDown(self):
        self.c.close()

    def parent(self,name="Curso",tid=1):
        return create_collection(self.c,name=name,template_id=tid,actor=self.actor)

    def child(self,p,label="Lote A"):
        return create_set(self.c,collection_id=p,label=label,actor=self.actor)

    def test_create_and_inherit(self):
        p=self.parent()
        first=self.child(p)
        second=self.child(p,"Lote B")
        self.assertNotEqual(first,second)
        for cid in (first,second):
            row=self.c.execute("SELECT * FROM campaigns WHERE id=?",(cid,)).fetchone()
            self.assertEqual((row["template_name"],row["language"],row["status"]),("aula","pt_BR","draft"))
            self.assertEqual(collection_for_set(self.c,cid)["id"],p)
        self.assertEqual(self.c.execute("SELECT COUNT(*) FROM admin_audit").fetchone()[0],3)
        self.assertEqual(self.c.execute("SELECT COUNT(*) FROM campaign_recipients").fetchone()[0],0)

    def test_names(self):
        p=self.parent()
        with self.assertRaises(MensageriaError): self.parent(" curso ")
        with self.assertRaises(MensageriaError): self.parent(" ")
        self.child(p)
        with self.assertRaises(MensageriaError): self.child(p,"LOTE A")
        self.child(self.parent("Outro"),"Lote A")

    def test_templates(self):
        with self.assertRaises(MensageriaError): self.parent(tid=2)
        p=self.parent()
        self.c.execute("INSERT INTO templates VALUES(4,'aula','pt_BR','UTILITY','DELETED','2026-12-18')")
        self.c.commit()
        self.assertEqual([t["id"] for t in approved_templates(self.c)],[3])
        with self.assertRaises(MensageriaError): self.child(p)

    def test_atomic_audit(self):
        p=self.parent()
        self.actor["id"]=999
        with self.assertRaises(sqlite3.IntegrityError): self.child(p)
        self.assertEqual(self.c.execute("SELECT COUNT(*) FROM campaigns").fetchone()[0],0)
        self.assertEqual(self.c.execute("SELECT COUNT(*) FROM campaign_collection_sets").fetchone()[0],0)
        with self.assertRaises(sqlite3.IntegrityError): self.parent("Nova")
        self.assertEqual(self.c.execute("SELECT COUNT(*) FROM campaign_collections").fetchone()[0],1)

    def test_duplicate_scope(self):
        p=self.parent()
        a=self.child(p)
        b=self.child(p,"Lote B")
        q=self.parent("Outro")
        c=self.child(q)
        self.c.execute("INSERT INTO campaign_recipients(campaign_id,contact_id) VALUES(?,?)",(a,123))
        self.assertTrue(cross_set_duplicate(self.c,p,b,123))
        self.assertFalse(cross_set_duplicate(self.c,p,a,123))
        self.assertFalse(cross_set_duplicate(self.c,q,c,123))
        self.assertFalse(cross_set_duplicate(self.c,None,99,123))

    def test_csv_import_scope_and_confirmation(self):
        from conasems.mensageria.services import recipients as mod
        p=self.parent()
        a=self.child(p)
        b=self.child(p,"Lote B")
        self.c.execute("INSERT INTO campaign_recipients(campaign_id,contact_id) VALUES(?,?)",(a,1))
        self.c.execute("INSERT INTO contacts VALUES(1,'Original')")
        self.c.commit()
        # SQL real e rotina de importação real; identidade e template simulados
        # para isolar o teste e impedir acesso à base de produção.
        proxy=MagicMock(wraps=self.c)
        proxy.close.return_value=None
        def upsert(conn, phone, name):
            cid=int(phone)
            old=conn.execute("SELECT id FROM contacts WHERE id=?",(cid,)).fetchone()
            conn.execute("INSERT INTO contacts VALUES(?,?) ON CONFLICT(id) DO UPDATE SET name=excluded.name",(cid,name))
            return {"contact":{"id":cid},"created":old is None}
        with TemporaryDirectory() as d:
            csv=Path(d)/"test.csv"
            csv.write_text("telefone,nome\n1,Alterado\n2,Novo\n",encoding="utf-8")
            with patch.object(mod,"get_connection",return_value=proxy), \
                 patch.object(mod,"resolve_contact",side_effect=lambda conn,phone: int(phone) if conn.execute("SELECT 1 FROM contacts WHERE id=?",(int(phone),)).fetchone() else None), \
                 patch.object(mod.ContactService,"normalize_phone",side_effect=lambda v:v), \
                 patch.object(mod.ContactService,"_upsert",side_effect=upsert), \
                 patch.object(mod,"TemplateVariables") as variables, \
                 patch.object(mod.RecipientService,"eligibility",return_value=(True,None)):
                variables.return_value.count=0
                result=mod.RecipientService().import_csv(b,str(csv),[],dry_run=True)
                self.assertEqual((result["cross_set_duplicates"],result["inserted"],result["eligible"]),(1,1,1))
                self.assertEqual(self.c.execute("SELECT COUNT(*) FROM contacts").fetchone()[0],1)
                result=mod.RecipientService().import_csv(b,str(csv),[],expected_report=result)
                self.assertEqual((result["cross_set_duplicates"],result["inserted"]),(1,1))
                self.assertEqual(self.c.execute("SELECT name FROM contacts WHERE id=1").fetchone()[0],"Original")
                self.assertEqual(self.c.execute("SELECT contact_id FROM campaign_recipients WHERE campaign_id=?",(b,)).fetchone()[0],2)
                # Reimportar o mesmo conjunto atualiza o destinatário, sem duplicar.
                repeat=mod.RecipientService().import_csv(b,str(csv),[],dry_run=True)
                self.assertEqual((repeat["cross_set_duplicates"],repeat["updated"]),(1,1))

