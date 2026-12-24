"""Testes isolados — não usam a base de produção nem a API."""

# Entrada padronizada: instala as proteções antes de importar a aplicação.
if __name__ == "__main__":
    from suporte_testes import executar_arquivo
    raise SystemExit(executar_arquivo(__file__))

import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from conasems.mensageria.services import occurrences as s
from conasems.mensageria.exceptions import MensageriaError

class Tests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.db=Path(self.tmp.name)/"test.sqlite3"
        self.patch=patch.object(s,"get_connection",self.connection)
        self.patch.start()
        self.addCleanup(self.patch.stop)
        c=self.connection()
        c.executescript("""
            CREATE TABLE campaigns(id INTEGER PRIMARY KEY,name,template_name,language);
            CREATE TABLE campaign_recipients(id INTEGER PRIMARY KEY,campaign_id,contact_id,status,
                message_id,attempts,updated_at,last_attempt_at,error_code,error_message);
            CREATE TABLE campaign_collections(id INTEGER PRIMARY KEY,name);
            CREATE TABLE campaign_collection_sets(campaign_id PRIMARY KEY,collection_id,label);
            CREATE TABLE message_status(id INTEGER PRIMARY KEY,message_id,status,event_at,error_code,error_message);
            CREATE TABLE dispatch_audit(id INTEGER PRIMARY KEY,recipient_id,action,previous_status,new_status,operator,reason,created_at);
            INSERT INTO campaigns VALUES(3,'Envio 1','modelo','pt_BR'),(4,'Envio 2','modelo','pt_BR');
            INSERT INTO campaign_collections VALUES(1,'Campanha A');
            INSERT INTO campaign_collection_sets VALUES(3,1,'Lote 1');
            INSERT INTO campaign_recipients VALUES
                (1,3,10,'failed',100,1,'2026-12-18T02:30:00+00:00',NULL,NULL,NULL),
                (2,3,11,'uncertain',NULL,1,'2026-12-18T03:30:00+00:00',NULL,'131016','Timeout'),
                (3,4,12,'skipped',NULL,0,'2026-12-18T04:30:00+00:00',NULL,'consent','Impedido'),
                (4,3,13,'read',101,1,'2026-12-18T05:30:00+00:00',NULL,NULL,NULL),
                (5,4,14,'failed',NULL,1,'2026-12-18T05:30:00+00:00',NULL,'131016','Erro'),
                (6,4,15,'failed',NULL,1,'2026-12-18T05:30:00+00:00',NULL,'131021','Erro'),
                (7,4,16,'failed',NULL,1,'2026-12-18T05:30:00+00:00',NULL,'outro','Erro');
            INSERT INTO message_status VALUES
                (1,100,'failed','2026-12-18T02:29:00+00:00','131026','Falha'),
                (2,100,'sent','2026-12-18T02:28:00+00:00',NULL,NULL);
            INSERT INTO dispatch_audit VALUES(1,1,'action','processing','failed','test','reason','2026-12-18T02:30:00+00:00');
        """)
        s.migrate(c)
        s.migrate(c)
        c.commit()
        c.close()

    def connection(self):
        c=sqlite3.connect(self.db)
        c.row_factory=sqlite3.Row
        c.execute("PRAGMA foreign_keys=ON")
        return c

    def test_listing_filters_and_classification(self):
        result=s.listing({})
        self.assertEqual(result["counts"],dict(total=6,failed=4,uncertain=1,skipped=1,pending=6))
        self.assertEqual(sum(g["total"] for g in result["groups"]),6)
        self.assertEqual(s.listing({"campaign":"1"})["counts"]["total"],2)
        self.assertEqual(s.listing({"set":"4"})["counts"]["total"],4)
        self.assertEqual(s.listing({"category":"temporary"})["counts"]["total"],1)
        self.assertEqual(s.listing({"category":"blocked"})["counts"]["total"],1)
        self.assertEqual(s.listing({"category":"unknown"})["counts"]["total"],1)
        self.assertEqual(s.listing({"code":"131026"})["counts"]["total"],1)
        self.assertEqual(s.listing({"start":"2026-12-17","end":"2026-12-17"})["counts"]["total"],1)
        self.assertEqual(s.listing({"start":"2026-12-18"})["counts"]["total"],5)
        with self.assertRaises(MensageriaError): s.listing({"start":"2026-12-19","end":"2026-12-18"})

    def group(self, code, status="failed", args=None):
        args=args or {}
        g=next(g for g in s.listing(args)["groups"] if g["error_code"]==code and g["status"]==status)
        return s.group_preview(args,g["key"])

    def add_failures(self,n):
        c=self.connection()
        c.executemany("""INSERT INTO campaign_recipients VALUES(?,?,?,'failed',NULL,1,
            '2026-12-18T05:30:00+00:00',NULL,'131026',?)""",
            [(i,3 if i%2 else 4,i,"Motivo "+str(i%3)) for i in range(20,20+n)])
        c.commit()
        c.close()

    def test_274_in_one_action_optional_note(self):
        self.add_failures(273)
        c=self.connection()
        before=[tuple(r) for r in c.execute("SELECT * FROM campaign_recipients")]
        events=[tuple(r) for r in c.execute("SELECT * FROM message_status")]
        audit=[tuple(r) for r in c.execute("SELECT * FROM dispatch_audit")]
        item=self.group("131026")
        self.assertEqual(item["group"]["total"],274)
        self.assertEqual(len(item["rows"]),50)
        self.assertEqual(item["pages"],6)
        result=s.review_group({},item["group"]["key"],item["token"],"admin")
        self.assertEqual(result,274)
        self.assertEqual(self.group("131026")["group"]["pending"],0)
        self.assertEqual(self.group("131026")["group"]["reviewed"],274)
        self.assertEqual(s.listing({"review":"pending"})["counts"]["total"],5)
        self.assertEqual(s.detail(1)["reviews"][0]["operator"],"admin")
        self.assertEqual(s.detail(1)["reviews"][0]["reason"],"")
        self.assertEqual(c.execute("SELECT COUNT(DISTINCT created_at) FROM occurrence_reviews").fetchone()[0],1)
        for table,original in [("campaign_recipients",before),("message_status",events),("dispatch_audit",audit)]:
            self.assertEqual(original,[tuple(r) for r in c.execute("SELECT * FROM "+table)])
        c.close()
        with self.assertRaises(MensageriaError):
            s.review_group({},item["group"]["key"],item["token"],"admin")

    def test_scope_and_different_operational_states(self):
        self.add_failures(4)
        args={"campaign":"1"}
        item=self.group("131026",args=args)
        n=item["group"]["pending"]
        self.assertEqual(n,3)
        self.assertEqual(s.review_group(args,item["group"]["key"],item["token"],"admin","Verificado"),n)
        self.assertEqual(self.group("131026")["group"]["pending"],2)
        uncertain=self.group("131016","uncertain")
        s.review_group({},uncertain["group"]["key"],uncertain["token"],"admin")
        self.assertEqual(self.group("131016","failed")["group"]["pending"],1)
        self.assertEqual(s.detail(2)["status"],"uncertain")

    def test_late_updates_and_new_members(self):
        item=self.group("131026")
        self.add_failures(1)
        with self.assertRaises(MensageriaError):
            s.review_group({},item["group"]["key"],item["token"],"admin")
        item=self.group("131026")
        s.review_group({},item["group"]["key"],item["token"],"admin")
        c=self.connection()
        c.execute("UPDATE campaign_recipients SET attempts=2 WHERE id=1")
        c.commit()
        c.close()
        self.assertEqual(self.group("131026")["group"]["pending"],1)
        self.assertEqual(len(s.detail(1)["reviews"]),1)
        self.assertIsNone(s.detail(1)["review_id"])

    def test_previous_review_preserved_and_rollback(self):
        item=self.group("131026")
        s.review_group({},item["group"]["key"],item["token"],"old","Análise anterior")
        self.add_failures(3)
        item=self.group("131026")
        c=self.connection()
        c.execute("CREATE TRIGGER reject_record BEFORE INSERT ON occurrence_reviews WHEN NEW.recipient_id=21 BEGIN SELECT RAISE(ABORT,'teste'); END")
        c.commit()
        c.close()
        with self.assertRaises(sqlite3.IntegrityError):
            s.review_group({},item["group"]["key"],item["token"],"admin")
        self.assertEqual(self.group("131026")["group"]["pending"],3)
        self.assertEqual(s.detail(1)["reviews"][0]["operator"],"old")
        self.assertEqual(self.group("131026")["group"]["reviewed"],1)
        with self.assertRaises(MensageriaError):
            s.review_group({},item["group"]["key"],item["token"],"admin","a"*1001)

    def test_missing_code_separate_by_reason(self):
        c=self.connection()
        c.executemany("""INSERT INTO campaign_recipients VALUES(?,4,?,'failed',NULL,1,
            '2026-12-18T05:30:00+00:00',NULL,NULL,?)""",
            [(20,20,"Motivo A"),(21,21,"Motivo B"),(22,22,"Motivo A")])
        c.commit()
        c.close()
        groups=[g for g in s.listing({})["groups"] if not g["error_code"]]
        self.assertEqual(sorted(g["total"] for g in groups),[1,2])
        g=next(g for g in groups if g["reason_key"]=="Motivo A")
        item=s.group_preview({},g["key"])
        s.review_group({},g["key"],item["token"],"admin")
        self.assertIsNone(s.detail(21)["review_id"])

    def test_scope_token_and_group_pagination(self):
        self.add_failures(60)
        g=self.group("131026")
        a,b=g,s.group_preview({},g["group"]["key"],2)
        self.assertEqual((len(a["rows"]),len(b["rows"]),b["pages"]),(50,11,2))
        self.assertFalse({r["id"] for r in a["rows"]}&{r["id"] for r in b["rows"]})
        with self.assertRaises(MensageriaError):
            s.review_group({"campaign":"1"},g["group"]["key"],g["token"],"admin")

