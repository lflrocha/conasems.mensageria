"""Testes sem acesso à base de produção ou à Meta."""

# Entrada padronizada: instala as proteções antes de importar a aplicação.
if __name__ == "__main__":
    from suporte_testes import executar_arquivo
    raise SystemExit(executar_arquivo(__file__))

import sqlite3
import unittest
from conasems.mensageria.services.campaign_collections import (
    HISTORY, migrate_history, summarize, consolidated_status
)


class Tests(unittest.TestCase):
    def setUp(self):
        self.conn = sqlite3.connect(":memory:")
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript("""
            CREATE TABLE campaigns(id INTEGER PRIMARY KEY, name TEXT, template_name TEXT,
                language TEXT, status TEXT);
            CREATE TABLE campaign_recipients(id INTEGER PRIMARY KEY, campaign_id INTEGER,
                contact_id INTEGER,status TEXT);
            CREATE TABLE financial_campaign_budgets(id INTEGER PRIMARY KEY, campaign_id INTEGER,
                currency TEXT,limit_micros INTEGER);
            CREATE TABLE financial_ledger(campaign_id INTEGER,currency TEXT,status TEXT,
                estimated_micros INTEGER,confirmed_micros INTEGER);
        """)
        contact = 0
        for _, _, template, lang, audience, sets in HISTORY:
            for cid, period, lot, count in sets:
                self.conn.execute("INSERT INTO campaigns VALUES(?,?,?,?,?)",
                    (cid,f"Insulinoterapia 2026-12-17 - {audience} - {period} - {lot}",
                     template,lang,"completed"))
                self.conn.executemany("INSERT INTO campaign_recipients VALUES(NULL,?,?,?)",
                    [(cid, contact+i, ("read" if i==0 else "delivered")) for i in range(count)])
                contact += count
                self.conn.execute("INSERT INTO financial_campaign_budgets VALUES(NULL,?,?,?)",
                                  (cid,"BRL",count*35000))
                self.conn.execute("INSERT INTO financial_ledger VALUES(?,?,?,?,?)",
                                  (cid,"BRL","estimated",count*35000,None))
        self.conn.commit()

    def tearDown(self):
        self.conn.close()

    def migrate(self, confirm=True):
        return migrate_history(self.conn,operator="teste",confirm=confirm)

    def originals(self):
        return (list(map(tuple,self.conn.execute("SELECT * FROM campaigns ORDER BY id"))),
                list(map(tuple,self.conn.execute("SELECT * FROM campaign_recipients ORDER BY id"))),
                list(map(tuple,self.conn.execute("SELECT * FROM financial_ledger"))))

    def no_schema(self):
        self.assertIsNone(self.conn.execute(
            "SELECT 1 FROM sqlite_master WHERE name='campaign_collections'"
        ).fetchone())

    def test_simulation_and_preservation(self):
        before = self.originals()
        self.assertEqual(self.migrate(False)["total_destinatarios"],10184)
        self.no_schema()
        self.assertEqual(self.originals(),before)
        self.migrate()
        self.assertEqual(self.originals(),before)

    def test_repeat_and_metrics(self):
        self.migrate()
        again = self.migrate()
        self.assertEqual([c["novos_vinculos"] for c in again["campanhas"]],[0,0])
        parents = {p["template_name"]:p for p in summarize(self.conn,finance=True)}
        a = parents["matricula_aulas_nao_iniciadas"]
        b = parents["notificacao_pendencias_academicas"]
        self.assertEqual((a["total"],b["total"]),(4588,5596))
        self.assertEqual(a["delivered"],4588)
        self.assertEqual(a["read"],4)
        self.assertEqual(a["distinct_contacts"],4588)
        self.assertEqual(a["finance"]["sum_limits"],"R$ 160,58")
        self.assertEqual(b["finance"]["committed"],"R$ 195,86")
        self.assertNotIn("finance",summarize(self.conn)[0])
        self.assertEqual(len(summarize(self.conn,a["id"])),1)
        self.assertEqual(summarize(self.conn,999),[])

    def test_inconsistent_history_rolls_back(self):
        # Falha no segundo agrupamento também deve desfazer o primeiro.
        self.conn.execute("UPDATE campaigns SET language='pt_BR' WHERE id=6")
        self.conn.commit()
        with self.assertRaises(ValueError):
            self.migrate()
        self.no_schema()

    def test_duplicate_blocks(self):
        self.conn.execute("""UPDATE campaign_recipients SET contact_id=(
            SELECT MIN(contact_id) FROM campaign_recipients WHERE campaign_id=7)
            WHERE id=(SELECT MIN(id) FROM campaign_recipients WHERE campaign_id=3)""")
        self.conn.commit()
        with self.assertRaises(ValueError):
            self.migrate()
        self.no_schema()

    def test_wrong_count_and_status(self):
        self.conn.execute("DELETE FROM campaign_recipients WHERE id=(SELECT MIN(id) FROM campaign_recipients)")
        self.conn.commit()
        with self.assertRaises(ValueError):
            self.migrate()
        self.no_schema()

    def test_conflict(self):
        self.migrate()
        self.conn.execute("UPDATE campaign_collection_sets SET label='alterado' WHERE campaign_id=10")
        self.conn.commit()
        with self.assertRaises(ValueError):
            self.migrate()
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM campaign_collection_sets").fetchone()[0],8)

    def test_status(self):
        self.assertEqual(consolidated_status(["completed"]*4),"completed")
        self.assertEqual(consolidated_status(["completed","running"]),"running")
        self.assertEqual(consolidated_status(["completed","paused"]),"paused")
        self.assertEqual(consolidated_status(["completed","cancelled"]),"mixed")


