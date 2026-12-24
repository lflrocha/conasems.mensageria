
# Entrada padronizada: instala as proteções antes de importar a aplicação.
if __name__ == "__main__":
    from suporte_testes import executar_arquivo
    raise SystemExit(executar_arquivo(__file__))

from fixture_financeiro import financial_test_db
from unittest.mock import patch
from contextlib import nullcontext
from conasems.mensageria.services import dispatch as dispatch_module
from conasems.mensageria.services import recovery as recovery_module

from conasems.mensageria.storage import get_connection
from conasems.mensageria.exceptions import MensageriaError

from conasems.mensageria.services.identity import now

from conasems.mensageria.services.finance import (
    FinanceService
)

from conasems.mensageria.services.dispatch import (
    DispatchService
)

from conasems.mensageria.services.recipients import (
    RecipientService
)

from conasems.mensageria.services.recovery import (
    RecoveryService
)

from conasems.mensageria.services.financial_reservation import (
    FinancialReservationService
)

from conasems.mensageria.services.campaign_validation import (
    CampaignValidationService
)


class FakeSender:

    def send_template(self, **kwargs):

        raise AssertionError(
            "Nenhuma chamada de envio autorizada no teste."
        )


def fetch_one(sql, parameters=()):

    conn = get_connection()

    try:

        row = conn.execute(

            sql,
            parameters
        ).fetchone()

        return dict(row) if row else None

    finally:

        conn.close()


def assert_blocked(callback):

    try:

        callback()

    except MensageriaError as exc:

        print("Bloqueio correto:", exc)

    else:

        raise AssertionError(
            "Operacao deveria ser bloqueada."
        )


def reset():

    # Executado exclusivamente no banco temporario.

    conn = get_connection()

    try:

        conn.execute(
            "DELETE FROM financial_ledger"
        )

        conn.execute("""
            UPDATE campaigns
            SET
                status = 'scheduled',
                scheduled_at = ?,
                started_at = NULL,
                finished_at = NULL
            WHERE id = 1
        """, (now(),))

        conn.execute("""
            UPDATE campaign_recipients
            SET
                status = 'queued',
                attempts = 0,
                message_id = NULL,
                next_attempt_at = ?,
                last_attempt_at = NULL,
                error_code = NULL,
                error_message = NULL
            WHERE id = 1
        """, (now(),))

        conn.commit()

    finally:

        conn.close()


def main():

    with financial_test_db():
        conn = get_connection()

        try:

            campaign = RecipientService._get_campaign(
                conn,
                1
            )

            template = RecipientService._get_template(
                conn,
                campaign
            )

            template["status"] = "APPROVED"
            template["category"] = "UTILITY"

            fingerprint = (
                CampaignValidationService._fingerprint(
                    template
                )
            )

            conn.execute("""
                UPDATE campaigns
                SET template_fingerprint = ?
                WHERE id = 1
            """, (fingerprint,))

            conn.execute("""
                UPDATE contacts
                SET opt_in = 1
                WHERE id = (
                    SELECT contact_id
                    FROM campaign_recipients
                    WHERE id = 1
                )
            """)

            conn.commit()

        finally:

            conn.close()

        finance = FinanceService()

        dispatch = DispatchService(
            sender=FakeSender()
        )

        today = finance.today()
        month = today[:7]

        def claim():

            candidate = dispatch.next_recipient(1)

            if not candidate:

                raise AssertionError(
                    "Destinatario nao encontrado."
                )

            # Este teste verifica reservas financeiras, não a cota Meta.
            # O módulo de capacidade possui testes de integração próprios.
            with patch.object(dispatch_module, "MessagingQuotaService"), \
                 patch.object(dispatch_module, "quota_check", return_value=100), \
                 patch.object(dispatch_module, "reserve_campaign", return_value=None):
                return dispatch.claim(candidate, template)

        def ledger():

            return fetch_one("""
                SELECT *
                FROM financial_ledger
                WHERE recipient_id = 1
            """)

        def campaign_status():

            return fetch_one("""
                SELECT status
                FROM campaigns
                WHERE id = 1
            """)["status"]

        def recipient():

            return fetch_one("""
                SELECT *
                FROM campaign_recipients
                WHERE id = 1
            """)

        def committed():

            conn = get_connection()

            try:

                return finance.committed(
                    conn,
                    campaign_id=1
                )

            finally:

                conn.close()

        print("\nTESTE 1: AUSENCIA DE TARIFA")

        reset()

        result = claim()

        assert result["status"] == "financial_block"
        assert campaign_status() == "paused"
        assert recipient()["attempts"] == 0
        assert ledger() is None

        print(result)

        print("\nTESTE 2: AUSENCIA DE ORCAMENTO MENSAL")

        finance.create_rate(
            category="UTILITY",
            amount="0.035",
            effective_from=today,
            source="Tarifa ficticia",
            operator="teste"
        )

        reset()

        result = claim()

        assert result["status"] == "financial_block"
        assert recipient()["attempts"] == 0
        assert ledger() is None

        print(result)

        print("\nTESTE 3: AUSENCIA DE ORCAMENTO DA CAMPANHA")

        finance.set_monthly_budget(
            month=month,
            amount="100",
            operator="teste",
            reason="Teste"
        )

        reset()

        result = claim()

        assert result["status"] == "financial_block"
        assert ledger() is None

        print(result)

        print("\nTESTE 4: ORCAMENTO INSUFICIENTE")

        finance.set_campaign_budget(
            campaign_id=1,
            amount="0.01",
            operator="teste",
            reason="Teste"
        )

        reset()

        result = claim()

        assert result["status"] == "financial_block"
        assert campaign_status() == "paused"
        assert recipient()["status"] == "queued"
        assert recipient()["attempts"] == 0
        assert ledger() is None

        print(result)

        print("\nTESTE 5: RESERVA AUTORIZADA")

        finance.set_campaign_budget(
            campaign_id=1,
            amount="100",
            operator="teste",
            reason="Teste"
        )

        reset()

        result = claim()

        assert result["status"] == "processing"
        assert ledger()["status"] == "reserved"
        assert ledger()["estimated_micros"] == 35000
        assert recipient()["attempts"] == 1
        assert committed() == 35000

        print(result["financial_reservation"])

        print("\nTESTE 6: BLOQUEAR RESERVA DUPLICADA")

        conn = get_connection()

        try:

            conn.execute("BEGIN IMMEDIATE")

            assert_blocked(
                lambda: FinancialReservationService.reserve(
                    conn,
                    result,
                    template
                )
            )

        finally:

            conn.rollback()
            conn.close()

        assert committed() == 35000

        print("\nTESTE 7: BLOQUEAR REDUCAO DO ORCAMENTO")

        assert_blocked(
            lambda: finance.set_campaign_budget(
                campaign_id=1,
                amount="0.01",
                operator="teste",
                reason="Reducao indevida"
            )
        )

        print("\nTESTE 8: LIBERACAO ANTES DO ENVIO")

        dispatch.finish(
            recipient_id=1,
            status="skipped",
            error_code="without_consent",
            error_message="Teste de bloqueio antes do envio"
        )

        assert ledger()["status"] == "released"
        assert committed() == 0

        print("\nTESTE 9: RESULTADO INCERTO")

        reset()

        claim()

        dispatch.finish(
            recipient_id=1,
            status="uncertain",
            error_code="Timeout",
            error_message="Falha simulada"
        )

        dispatch.update_campaign(1)

        assert ledger()["status"] == "uncertain"
        assert committed() == 35000
        assert campaign_status() == "paused"

        print("\nTESTE 10: ENCERRAMENTO SEM REENVIO")

        recovery = RecoveryService()

        # Não disputa o lock de envio da instância de produção.
        # A exclusão mútua é verificada nos testes próprios de recuperação.
        with patch.object(recovery_module, "dispatch_lock",
                          side_effect=nullcontext, create=True):
            recovery.resolve(
                recipient_id=1,
                operator="teste",
                reason="Resultado desconhecido",
                close=True
            )

        assert recipient()["status"] == "skipped"
        assert ledger()["status"] == "uncertain"
        assert committed() == 35000

        print("\nTESTE 11: LIMITE MENSAL")

        reset()

        finance.set_monthly_budget(
            month=month,
            amount="0.01",
            operator="teste",
            reason="Limite mensal insuficiente"
        )

        result = claim()

        assert result["status"] == "financial_block"
        assert ledger() is None
        assert recipient()["attempts"] == 0

        print(result)

        print("\nTESTE 12: REVERSAO DA TRANSACAO")

        finance.set_monthly_budget(
            month=month,
            amount="100",
            operator="teste",
            reason="Teste de rollback"
        )

        reset()

        candidate = dispatch.next_recipient(1)

        conn = get_connection()

        try:

            conn.execute("BEGIN IMMEDIATE")

            FinancialReservationService.reserve(
                conn,
                candidate,
                template
            )

            conn.rollback()

        finally:

            conn.close()

        assert ledger() is None
        assert recipient()["status"] == "queued"
        assert committed() == 0

        print(
            "\nTODOS OS TESTES CONCLUIDOS COM SUCESSO."
        )


import unittest


class FluxoIntegradoTests(unittest.TestCase):
    def test_fluxo_integrado(self):
        main()
