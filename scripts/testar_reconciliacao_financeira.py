
import os
import json
import sqlite3
import tempfile

from conasems.mensageria.storage import get_connection
from conasems.mensageria.exceptions import MensageriaError

from conasems.mensageria.services.identity import now
from conasems.mensageria.services.finance import FinanceService
from conasems.mensageria.services.pricing import PricingService

from conasems.mensageria.services.financial_reconciliation import (
    FinancialReconciliationService
)


def main():

    with tempfile.TemporaryDirectory() as directory:

        test_db = os.path.join(
            directory,
            "test.db"
        )

        source = get_connection()
        target = sqlite3.connect(test_db)

        try:

            source.backup(target)

        finally:

            source.close()
            target.close()

        os.environ["MENSAGERIA_DB_PATH"] = test_db
        os.environ["MENSAGERIA_DISPATCHER_ENABLED"] = "false"

        conn = get_connection()

        try:

            actual_db = conn.execute(
                "PRAGMA database_list"
            ).fetchone()[2]

            if (
                os.path.realpath(actual_db)
                != os.path.realpath(test_db)
            ):

                raise RuntimeError(
                    "Banco temporario nao selecionado."
                )

            for table in (
                "message_pricing",
                "financial_ledger",
                "financial_rates",
                "financial_audit"
            ):

                conn.execute(
                    f"DELETE FROM {table}"
                )

            assert conn.execute("""
                SELECT id
                FROM messages
                WHERE id = 41
            """).fetchone()

            conn.execute("""
                DELETE FROM message_status
                WHERE message_id = 41
            """)

            conn.commit()

        finally:

            conn.close()

        def add_pricing(billable, timestamp):

            conn = get_connection()

            try:

                conn.execute("BEGIN IMMEDIATE")

                payload = {
                    "pricing": {
                        "billable": billable,
                        "pricing_model": "PMP",
                        "category": "utility",
                        "type": (
                            "regular"
                            if billable
                            else "free_entry_point"
                        )
                    }
                }

                cursor = conn.execute("""
                    INSERT INTO message_status (
                        message_id,
                        status,
                        event_at,
                        payload,
                        created_at
                    )

                    VALUES (
                        41, 'delivered', ?, ?, ?
                    )

                """, (
                    timestamp,
                    json.dumps(payload),
                    now()
                ))

                status_id = cursor.lastrowid

                result = PricingService.process(
                    conn,
                    status_id
                )

                conn.commit()

                return status_id, result

            finally:

                conn.close()

        def classification():

            conn = get_connection()

            try:

                return PricingService.classification(
                    conn,
                    41
                )["classification"]

            finally:

                conn.close()

        print("\nTESTE 1: COBRANCA DESCONHECIDA")

        assert classification() == "unknown"

        print("\nTESTE 2: MENSAGEM COBRAVEL")

        status_id, result = add_pricing(
            True,
            "2026-12-16T12:00:00+00:00"
        )

        assert result == "inserted"
        assert classification() == "billable"

        print("\nTESTE 3: IDEMPOTENCIA")

        conn = get_connection()

        try:

            result = PricingService.process(
                conn,
                status_id
            )

            assert result == "unchanged"

            conn.commit()

        finally:

            conn.close()

        print("\nTESTE 4: INFORMACOES CONTRADITORIAS")

        add_pricing(
            False,
            "2026-12-16T12:01:00+00:00"
        )

        assert classification() == "conflict"

        print("\nTESTE 5: MENSAGEM GRATUITA")

        conn = get_connection()

        try:

            conn.execute("""
                DELETE FROM message_pricing
                WHERE billable = 1
            """)

            conn.commit()

        finally:

            conn.close()

        assert classification() == "free"

        print("\nTESTE 6: RECONCILIACAO RETROATIVA")

        pricing = PricingService()

        result = pricing.reconcile(
            dry_run=True
        )

        assert result["inserted"] >= 1

        assert classification() == "free"

        result = pricing.reconcile()

        assert result["inserted"] >= 1

        assert classification() == "conflict"

        print("\nTESTE 7: REGISTRO FINANCEIRO")

        finance = FinanceService()

        rate = finance.create_rate(
            category="UTILITY",
            amount="0.035",
            effective_from="2026-12-01",
            source="Tarifa ficticia",
            operator="teste"
        )

        conn = get_connection()

        try:

            cursor = conn.execute("""
                INSERT INTO financial_ledger (
                    campaign_id,
                    recipient_id,
                    message_id,
                    rate_id,
                    category,
                    country,
                    currency,
                    accounting_month,
                    estimated_micros,
                    status,
                    reserved_at,
                    updated_at
                )

                VALUES (
                    1, 1, 41, ?,
                    'UTILITY', 'BR', 'BRL',
                    '2026-12', 35000,
                    'estimated', ?, ?
                )

            """, (
                rate["id"],
                now(),
                now()
            ))

            ledger_id = cursor.lastrowid

            conn.commit()

        finally:

            conn.close()

        service = FinancialReconciliationService()

        pending = service.pending(
            campaign_id=1
        )

        assert len(pending) == 1

        assert (
            pending[0]["billing_classification"]
            == "conflict"
        )

        print("\nTESTE 8: CONFIRMAR CUSTO REAL")

        result = service.confirm(
            ledger_id=ledger_id,
            amount="0.030",
            reference="FATURA-TESTE",
            operator="teste",
            reason="Valor ficticio reconciliado"
        )

        assert result["status"] == "confirmed"

        assert result["confirmed"] == "0.030000"

        print(result)

        print("\nTESTE 9: BLOQUEAR DUPLA CONFIRMACAO")

        try:

            service.confirm(
                ledger_id=ledger_id,
                amount="0",
                reference="TESTE",
                operator="teste",
                reason="Confirmacao duplicada"
            )

        except MensageriaError as exc:

            print("Bloqueio correto:", exc)

        else:

            raise AssertionError(
                "Confirmacao duplicada nao bloqueada."
            )

        print("\nTESTE 10: RELATORIO FINANCEIRO")

        report = service.report(
            campaign_id=1,
            month="2026-12"
        )

        assert report["committed_micros"] == 30000

        assert service.pending(
            campaign_id=1
        ) == []

        print(report)

        print("\nTESTE 11: AUDITORIA")

        history = finance.history()

        assert any(
            row["action"] == "confirm_cost"
            for row in history
        )

        print(
            "\nTODOS OS TESTES CONCLUIDOS COM SUCESSO."
        )


if __name__ == "__main__":
    main()

