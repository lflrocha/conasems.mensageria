
# Entrada padronizada: instala as proteções antes de importar a aplicação.
if __name__ == "__main__":
    from suporte_testes import executar_arquivo
    raise SystemExit(executar_arquivo(__file__))


import os
import json
import secrets
import sqlite3
import tempfile

from pathlib import Path

from conasems.mensageria.storage import (
    get_connection
)

from conasems.mensageria.exceptions import (
    MensageriaError
)

from conasems.mensageria.services.identity import now

from conasems.mensageria.services.admin_users import (
    AdminUserService
)

from conasems.mensageria.services.contacts import (
    ContactService
)

from conasems.mensageria.services.campaigns import (
    CampaignService
)

from conasems.mensageria.services.recipients import (
    RecipientService
)

from conasems.mensageria.services.admin_recipients import (
    AdminRecipientService
)


def scalar(sql, params=()):

    conn = get_connection()

    try:

        return conn.execute(
            sql,
            params
        ).fetchone()[0]

    finally:

        conn.close()


def execute(sql, params=()):

    conn = get_connection()

    try:

        conn.execute(sql, params)
        conn.commit()

    finally:

        conn.close()


def expect_error(function):

    try:

        function()

    except MensageriaError as exc:

        print("Bloqueio correto:", exc)

    else:

        raise AssertionError(
            "Operacao invalida aceita."
        )


def main():

    with tempfile.TemporaryDirectory() as directory:

        root = Path(directory)
        test_db = root / "recipients-admin.db"

        from fixture_testes import criar_base
        criar_base(test_db)

        os.environ["MENSAGERIA_DB_PATH"] = str(
            test_db
        )

        conn = get_connection()

        try:

            actual = conn.execute(
                "PRAGMA database_list"
            ).fetchone()[2]

            if Path(actual).resolve() != test_db.resolve():

                raise RuntimeError(
                    "Banco temporario nao selecionado."
                )

        finally:

            conn.close()

        suffix = secrets.token_hex(4)

        actor = AdminUserService().create(
            username="test.recipient." + suffix,
            name="Administrador de teste",
            password=secrets.token_hex(16),
            role="admin"
        )

        template_name = "test_recipient_" + suffix

        execute("""
            INSERT INTO templates (
                meta_id,
                name,
                category,
                language,
                status,
                components,
                updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?)
        """, (
            "test_" + suffix,
            template_name,
            "UTILITY",
            "pt_BR",
            "APPROVED",
            json.dumps([{
                "type": "BODY",
                "text": "Ola {{1}}, aula {{2}}."
            }]),
            now()
        ))

        contacts = ContactService()

        phone_a = "5561987654321"
        phone_b = "5561987654322"

        if (
            contacts.get(phone_a) is not None
            or contacts.get(phone_b) is not None
        ):

            raise RuntimeError(
                "Utilize outros telefones sinteticos."
            )

        contact_a = contacts.save(
            phone_a,
            "Maria Teste"
        )["contact"]

        contact_b = contacts.save(
            phone_b,
            "Joao Teste"
        )["contact"]

        contacts.set_consent(
            phone_a,
            True,
            "Teste automatizado",
            "Evidencia sintetica"
        )

        campaign = CampaignService().create(
            name="Teste destinatarios " + suffix,
            description="Teste automatizado",
            template_name=template_name,
            language="pt_BR",
            created_by=actor["username"]
        )

        campaign_id = (
            campaign["id"]
            if isinstance(campaign, dict)
            else campaign
        )

        filename = root / "recipients.csv"

        filename.write_text(
            "nome;telefone\n"
            f"Maria Teste;{phone_a}\n"
            f"Joao Teste;{phone_b}\n",
            encoding="utf-8"
        )

        imported = RecipientService().import_csv(
            campaign_id,
            str(filename),
            ["@nome", "Aula 8"]
        )

        assert imported["inserted"] == 2

        service = AdminRecipientService()

        print("\nTESTE 1: LISTAGEM")

        result = service.list(campaign_id)

        assert result["total"] == 2
        assert result["counters"]["eligible"] == 1
        assert result["counters"]["without_consent"] == 1

        recipient_a = next(
            row for row in result["recipients"]
            if row["contact_id"] == contact_a["id"]
        )

        recipient_b = next(
            row for row in result["recipients"]
            if row["contact_id"] == contact_b["id"]
        )

        print("\nTESTE 2: PESQUISA")

        assert service.list(
            campaign_id,
            search="maria"
        )["total"] == 1

        print("\nTESTE 3: FILTRO DE ELEGIBILIDADE")

        assert service.list(
            campaign_id,
            eligibility="eligible"
        )["total"] == 1

        assert service.list(
            campaign_id,
            eligibility="without_consent"
        )["total"] == 1

        print("\nTESTE 4: FILTRO DE SITUACAO")

        assert service.list(
            campaign_id,
            status="pending"
        )["total"] == 2

        assert service.list(
            campaign_id,
            status="delivered"
        )["total"] == 0

        print("\nTESTE 5: PAGINACAO")

        first = service.list(
            campaign_id,
            limit=1,
            offset=0
        )

        second = service.list(
            campaign_id,
            limit=1,
            offset=1
        )

        assert first["total"] == 2
        assert second["total"] == 2

        assert len(first["recipients"]) == 1
        assert len(second["recipients"]) == 1

        assert (
            first["recipients"][0]["id"]
            != second["recipients"][0]["id"]
        )

        print("\nTESTE 6: PRE-VISUALIZACAO")

        detail = service.detail(
            campaign_id,
            recipient_a["id"]
        )

        assert detail["preview"] == (
            "Ola Maria Teste, aula Aula 8."
        )

        print("\nTESTE 7: EDITAR PARAMETROS")

        service.update_parameters(
            campaign_id,
            recipient_a["id"],
            ["Maria", "Letramento em saude"],
            actor
        )

        detail = service.detail(
            campaign_id,
            recipient_a["id"]
        )

        assert detail["preview"] == (
            "Ola Maria, aula Letramento em saude."
        )

        assert contacts.get(phone_a)["name"] == (
            "Maria Teste"
        )

        print("\nTESTE 8: BLOQUEAR PARAMETROS INVALIDOS")

        expect_error(
            lambda: service.update_parameters(
                campaign_id,
                recipient_a["id"],
                ["Maria", ""],
                actor
            )
        )

        print("\nTESTE 9: BLOQUEAR ALTERACAO FORA DO RASCUNHO")

        execute("""
            UPDATE campaigns
            SET status = 'ready'
            WHERE id = ?
        """, (campaign_id,))

        expect_error(
            lambda: service.update_parameters(
                campaign_id,
                recipient_a["id"],
                ["Maria", "Outra aula"],
                actor
            )
        )

        expect_error(
            lambda: service.remove(
                campaign_id,
                recipient_b["id"],
                actor
            )
        )

        execute("""
            UPDATE campaigns
            SET status = 'draft'
            WHERE id = ?
        """, (campaign_id,))

        print("\nTESTE 10: BLOQUEAR APOS TENTATIVA")

        execute("""
            UPDATE campaign_recipients

            SET attempts = 1

            WHERE id = ?
        """, (recipient_a["id"],))

        expect_error(
            lambda: service.remove(
                campaign_id,
                recipient_a["id"],
                actor
            )
        )

        expect_error(
            lambda: service.update_parameters(
                campaign_id,
                recipient_a["id"],
                ["Maria", "Outra aula"],
                actor
            )
        )

        print("\nTESTE 11: REMOVER DESTINATARIO")

        service.remove(
            campaign_id,
            recipient_b["id"],
            actor
        )

        assert service.list(
            campaign_id
        )["total"] == 1

        assert contacts.get(phone_b) is not None

        print("\nTESTE 12: PRESERVAR CONSENTIMENTOS")

        assert contacts.get(phone_a)["opt_in"] == 1
        assert contacts.get(phone_b)["opt_in"] == 0

        print("\nTESTE 13: AUDITORIA")

        total = scalar("""
            SELECT COUNT(*)

            FROM admin_audit

            WHERE user_id = ?

              AND action IN (
                  'campaign.recipient_update',
                  'campaign.recipient_remove'
              )

        """, (actor["id"],))

        assert total == 2

        print("Registros de auditoria:", total)

        print("\nTESTE 14: REVOGACAO REFLETIDA NA LISTAGEM")

        contacts.set_consent(
            phone_a,
            False,
            "Teste automatizado",
            "Revogacao sintetica"
        )

        counters = service.list(
            campaign_id
        )["counters"]

        assert counters["eligible"] == 0
        assert counters["without_consent"] == 1

        print(
            "\nTODOS OS TESTES CONCLUIDOS COM SUCESSO."
        )


import unittest


class FluxoIntegradoTests(unittest.TestCase):
    def test_fluxo_integrado(self):
        main()
