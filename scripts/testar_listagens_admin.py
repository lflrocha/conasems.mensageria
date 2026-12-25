
# Entrada padronizada: instala as proteções antes de importar a aplicação.
if __name__ == "__main__":
    from suporte_testes import executar_arquivo
    raise SystemExit(executar_arquivo(__file__))


import os
import secrets
import sqlite3
import tempfile

from flask import Flask

from conasems.mensageria.storage import (
    get_connection
)

from conasems.mensageria.services.admin_users import (
    AdminUserService
)

from conasems.mensageria.admin import (
    init_admin
)


def main():

    with tempfile.TemporaryDirectory() as directory:

        test_db = os.path.join(
            directory,
            "listagens-test.db"
        )

        from fixture_testes import criar_base, sessao_teste
        criar_base(test_db)

        os.environ[
            "MENSAGERIA_DB_PATH"
        ] = test_db

        os.environ[
            "MENSAGERIA_ADMIN_ENABLED"
        ] = "true"

        os.environ[
            "MENSAGERIA_ADMIN_SECRET_KEY"
        ] = secrets.token_hex(48)

        os.environ[
            "MENSAGERIA_DISPATCHER_ENABLED"
        ] = "false"

        conn = get_connection()

        try:

            actual_db = conn.execute(
                "PRAGMA database_list"
            ).fetchone()[2]

            if os.path.realpath(actual_db) != os.path.realpath(test_db):

                raise RuntimeError(
                    "Banco temporario nao selecionado."
                )

            contact_id = conn.execute("""
                SELECT id FROM contacts
                ORDER BY id LIMIT 1
            """).fetchone()[0]

            template_id = conn.execute("""
                SELECT id FROM templates
                ORDER BY id LIMIT 1
            """).fetchone()[0]

            message_id = conn.execute("""
                SELECT id FROM messages
                ORDER BY id LIMIT 1
            """).fetchone()[0]

        finally:

            conn.close()

        app = Flask(__name__)

        init_admin(app)

        app.config["TESTING"] = True

        app.config[
            "SESSION_PROTECTION"
        ] = None

        users = AdminUserService()

        admin = users.create(
            username="listagens.admin",
            name="Administrador teste",
            password=secrets.token_hex(16),
            role="admin"
        )

        viewer = users.create(
            username="listagens.viewer",
            name="Consulta teste",
            password=secrets.token_hex(16),
            role="viewer"
        )

        base_url = "https://localhost"

        routes = [
            "/admin/contatos",
            "/admin/templates",
            "/admin/mensagens"
        ]

        print("\nTESTE 1: ACESSO ANONIMO")

        client = app.test_client()

        for route in routes:

            response = client.get(
                route,
                base_url=base_url
            )

            assert response.status_code == 302

            print("Bloqueio correto:", route)

        print("\nTESTE 2: ACESSO ADMINISTRADOR")

        admin_identity, admin_token = sessao_teste(admin["id"],mfa=True)
        with client.session_transaction(
            base_url=base_url
        ) as session:

            session["_user_id"] = admin_identity
            session["admin_session_token"] = admin_token

            session["_fresh"] = True

        for route in routes:

            response = client.get(
                route,
                base_url=base_url
            )

            assert response.status_code == 200

            print("OK:", route)

        print("\nTESTE 3: PAGINAS DE DETALHES")

        detail_routes = [

            f"/admin/contatos/{contact_id}",

            f"/admin/templates/{template_id}",

            f"/admin/mensagens/{message_id}"
        ]

        for route in detail_routes:

            response = client.get(
                route,
                base_url=base_url
            )

            assert response.status_code == 200

            print("OK:", route)

        print("\nTESTE 4: FILTROS")

        filter_routes = [

            "/admin/contatos?opt_in=1",

            "/admin/contatos?opt_in=0",

            "/admin/templates?category=UTILITY",

            "/admin/templates?status=APPROVED",

            "/admin/mensagens?direction=outbound",

            "/admin/mensagens?status=delivered",

            f"/admin/mensagens?contact_id={contact_id}"
        ]

        for route in filter_routes:

            response = client.get(
                route,
                base_url=base_url
            )

            assert response.status_code == 200

            print("OK:", route)

        print("\nTESTE 5: PAGINACAO")

        response = client.get(
            "/admin/mensagens?per_page=1&page=2",
            base_url=base_url
        )

        assert response.status_code == 200

        print("\nTESTE 6: REGISTRO INEXISTENTE")

        response = client.get(
            "/admin/contatos/999999999",
            base_url=base_url
        )

        assert response.status_code == 404

        print("\nTESTE 7: RESTRICAO DE PERFIL")

        viewer_client = app.test_client()

        with viewer_client.session_transaction(
            base_url=base_url
        ) as session:

            session["_user_id"], session["admin_session_token"] = sessao_teste(viewer["id"])

            session["_fresh"] = True

        for route in routes + detail_routes:

            response = viewer_client.get(
                route,
                base_url=base_url
            )

            assert response.status_code == 403

            print("Bloqueio correto:", route)

        print(
            "\nTODOS OS TESTES CONCLUIDOS COM SUCESSO."
        )


import unittest


class FluxoIntegradoTests(unittest.TestCase):
    def test_fluxo_integrado(self):
        main()
