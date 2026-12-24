
# Entrada padronizada: instala as proteções antes de importar a aplicação.
if __name__ == "__main__":
    from suporte_testes import executar_arquivo
    raise SystemExit(executar_arquivo(__file__))


import csv
import json
import os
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

from conasems.mensageria.services.campaigns import (
    CampaignService
)

from conasems.mensageria.services.recipients import (
    RecipientService
)

from conasems.mensageria.services.contacts import (
    ContactService
)

from conasems.mensageria.services.admin_users import (
    AdminUserService
)

from conasems.mensageria.services.groups import (
    GroupService
)

from conasems.mensageria.services.identity import now

from conasems.mensageria.services.campaign_uploads import (
    CampaignUploadService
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


def main():

    with tempfile.TemporaryDirectory() as directory:

        root = Path(directory)
        test_db = root / "import-test.db"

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

            suffix = secrets.token_hex(4)
            template_name = "teste_import_" + suffix

            conn.execute("""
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
                    "text": (
                        "Ola {{1}}, "
                        "a aula {{2}} esta disponivel."
                    )
                }]),
                now()
            ))

            conn.commit()

        finally:

            conn.close()

        actor = AdminUserService().create(
            username="test.import." + suffix,
            name="Operador de teste",
            password=secrets.token_hex(16),
            role="admin"
        )

        contacts = ContactService()

        phone_a = "5561987654321"
        phone_b = "5561987654322"

        existing = contacts.save(
            phone_a,
            "Nome original"
        )["contact"]

        contacts.set_consent(
            phone_a,
            True,
            "Teste automatizado",
            "Evidencia sintetica"
        )

        if contacts.get(phone_b) is not None:

            raise RuntimeError(
                "Selecione outro telefone para o teste."
            )

        campaign = CampaignService().create(
            name="Importacao teste " + suffix,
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

        filename = root / "destinatarios.csv"

        with open(
            filename,
            "w",
            encoding="utf-8",
            newline=""
        ) as file:

            writer = csv.writer(
                file,
                delimiter=";"
            )

            writer.writerows([
                ["nome", "telefone"],
                ["Nome no CSV", phone_a],
                ["Novo contato", phone_b],
                ["Duplicado", phone_a],
                ["Invalido", "123"]
            ])

        service = RecipientService()

        mappings = [
            "@nome",
            "Letramento em saude"
        ]

        group_name = "Grupo teste " + suffix

        arguments = {
            "campaign_id": campaign_id,
            "filename": str(filename),
            "mappings": mappings,
            "actor": actor,
            "new_group_name": group_name
        }

        print("\nTESTE 1: INSPECIONAR CSV")

        info = CampaignUploadService.inspect(
            filename
        )

        assert info["total"] == 4
        assert info["fields"] == [
            "nome", "telefone"
        ]

        print("\nTESTE 2: PRE-VALIDACAO")

        report = service.import_csv(
            **arguments,
            dry_run=True
        )

        print(report)

        assert report["total"] == 4
        assert report["inserted"] == 2
        assert report["new_contacts"] == 1
        assert report["existing_contacts"] == 1
        assert report["duplicates"] == 1
        assert report["invalid"] == 1
        assert report["eligible"] == 1
        assert report["without_consent"] == 1
        assert report["group_added"] == 2

        print("\nTESTE 3: ROLLBACK DA SIMULACAO")

        assert contacts.get(phone_b) is None

        assert scalar("""
            SELECT COUNT(*)
            FROM campaign_recipients
            WHERE campaign_id = ?
        """, (campaign_id,)) == 0

        assert scalar("""
            SELECT COUNT(*)
            FROM contact_groups
            WHERE name = ?
        """, (group_name,)) == 0

        print("\nTESTE 4: RELATORIO DIVERGENTE")

        incorrect_report = dict(report)
        incorrect_report["eligible"] = 999

        try:

            service.import_csv(
                **arguments,
                dry_run=False,
                expected_report=incorrect_report
            )

        except MensageriaError as exc:

            print("Bloqueio correto:", exc)

        else:

            raise AssertionError(
                "Relatorio divergente aceito."
            )

        assert contacts.get(phone_b) is None

        assert scalar("""
            SELECT COUNT(*)
            FROM campaign_recipients
            WHERE campaign_id = ?
        """, (campaign_id,)) == 0

        print("\nTESTE 5: IMPORTACAO DEFINITIVA")

        result = service.import_csv(
            **arguments,
            dry_run=False,
            expected_report=report
        )

        assert result["inserted"] == 2

        print(result)

        print("\nTESTE 6: PRESERVAR CONTATO EXISTENTE")

        saved = contacts.get(phone_a)

        assert saved["id"] == existing["id"]
        assert saved["name"] == "Nome original"
        assert saved["opt_in"] == 1

        print("\nTESTE 7: NOVO CONTATO SEM CONSENTIMENTO")

        assert contacts.get(phone_b)["opt_in"] == 0

        print("\nTESTE 8: VINCULACAO AO GRUPO")

        members = GroupService().members(
            result["group_id"]
        )

        assert members["total"] == 2

        print("\nTESTE 9: PERSONALIZACAO DA MENSAGEM")

        recipients = service.list(
            campaign_id
        )

        assert len(recipients) == 2

        recipient = next(
            item for item in recipients
            if item["contact_id"] == existing["id"]
        )

        preview = service.preview(
            campaign_id,
            recipient["id"]
        )

        assert preview["message"] == (
            "Ola Nome no CSV, "
            "a aula Letramento em saude "
            "esta disponivel."
        )

        print(preview["message"])

        print("\nTESTE 10: AUDITORIA")

        assert scalar("""
            SELECT COUNT(*)

            FROM admin_audit

            WHERE action = 'campaign.import_recipients'
              AND user_id = ?
        """, (actor["id"],)) == 1

        print("\nTESTE 11: CAMPANHA CONTINUA RASCUNHO")

        assert scalar("""
            SELECT status
            FROM campaigns
            WHERE id = ?
        """, (campaign_id,)) == "draft"

        print("\nTESTE 12: NENHUM DISPARO")

        assert scalar("""
            SELECT COUNT(*)

            FROM campaign_recipients

            WHERE campaign_id = ?

              AND (
                  attempts > 0
                  OR message_id IS NOT NULL
                  OR status != 'pending'
              )
        """, (campaign_id,)) == 0

        print(
            "\nTODOS OS TESTES CONCLUIDOS COM SUCESSO."
        )


import unittest


class FluxoIntegradoTests(unittest.TestCase):
    def test_fluxo_integrado(self):
        main()
