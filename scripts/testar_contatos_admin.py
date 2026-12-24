
# Entrada padronizada: instala as proteções antes de importar a aplicação.
if __name__ == "__main__":
    from suporte_testes import executar_arquivo
    raise SystemExit(executar_arquivo(__file__))


import os
import sqlite3
import tempfile
import secrets

from conasems.mensageria.storage import (
    get_connection
)

from conasems.mensageria.exceptions import (
    MensageriaError,
    InvalidPhoneError
)

from conasems.mensageria.services.admin_users import (
    AdminUserService
)

from conasems.mensageria.services.admin_contacts import (
    AdminContactService
)

from conasems.mensageria.services.contacts import (
    ContactService
)


def expect_error(function):

    try:

        function()

    except (MensageriaError, InvalidPhoneError) as exc:

        print("Bloqueio correto:", exc)

    else:

        raise AssertionError(
            "Operacao invalida foi aceita."
        )


def main():

    with tempfile.TemporaryDirectory() as directory:

        test_db = os.path.join(
            directory,
            "contacts-test.db"
        )

        from fixture_testes import criar_base
        criar_base(test_db)

        os.environ["MENSAGERIA_DB_PATH"] = test_db

        conn = get_connection()

        try:

            actual_db = conn.execute(
                "PRAGMA database_list"
            ).fetchone()[2]

            if os.path.realpath(actual_db) != os.path.realpath(test_db):

                raise RuntimeError(
                    "Banco temporario nao selecionado."
                )

        finally:

            conn.close()

        actor = AdminUserService().create(
            username="teste.contatos." + secrets.token_hex(4),
            name="Administrador de teste",
            password=secrets.token_hex(16),
            role="admin"
        )

        service = AdminContactService()
        contacts = ContactService()

        # Numero utilizado apenas na base temporaria.
        # Nenhuma API externa sera chamada.

        phone = "5561987654321"

        print("\nTESTE 1: CADASTRAR CONTATO")

        saved = service.create(
            "Contato de teste",
            phone,
            actor
        )

        contact_id = saved["id"]

        assert saved["opt_in"] == 0
        assert saved["phone"] == phone

        print("\nTESTE 2: BLOQUEAR TELEFONE INVALIDO")

        expect_error(
            lambda: service.create(
                "Telefone invalido",
                "123",
                actor
            )
        )

        print("\nTESTE 3: BLOQUEAR CADASTRO DUPLICADO")

        expect_error(
            lambda: service.create(
                "Outro nome",
                phone,
                actor
            )
        )

        print("\nTESTE 4: EDITAR NOME")

        service.update(
            contact_id,
            "Nome atualizado",
            actor
        )

        assert contacts.get(phone)["name"] == (
            "Nome atualizado"
        )

        print("\nTESTE 5: PRESERVAR CADASTRO NA IMPORTACAO")

        result = contacts.save(
            phone,
            "Nome recebido em CSV"
        )

        assert result["created"] is False

        assert result["contact"]["name"] == (
            "Nome atualizado"
        )

        print("\nTESTE 6: AUTORIZACAO SEM EVIDENCIA")

        expect_error(
            lambda: service.set_consent(
                contact_id,
                True,
                "Formulario",
                "",
                actor
            )
        )

        print("\nTESTE 7: REGISTRAR AUTORIZACAO")

        service.set_consent(
            contact_id,
            True,
            "Formulario de teste",
            "Evidencia sintetica",
            actor
        )

        assert contacts.get(phone)["opt_in"] == 1

        print("\nTESTE 8: PRESERVAR CONSENTIMENTO")

        contacts.save(
            phone,
            "Nome diferente"
        )

        assert contacts.get(phone)["opt_in"] == 1

        print("\nTESTE 9: REVOGAR AUTORIZACAO")

        service.set_consent(
            contact_id,
            False,
            "Solicitacao de teste",
            "Revogacao sintetica",
            actor
        )

        assert contacts.get(phone)["opt_in"] == 0

        print("\nTESTE 10: PRESERVAR REVOGACAO")

        contacts.save(
            phone,
            "Importacao posterior"
        )

        assert contacts.get(phone)["opt_in"] == 0

        print("\nTESTE 11: HISTORICO DE CONSENTIMENTOS")

        conn = get_connection()

        try:

            history = conn.execute("""
                SELECT action

                FROM contact_consents

                WHERE contact_id = ?

                ORDER BY id

            """, (contact_id,)).fetchall()

            assert [
                row["action"] for row in history
            ] == [
                "opt_in",
                "opt_out"
            ]

            print("\nTESTE 12: AUDITORIA")

            total = conn.execute("""
                SELECT COUNT(*)

                FROM admin_audit

                WHERE user_id = ?

                  AND action LIKE 'contact.%'

            """, (actor["id"],)).fetchone()[0]

            assert total == 4

            print("Registros de auditoria:", total)

        finally:

            conn.close()

        print(
            "\nTODOS OS TESTES CONCLUIDOS COM SUCESSO."
        )


import unittest


class FluxoIntegradoTests(unittest.TestCase):
    def test_fluxo_integrado(self):
        main()
