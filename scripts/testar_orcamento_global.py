"""Testes isolados: SQLite em memória, sem Meta, sem base real."""

# Entrada padronizada: instala as proteções antes de importar a aplicação.
if __name__ == "__main__":
    from suporte_testes import executar_arquivo
    raise SystemExit(executar_arquivo(__file__))

import sqlite3
import unittest
from unittest.mock import patch,MagicMock
from types import SimpleNamespace
from conasems.mensageria.campaign_collections_schema import create_schema
from conasems.mensageria.financial_schema import FINANCIAL_SCHEMA
from conasems.mensageria.services.collection_finance import (
    overview,set_budget,assert_global_balance,assert_allocation
)
from conasems.mensageria.services.finance import FinanceService
from conasems.mensageria.services.financial_reservation import (
    FinancialReservationService,FinancialBlockError
)
from conasems.mensageria.services import finance,financial_reservation
from conasems.mensageria.exceptions import MensageriaError


class Tests(unittest.TestCase):
    def setUp(self):
        self.c=sqlite3.connect(":memory:")
        self.c.row_factory=sqlite3.Row
        self.c.executescript("""
        CREATE TABLE campaigns(id INTEGER PRIMARY KEY,name TEXT);
        INSERT INTO campaigns VALUES(1,'A'),(2,'B'),(3,'Independente');
        CREATE TABLE campaign_recipients(id INTEGER PRIMARY KEY,status TEXT);
        INSERT INTO campaign_recipients VALUES(1,'processing'),(2,'processing'),(3,'processing'),(4,'processing');
        CREATE TABLE messages(id INTEGER PRIMARY KEY);
        """)
        self.c.executescript(FINANCIAL_SCHEMA)
        create_schema(self.c)
        self.c.execute("""INSERT INTO campaign_collections
            VALUES(1,'teste','Teste','aula','pt_BR','teste','2026-12-17')""")
        self.c.execute("""INSERT INTO campaign_collection_sets VALUES
            (1,1,'A','teste','2026-12-17'),(2,1,'B','teste','2026-12-17')""")
        self.c.execute("""INSERT INTO financial_rates
            (id,category,country,currency,amount_micros,effective_from,source,created_by,created_at)
            VALUES(1,'UTILITY','BR','BRL',35000,'2026-12-01','teste','teste','2026-12-01')""")
        self.c.commit()
        self.proxy=MagicMock(wraps=self.c)
        self.proxy.close.return_value=None

    def tearDown(self):
        self.c.close()

    def global_budget(self,amount="100"):
        return set_budget(self.c,1,amount,"teste","justificativa")

    def child_budget(self,cid,amount):
        with patch.object(finance,"get_connection",return_value=self.proxy):
            return FinanceService().set_campaign_budget(cid,amount,"teste","justificativa")

    def ledger(self,cid,rid,estimate,status="estimated",confirmed=None):
        self.c.execute("""INSERT INTO financial_ledger(campaign_id,recipient_id,rate_id,
            category,country,currency,accounting_month,estimated_micros,confirmed_micros,
            status,reserved_at,updated_at) VALUES(?,?,1,'UTILITY','BR','BRL','2026-12',?,?,?,?,?)""",
            (cid,rid,estimate,confirmed,status,"2026-12-17","2026-12-17"))
        self.c.commit()

    def test_missing_and_independent(self):
        with self.assertRaises(MensageriaError):
            self.child_budget(1,"20")
        with self.assertRaises(MensageriaError):
            assert_global_balance(self.c,1,1)
        self.child_budget(3,"10")
        assert_global_balance(self.c,3,999999999)

    def test_distribution_and_reduction(self):
        self.global_budget()
        self.child_budget(1,"60")
        self.child_budget(2,"40")
        self.assertEqual(overview(self.c,1)["undistributed_micros"],0)
        with self.assertRaises(MensageriaError): self.child_budget(2,"41")
        with self.assertRaises(MensageriaError): self.global_budget("99")
        self.child_budget(1,"50")
        self.global_budget("90")
        self.assertEqual(overview(self.c,1)["allocated_micros"],90000000)

    def test_confirmed_and_uncertain(self):
        self.global_budget()
        self.child_budget(1,"60")
        self.child_budget(2,"40")
        self.ledger(1,1,10000000,"confirmed",8000000)
        self.ledger(2,2,5000000,"uncertain")
        self.ledger(2,3,1000000,"released")
        state=overview(self.c,1)
        self.assertEqual(state["committed_micros"],13000000)
        self.assertEqual(state["available_micros"],87000000)
        with self.assertRaises(MensageriaError): assert_global_balance(self.c,2,87000001)
        assert_global_balance(self.c,2,87000000)

    def test_real_cost_over_allocation(self):
        self.global_budget()
        self.child_budget(1,"60")
        self.child_budget(2,"40")
        self.ledger(1,1,60000000,"confirmed",62000000)
        state=overview(self.c,1)
        self.assertTrue(state["overallocated"])
        self.assertEqual(state["undistributed_micros"],-2000000)
        with self.assertRaises(MensageriaError): assert_global_balance(self.c,2,1)
        with self.assertRaises(MensageriaError): self.global_budget("101")
        self.global_budget("102")
        assert_global_balance(self.c,2,1)

    def test_audit_and_atomicity(self):
        self.global_budget()
        count=self.c.execute("SELECT COUNT(*) FROM financial_audit").fetchone()[0]
        with patch.object(FinanceService,"audit",side_effect=RuntimeError("falha de auditoria")):
            with self.assertRaises(RuntimeError): self.global_budget("200")
        self.assertEqual(overview(self.c,1)["limit_micros"],100000000)
        self.assertEqual(self.c.execute("SELECT COUNT(*) FROM financial_audit").fetchone()[0],count)

    def test_dispatch_reservation(self):
        # Simula distribuição legada anterior à autorização global.
        self.c.execute("""INSERT INTO financial_campaign_budgets
            (campaign_id,currency,limit_micros,approved_by,reason,created_at,updated_at)
            VALUES(1,'BRL',35000,'teste','teste','x','x')""")
        self.c.execute("""INSERT INTO financial_monthly_budgets
            (month,currency,limit_micros,approved_by,reason,created_at,updated_at)
            VALUES('2026-12','BRL',100000000,'teste','teste','x','x')""")
        self.c.commit()
        recipient={"recipient_id":1,"campaign_id":1,"phone":"5561999999999"}
        template={"category":"UTILITY","status":"APPROVED"}
        with patch.object(FinanceService,"today",return_value="2026-12-17"), \
             patch.object(financial_reservation.ContactService,"normalize_phone",side_effect=lambda p:p), \
             patch.object(financial_reservation.phonenumbers,"parse",return_value=SimpleNamespace(country_code=55)):
            self.c.execute("BEGIN IMMEDIATE")
            with self.assertRaises(FinancialBlockError):
                FinancialReservationService.reserve(self.c,recipient,template)
            self.c.rollback()
            self.assertEqual(self.c.execute("SELECT COUNT(*) FROM financial_ledger").fetchone()[0],0)
            self.global_budget("0.035")
            self.c.execute("BEGIN IMMEDIATE")
            reservation=FinancialReservationService.reserve(self.c,recipient,template)
            self.assertEqual(reservation["estimated_micros"],35000)
            self.assertEqual(FinancialReservationService.validate_reservation(self.c,1),(True,None))
            self.assertEqual(overview(self.c,1)["available_micros"],0)
            self.c.rollback()
            self.assertEqual(overview(self.c,1)["available_micros"],35000)

    def test_historical_migration(self):
        from migrar_orcamento_global import migrate
        from conasems.mensageria.services.campaign_collections import HISTORY
        self.c.execute("DELETE FROM campaign_collection_sets")
        self.c.execute("DELETE FROM campaign_collections")
        self.c.execute("DELETE FROM campaigns")
        self.c.execute("ALTER TABLE campaigns ADD COLUMN status TEXT")
        self.c.execute("ALTER TABLE campaigns ADD COLUMN template_name TEXT")
        self.c.execute("ALTER TABLE campaigns ADD COLUMN language TEXT")
        for i,(key,name,template,lang,audience,sets) in enumerate(HISTORY,1):
            self.c.execute("INSERT INTO campaign_collections VALUES(?,?,?,?,?,'teste','x')",
                           (i,key,name,template,lang))
            for cid,period,lot,count in sets:
                self.c.execute("INSERT INTO campaigns VALUES(?,?,'completed',?,?)",(cid,name,template,lang))
                self.c.execute("INSERT INTO campaign_collection_sets VALUES(?,?,?,'teste','x')",(cid,i,lot))
                self.c.execute("""INSERT INTO financial_campaign_budgets
                    (campaign_id,currency,limit_micros,approved_by,reason,created_at,updated_at)
                    VALUES(?,'BRL',?,'teste','teste','x','x')""",(cid,count*35000))
        self.c.commit()
        simulation=migrate(self.c,False,True,"teste")
        self.assertEqual([r["acao"] for r in simulation["historico"]],["consolidado","consolidado"])
        self.assertEqual(self.c.execute("SELECT COUNT(*) FROM financial_collection_budgets").fetchone()[0],0)
        migrate(self.c,True,True,"teste")
        self.assertEqual(overview(self.c,1)["limit_micros"],160580000)
        self.assertEqual(overview(self.c,2)["limit_micros"],195860000)
        count=self.c.execute("SELECT COUNT(*) FROM financial_audit").fetchone()[0]
        self.assertEqual([r["acao"] for r in migrate(self.c,True,True,"teste")["historico"]],["preservado","preservado"])
        self.assertEqual(self.c.execute("SELECT COUNT(*) FROM financial_audit").fetchone()[0],count)

