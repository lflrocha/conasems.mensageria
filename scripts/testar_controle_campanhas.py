
# Entrada padronizada: instala as proteções antes de importar a aplicação.
if __name__ == "__main__":
    from suporte_testes import executar_arquivo
    raise SystemExit(executar_arquivo(__file__))


import os
import sqlite3
import tempfile

from conasems.mensageria.storage import (
    get_connection
)

from conasems.mensageria.exceptions import (
    MensageriaError
)

from conasems.mensageria.services.identity import now

from conasems.mensageria.services.recipients import (
    RecipientService
)

from conasems.mensageria.services.campaign_validation import (
    CampaignValidationService
)

from conasems.mensageria.services.campaign_control import (
    CampaignControlService
)

from conasems.mensageria.services.dispatch_lock import (
    dispatch_lock
)


def assert_status(expected):

    conn = get_connection()

    try:

        row = conn.execute("""
            SELECT status
            FROM campaigns
            WHERE id = 1
        """).fetchone()

        assert row["status"] == expected

    finally:

        conn.close()


def assert_recipient(expected):

    conn = get_connection()

    try:

        row = conn.execute("""
            SELECT status
            FROM campaign_recipients
            WHERE id = 1
        """).fetchone()

        assert row["status"] == expected

    finally:

        conn.close()


def assert_blocked(callback):

    try:

        callback()

    except MensageriaError as exc:

        print("Bloqueio correto:", exc)

    else:

        raise AssertionError(
            "Operacao deveria ter sido bloqueada."
        )


def set_state(
    campaign_status,
    recipient_status,
    attempts=0
):

    conn = get_connection()

    try:

        conn.execute("""
            UPDATE campaigns
            SET
                status = ?,
                scheduled_at = ?,
                started_at = NULL,
                finished_at = NULL
            WHERE id = 1

        """, (
            campaign_status,
            now()
        ))

        conn.execute("""
            UPDATE campaign_recipients
            SET
                status = ?,
                attempts = ?,
                message_id = NULL,
                next_attempt_at = ?,
                error_code = NULL,
                error_message = NULL
            WHERE id = 1

        """, (
            recipient_status,
            attempts,
            now()
        ))

        conn.commit()

    finally:

        conn.close()


def main():

    with tempfile.TemporaryDirectory() as directory:

        test_db = os.path.join(
            directory,
            "test.db"
        )

        from fixture_testes import criar_base
        criar_base(test_db)

        os.environ["MENSAGERIA_DB_PATH"] = test_db
        os.environ["MENSAGERIA_DISPATCHER_ENABLED"] = "false"

        conn = get_connection()

        try:

            actual_db = conn.execute(
                "PRAGMA database_list"
            ).fetchone()[2]

            assert (
                os.path.realpath(actual_db)
                == os.path.realpath(test_db)
            )

            campaign = RecipientService._get_campaign(
                conn,
                1
            )

            template = RecipientService._get_template(
                conn,
                campaign
            )

            template["status"] = "APPROVED"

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

        service = CampaignControlService()

        # Substitui a consulta externa por um template
        # local controlado. Nenhuma chamada a Meta.

        service._live_template = (
            lambda campaign_id: template
        )

        def execute(action):

            return service.execute(
                campaign_id=1,
                action=action,
                operator="teste",
                reason="Teste automatizado"
            )

        print("\nTESTE 1: PAUSAR CAMPANHA")

        set_state(
            "scheduled",
            "queued"
        )

        print(execute("pause"))

        assert_status("paused")
        assert_recipient("queued")

        print("\nTESTE 2: RETOMAR CAMPANHA")

        print(execute("resume"))

        assert_status("scheduled")
        assert_recipient("queued")

        print("\nTESTE 3: BLOQUEAR CONCORRENCIA")

        with dispatch_lock():

            assert_blocked(
                lambda: execute("pause")
            )

        assert_status("scheduled")

        print("\nTESTE 4: BLOQUEAR RESULTADO INCERTO")

        set_state(
            "paused",
            "uncertain",
            attempts=1
        )

        assert_blocked(
            lambda: execute("resume")
        )

        assert_blocked(
            lambda: execute("cancel")
        )

        assert_blocked(
            lambda: execute("finish")
        )

        assert_status("paused")

        print("\nTESTE 5: BLOQUEAR PROCESSAMENTO")

        set_state(
            "running",
            "processing",
            attempts=1
        )

        assert_blocked(
            lambda: execute("pause")
        )

        assert_blocked(
            lambda: execute("cancel")
        )

        print("\nTESTE 6: BLOQUEAR TEMPLATE ALTERADO")

        set_state(
            "paused",
            "queued"
        )

        changed = dict(template)
        changed["category"] = "MARKETING"

        if template["category"] == "MARKETING":
            changed["category"] = "UTILITY"

        service._live_template = (
            lambda campaign_id: changed
        )

        assert_blocked(
            lambda: execute("resume")
        )

        service._live_template = (
            lambda campaign_id: template
        )

        print("\nTESTE 7: BLOQUEAR SEM CONSENTIMENTO")

        conn = get_connection()

        try:

            conn.execute("""
                UPDATE contacts
                SET opt_in = 0
                WHERE id = (
                    SELECT contact_id
                    FROM campaign_recipients
                    WHERE id = 1
                )
            """)

            conn.commit()

        finally:

            conn.close()

        assert_blocked(
            lambda: execute("resume")
        )

        assert_status("paused")
        assert_recipient("queued")

        print("\nTESTE 8: FINALIZAR CAMPANHA")

        set_state(
            "paused",
            "skipped",
            attempts=1
        )

        print(execute("finish"))

        assert_status("completed")
        assert_recipient("skipped")

        print("\nTESTE 9: CANCELAR CAMPANHA")

        set_state(
            "scheduled",
            "queued"
        )

        print(execute("cancel"))

        assert_status("cancelled")
        assert_recipient("cancelled")

        print("\nTESTE 10: PRESERVAR ENVIO REALIZADO")

        set_state(
            "paused",
            "delivered",
            attempts=1
        )

        print(execute("cancel"))

        assert_status("cancelled")
        assert_recipient("delivered")

        print("\nTESTE 11: AUDITORIA")

        history = service.history(
            campaign_id=1
        )

        actions = {
            item["action"]
            for item in history
        }

        assert {
            "pause",
            "resume",
            "cancel",
            "finish"
        }.issubset(actions)

        print("Registros de auditoria:", len(history))

        print(
            "\nTODOS OS TESTES CONCLUIDOS COM SUCESSO."
        )


import unittest


class FluxoIntegradoTests(unittest.TestCase):
    def test_fluxo_integrado(self):
        main()
