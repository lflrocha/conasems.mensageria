
# Entrada padronizada: instala as proteções antes de importar a aplicação.
if __name__ == "__main__":
    from suporte_testes import executar_arquivo
    raise SystemExit(executar_arquivo(__file__))

import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from conasems.mensageria.financial_schema import FINANCIAL_SCHEMA
from conasems.mensageria.campaign_collections_schema import DDL
from conasems.mensageria.services import reconciliation_review as review
from conasems.mensageria.services import financial_reconciliation as service
from conasems.mensageria.exceptions import MensageriaError


class Tests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path=Path(tmp.name)/"test.sqlite"
        self.addCleanup(patch.stopall)
        patch.object(review,"get_connection",self.connect).start()
        patch.object(service,"get_connection",self.connect).start()
        with self.connect() as c:
            c.executescript("""
                CREATE TABLE campaigns(id INTEGER PRIMARY KEY,name TEXT,status TEXT);
                CREATE TABLE campaign_recipients(id INTEGER PRIMARY KEY,status TEXT);
                CREATE TABLE messages(id INTEGER PRIMARY KEY,status TEXT,wamid TEXT);
                CREATE TABLE message_status(id INTEGER PRIMARY KEY,message_id INTEGER,status TEXT);
                INSERT INTO campaigns VALUES(1,'A','completed'),(2,'B','completed'),(3,'Avulsa','running');
                INSERT INTO campaign_recipients VALUES(1,'delivered'),(2,'failed'),(3,'processing');
                INSERT INTO messages VALUES(1,'delivered','wamid.test1'),(2,'failed','wamid.test2'),(3,'sent','wamid.test3');
            """+FINANCIAL_SCHEMA+DDL)
            c.execute("INSERT INTO campaign_collections VALUES(1,'key','Campanha','template','pt_BR','admin','t')")
            c.executemany("INSERT INTO campaign_collection_sets VALUES(?,1,?,'admin','t')",[(1,"Manhã"),(2,"Tarde")])
            c.execute("INSERT INTO financial_rates VALUES(1,'UTILITY','BR','BRL',35000,'2026-12-01','fonte','admin','t')")
            for n in (1,2,3):
                c.execute("""INSERT INTO financial_ledger
                    (id,campaign_id,recipient_id,message_id,rate_id,category,accounting_month,estimated_micros,status,reserved_at,updated_at)
                    VALUES(?,?,?,?,1,'UTILITY','2026-12',35000,'estimated','t','t')""",(n,n,n,n))

    def connect(self):
        c=sqlite3.connect(self.path)
        c.row_factory=sqlite3.Row
        return c

    def test_review_filters_and_totals(self):
        all_rows=review.get_review("2026-12")
        self.assertEqual(all_rows["count"],3)
        self.assertEqual(all_rows["totals"]["committed_micros"],105000)
        selected=review.get_review("2026-12","c:1")
        self.assertEqual(selected["count"],2)
        self.assertEqual(selected["totals"]["committed_micros"],70000)
        self.assertEqual(len(selected["groups"]),1)
        self.assertEqual(review.get_review("2026-12","s:3")["count"],1)
        self.assertFalse(review.get_item(3)["eligible"])
        self.assertEqual(review.get_review("2026-12",state="confirmed")["count"],0)
        self.assertEqual(review.get_review("2026-11")["count"],0)

    def test_confirmation_and_preservation(self):
        result=review.confirm_item(1,"0,030000","fatura/linha 1","admin","Comprovação individual",True)
        self.assertEqual(result["status"],"confirmed")
        self.assertEqual(review.get_review("2026-12")["totals"]["committed_micros"],100000)
        self.assertEqual(review.get_review("2026-12",state="confirmed")["count"],1)
        self.assertEqual(review.get_item(1)["estimated_micros"],35000)
        with self.connect() as c:
            audit=c.execute("SELECT * FROM financial_audit").fetchall()
            self.assertEqual(len(audit),1)
            self.assertEqual(audit[0]["action"],"confirm_cost")
        with self.assertRaises(MensageriaError):
            review.confirm_item(1,"0","fatura","admin","Teste",True)

    def test_block_unsafe(self):
        for amount,ack in [("0",False),("-1",True),("NaN",True),("0,0000001",True)]:
            with self.assertRaises(MensageriaError):
                review.confirm_item(1,amount,"fatura","admin","Teste",ack)
        with self.assertRaises(MensageriaError):
            review.confirm_item(3,"0","fatura","admin","Teste",True)
        with self.connect() as c:
            c.execute("UPDATE campaign_recipients SET status='sent' WHERE id=2")
        with self.assertRaises(MensageriaError):
            review.confirm_item(2,"0","fatura","admin","Teste",True)
        self.assertEqual(review.get_review("2026-12")["totals"]["committed_micros"],105000)

    def test_atomic_audit(self):
        with patch.object(service.FinanceService,"audit",side_effect=sqlite3.IntegrityError("teste")):
            with self.assertRaises(sqlite3.IntegrityError):
                review.confirm_item(2,"0","fatura","admin","Teste",True)
        self.assertEqual(review.get_item(2)["status"],"estimated")

    def test_missing_wamid_and_non_brl(self):
        with self.connect() as c:
            c.execute("UPDATE messages SET wamid='' WHERE id=1")
            c.execute("UPDATE financial_ledger SET currency='USD' WHERE id=2")
        self.assertFalse(review.get_item(1)["eligible"])
        self.assertIsNone(review.get_item(2))
        for i in (1,2):
            with self.assertRaises(MensageriaError):
                review.confirm_item(i,"0","fatura","admin","Teste",True)


