"""Testes com SQLite temporário: nenhuma cobrança, envio ou dado de produção."""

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
from conasems.mensageria.monthly_billing_schema import create_schema
from conasems.mensageria.services import monthly_billing as service
from conasems.mensageria.exceptions import MensageriaError


class Tests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path=Path(tmp.name)/"test.sqlite"
        self.addCleanup(patch.stopall)
        patch.object(service,"get_connection",self.connect).start()
        patch.object(service.FinanceService,"today",return_value="2027-01-02").start()
        self.apured=35000
        patch.object(service,"summarize",side_effect=self.report).start()
        c=self.connect()
        c.executescript(FINANCIAL_SCHEMA)
        create_schema(c)
        create_schema(c)
        c.execute("INSERT INTO financial_rates VALUES(1,'UTILITY','BR','BRL',35000,'2026-12-01','fonte','admin','t')")
        c.execute("""INSERT INTO financial_ledger
            (id,campaign_id,recipient_id,rate_id,category,accounting_month,estimated_micros,status,reserved_at,updated_at)
            VALUES(1,1,1,1,'UTILITY','2026-12',35000,'estimated','t','t')""")
        c.execute("""INSERT INTO financial_monthly_budgets
            (month,currency,limit_micros,approved_by,reason,created_at,updated_at)
            VALUES('2026-12','BRL',400000000,'admin','Teste','t','t')""")
        c.commit()
        c.close()

    def report(self, conn, month):
        return dict(apured_micros=self.apured,records=1,unresolved=0,counts={"billable":1},
                    groups=[dict(committed_micros=35000,confirmed_micros=0)])

    def connect(self):
        c=sqlite3.connect(self.path)
        c.row_factory=sqlite3.Row
        return c

    def rows(self,table):
        c=self.connect()
        try:
            return [dict(r) for r in c.execute("SELECT * FROM "+table)]
        finally:
            c.close()

    def save(self,billed="0,04",token=None,reference="doc A",reason="Conferência",ack=True,month="2026-12"):
        if token is None:
            token=service.get_preview(month)["token"]
        return service.record_month(month,billed,reference,reason,"admin",token,ack)

    def test_record_no_ledger_or_budget_change(self):
        ledger=self.rows("financial_ledger")
        budget=self.rows("financial_monthly_budgets")
        self.assertTrue(self.save())
        result=service.get_preview("2026-12")
        self.assertEqual(result["current_difference"],0)
        self.assertEqual(result["record"]["revision"],1)
        self.assertEqual(ledger,self.rows("financial_ledger"))
        self.assertEqual(budget,self.rows("financial_monthly_budgets"))
        self.assertEqual(self.rows("financial_audit")[0]["action"],"record_monthly_billing")

    def test_revision_and_stale_token(self):
        token=service.get_preview("2026-12")["token"]
        self.save(token=token)
        with self.assertRaises(MensageriaError):
            self.save("0,07",token=token)
        self.assertTrue(self.save("0,07",reference="doc A e B",reason="Correção"))
        self.assertEqual(len(self.rows("financial_monthly_reconciliations")),1)
        self.assertEqual(self.rows("financial_monthly_reconciliations")[0]["revision"],2)
        self.assertEqual(len(self.rows("financial_audit")),2)
        self.assertFalse(self.save("0,07",reference="doc A e B",reason="Correção"))

    def test_late_apuration(self):
        self.save()
        token=service.get_preview("2026-12")["token"]
        self.apured=70000
        result=service.get_preview("2026-12")
        self.assertTrue(result["changed_since_record"])
        self.assertEqual(result["current_difference"],-30000)
        self.assertEqual(result["saved_difference"],0)
        with self.assertRaises(MensageriaError):
            self.save("0,07",token=token)

    def test_validation(self):
        for billed in ("", "-1", "1.234,56", "0,035", "NaN"):
            with self.assertRaises(MensageriaError):
                self.save(billed)
        for opts in ({"ack":False},{"reference":""},{"reason":"","billed":"0,07"},{"month":"2027-01"}):
            with self.assertRaises(MensageriaError):
                self.save(**opts)
        self.assertEqual(self.rows("financial_monthly_reconciliations"),[])

    def test_equal_initial_without_reason(self):
        self.assertTrue(self.save(reason=""))
        self.assertEqual(self.rows("financial_monthly_reconciliations")[0]["reason"],
                         "Fechamento mensal sem divergência.")
        with self.assertRaises(MensageriaError):
            self.save(reason="")
        self.assertEqual(len(self.rows("financial_audit")),1)

    def test_audit_rollback(self):
        with patch.object(service.FinanceService,"audit",side_effect=sqlite3.IntegrityError("teste")):
            with self.assertRaises(sqlite3.IntegrityError):
                self.save()
        self.assertEqual(self.rows("financial_monthly_reconciliations"),[])


