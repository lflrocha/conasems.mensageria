"""Testes isolados, sem rede e sem acesso à produção."""

# Entrada padronizada: instala as proteções antes de importar a aplicação.
if __name__ == "__main__":
    from suporte_testes import executar_arquivo
    raise SystemExit(executar_arquivo(__file__))

import sqlite3
import unittest
from unittest.mock import patch
from conasems.mensageria.campaign_collections_schema import create_schema
from conasems.mensageria.analytics_schema import DDL
from conasems.mensageria.services.collection_analytics import report, metrics, finance_summary

class Tests(unittest.TestCase):
    def setUp(self):
        self.c=sqlite3.connect(":memory:")
        self.c.row_factory=sqlite3.Row
        self.c.executescript("""
        CREATE TABLE campaigns(id INTEGER PRIMARY KEY,name TEXT,status TEXT,template_name TEXT,language TEXT);
        CREATE TABLE campaign_recipients(id INTEGER PRIMARY KEY,campaign_id INTEGER,contact_id INTEGER,status TEXT,attempts INTEGER,message_id INTEGER);
        CREATE TABLE messages(id INTEGER PRIMARY KEY,contact_id INTEGER,direction TEXT,created_at TEXT,event_at TEXT);
        CREATE TABLE templates(meta_id TEXT,name TEXT,language TEXT,status TEXT);
        INSERT INTO campaigns VALUES(1,'A','completed','aula','pt_BR'),(2,'B','completed','aula','pt_BR'),(3,'Outra','completed','aula','pt_BR');
        INSERT INTO campaign_recipients VALUES(1,1,1,'read',1,1),(2,1,2,'delivered',1,2),
          (3,2,1,'read',1,3),(4,2,3,'failed',1,NULL),(5,2,4,'cancelled',0,NULL),
          (6,3,5,'read',1,4);
        INSERT INTO messages VALUES
          (1,1,'outbound','2026-01-01T10:00:00+00:00',NULL),
          (2,2,'outbound','2026-01-01T10:00:00+00:00',NULL),
          (3,1,'outbound','2026-01-01T12:00:00+00:00',NULL),
          (4,5,'outbound','2026-01-01T10:00:00+00:00',NULL),
          (5,1,'inbound','2026-01-01T09:00:00+00:00',NULL),
          (6,1,'inbound','2026-01-01T11:00:00+00:00',NULL),
          (7,1,'inbound','2026-01-01T13:00:00+00:00',NULL),
          (8,2,'inbound','2026-01-01T13:00:00+00:00',NULL),
          (9,5,'inbound','2026-01-01T13:00:00+00:00',NULL),
          (10,1,'inbound','2026-01-01T14:00:00+00:00','2026-01-01T08:00:00+00:00');
        INSERT INTO templates VALUES('100','aula','pt_BR','APPROVED'),('101','aula','en','APPROVED');
        """)
        create_schema(self.c)
        self.c.executescript(DDL)
        self.c.executescript("""
        INSERT INTO campaign_collections VALUES(1,'a','Aula','aula','pt_BR','teste','2026-01-01');
        INSERT INTO campaign_collection_sets VALUES(1,1,'Manhã','teste','2026-01-01'),(2,1,'Tarde','teste','2026-01-01');
        INSERT INTO template_analytics_daily VALUES
          ('w','100','2026-01-01',10,9,8,5,4,'[]','2026-01-02'),
          ('w','100','2026-01-02',0,1,1,NULL,1,'[]','2026-01-03'),
          ('other','100','2026-01-01',10,9,8,999,999,'[]','2026-01-02'),
          ('w','101','2026-01-01',10,9,8,999,999,'[]','2026-01-02');
        """)
        self.c.execute("PRAGMA query_only=ON")

    def tearDown(self):
        self.c.close()

    def load(self,**kw):
        return report(self.c,1,waba="w",start="2026-01-01",end="2026-01-02",**kw)

    def test_metrics(self):
        p=self.load()
        self.assertEqual(p["metrics"]["total"],5)
        self.assertEqual(p["metrics"]["attempted"],4)
        self.assertEqual(p["metrics"]["delivered"],3)
        self.assertEqual(p["metrics"]["read"],2)
        self.assertEqual(p["metrics"]["delivery_rate"],"75,0%")
        self.assertEqual(p["metrics"]["read_rate"],"66,7%")
        self.assertEqual(p["distinct_contacts"],4)
        self.assertNotIn("financial",p)

    def test_responses(self):
        p=self.load()
        self.assertEqual((p["inbound"],p["respondents"]),(3,2))
        self.assertEqual([(s["inbound"],s["respondents"]) for s in p["sets"]],[(2,2),(1,1)])

    def test_clicks_isolation_and_missing(self):
        p=self.load()
        t=p["meta"]["templates"]
        self.assertEqual(len(t),1)
        self.assertEqual(t[0]["totals"]["clicks"],5)
        self.assertEqual(t[0]["totals"]["unique_clicks"],5)
        self.assertIn("clicks",t[0]["partial"])
        self.assertNotIn("clicks",p["metrics"])
        self.assertTrue(all("clicks" not in x for x in p["sets"]))
        t=report(self.c,1,waba="w",start="2026-01-03",end="2026-01-03")["meta"]["templates"][0]
        self.assertIsNone(t["totals"]["clicks"])
        self.assertIsNone(report(self.c,999))

    def test_invalid_and_empty(self):
        self.assertIsNone(metrics({},0)["read_rate"])
        with self.assertRaises(ValueError):
            report(self.c,1,waba="w",start="2026-01-02",end="2026-01-01")

    def test_finance(self):
        def mock(c,campaign_id):
            return {"groups":[{"committed_micros":100000*campaign_id,"apured_micros":90000*campaign_id,"confirmed_micros":0}],
              "records":2,"unresolved":1,"counts":{"billable":1}}
        with patch("conasems.mensageria.services.financial_apuration.summarize",side_effect=mock):
            p=self.load(finance=True)
        self.assertEqual(p["financial"]["committed_micros"],300000)
        self.assertEqual(p["financial"]["apured_micros"],270000)
        self.assertEqual(p["financial"]["unresolved"],2)
        self.assertEqual(p["sets"][0]["finance"]["committed"],"R$ 0,10")

