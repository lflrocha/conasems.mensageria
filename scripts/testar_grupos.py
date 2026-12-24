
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

from conasems.mensageria.groups_schema import (
    GROUPS_SCHEMA
)

from conasems.mensageria.exceptions import (
    MensageriaError
)

from conasems.mensageria.services.groups import (
    GroupService
)


def main():

    with tempfile.TemporaryDirectory() as directory:

        test_db = os.path.join(
            directory,
            "groups-test.db"
        )

        from fixture_testes import criar_base
        criar_base(test_db)

        os.environ["MENSAGERIA_DB_PATH"] = test_db

        conn = get_connection()

        try:

            actual_db = conn.execute(
                "PRAGMA database_list"
            ).fetchone()[2]

            assert (
                os.path.realpath(actual_db)
                == os.path.realpath(test_db)
            )

            conn.executescript(GROUPS_SCHEMA)

            conn.execute(
                "DELETE FROM contact_group_members"
            )

            conn.execute(
                "DELETE FROM contact_groups"
            )

            contacts = conn.execute("""
                SELECT id, opt_in

                FROM contacts

                ORDER BY id

                LIMIT 2
            """).fetchall()

            assert len(contacts) == 2

            user = conn.execute("""
                SELECT id, username

                FROM admin_users

                WHERE role = 'admin'

                LIMIT 1
            """).fetchone()

            assert user is not None

            actor = dict(user)

            contact_ids = [
                row["id"]
                for row in contacts
            ]

            original_consents = {
                row["id"]: row["opt_in"]
                for row in contacts
            }

            conn.commit()

        finally:

            conn.close()

        service = GroupService()

        print("\nTESTE 1: CRIAR GRUPO")

        group_id = service.create(
            "Insulinoterapia - Teste",
            "Grupo de teste",
            actor
        )

        assert service.get(group_id)

        print("\nTESTE 2: BLOQUEAR NOME DUPLICADO")

        try:

            service.create(
                "Insulinoterapia - Teste",
                "",
                actor
            )

        except MensageriaError as exc:

            print("Bloqueio correto:", exc)

        else:

            raise AssertionError(
                "Nome duplicado aceito."
            )

        print("\nTESTE 3: ADICIONAR CONTATOS")

        result = service.add_members(
            group_id,
            contact_ids,
            actor
        )

        assert result["added"] == 2

        print(result)

        print("\nTESTE 4: EVITAR DUPLICIDADES")

        result = service.add_members(
            group_id,
            contact_ids,
            actor
        )

        assert result["added"] == 0
        assert result["existing"] == 2

        print(result)

        print("\nTESTE 5: MULTIPLOS GRUPOS")

        second_group = service.create(
            "Coordenacao - Teste",
            "",
            actor
        )

        service.add_members(
            second_group,
            [contact_ids[0]],
            actor
        )

        assert service.members(
            second_group
        )["total"] == 1

        assert service.members(
            group_id
        )["total"] == 2

        print("\nTESTE 6: EDITAR GRUPO")

        service.update(
            group_id,
            "Insulinoterapia - Atualizado",
            "Descricao atualizada",
            actor
        )

        assert service.get(
            group_id
        )["name"] == "Insulinoterapia - Atualizado"

        print("\nTESTE 7: LISTAGEM")

        result = service.list()

        assert result["total"] == 2

        print(result)

        print("\nTESTE 8: REMOVER VINCULO")

        service.remove_member(
            group_id,
            contact_ids[0],
            actor
        )

        assert service.members(
            group_id
        )["total"] == 1

        assert service.members(
            second_group
        )["total"] == 1

        print("\nTESTE 9: EXCLUIR GRUPO")

        service.delete(
            second_group,
            actor
        )

        assert service.list()["total"] == 1

        print("\nTESTE 10: PRESERVAR CONTATOS")

        conn = get_connection()

        try:

            for contact_id in contact_ids:

                row = conn.execute("""
                    SELECT id, opt_in

                    FROM contacts

                    WHERE id = ?

                """, (contact_id,)).fetchone()

                assert row is not None

                assert row["opt_in"] == (
                    original_consents[contact_id]
                )

        finally:

            conn.close()

        print("\nTESTE 11: TRANSACAO ATOMICA")

        before = service.members(
            group_id
        )["total"]

        try:

            service.add_members(
                group_id,
                [contact_ids[0], 999999999],
                actor
            )

        except MensageriaError:

            pass

        else:

            raise AssertionError(
                "Contato inexistente aceito."
            )

        assert service.members(
            group_id
        )["total"] == before

        print("\nTESTE 12: AUDITORIA")

        conn = get_connection()

        try:

            total = conn.execute("""
                SELECT COUNT(*)

                FROM admin_audit

                WHERE action LIKE 'group.%'

            """).fetchone()[0]

            assert total >= 7

            print(
                "Registros de auditoria:",
                total
            )

        finally:

            conn.close()

        print(
            "\nTODOS OS TESTES CONCLUIDOS COM SUCESSO."
        )


import unittest


class FluxoIntegradoTests(unittest.TestCase):
    def test_fluxo_integrado(self):
        main()
