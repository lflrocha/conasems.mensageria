
# Entrada padronizada: instala as proteções antes de importar a aplicação.
if __name__ == "__main__":
    from suporte_testes import executar_arquivo
    raise SystemExit(executar_arquivo(__file__))


import os
import re
import secrets
import sqlite3
import tempfile

from flask import Flask

from conasems.mensageria.storage import (
    get_connection
)

from conasems.mensageria.admin import (
    init_admin
)

from conasems.mensageria.services.admin_users import (
    AdminUserService
)


def main():

    with tempfile.TemporaryDirectory() as directory:

        test_db = os.path.join(
            directory,
            "campaigns-test.db"
        )

        from fixture_testes import criar_base, sessao_teste
        criar_base(test_db)

        os.environ["MENSAGERIA_DB_PATH"] = test_db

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

            if (
                os.path.realpath(actual_db)
                != os.path.realpath(test_db)
            ):

                raise RuntimeError(
                    "Banco temporario nao selecionado."
                )

            template = conn.execute("""
                SELECT id

                FROM templates

                WHERE status = 'APPROVED'

                LIMIT 1

            """).fetchone()

            assert template is not None

            template_id = template["id"]

            original_total = conn.execute("""
                SELECT COUNT(*)
                FROM campaigns
            """).fetchone()[0]

        finally:

            conn.close()

        app = Flask(__name__)

        init_admin(app)

        app.config["TESTING"] = True
        app.config["SESSION_PROTECTION"] = None

        service = AdminUserService()

        admin = service.create(
            username="test.campaign.admin."
                     + secrets.token_hex(3),
            name="Administrador de teste",
            password=secrets.token_hex(16),
            role="admin"
        )

        viewer = service.create(
            username="test.campaign.viewer."
                     + secrets.token_hex(3),
            name="Consulta de teste",
            password=secrets.token_hex(16),
            role="viewer"
        )

        base_url = "https://localhost"

        print("\nTESTE 1: BLOQUEAR ACESSO ANONIMO")

        client = app.test_client()

        response = client.get(
            "/admin/campanhas",
            base_url=base_url
        )

        assert response.status_code == 302

        print("\nTESTE 2: LISTAGEM ADMINISTRATIVA")

        admin_identity, admin_token = sessao_teste(admin["id"],mfa=True)
        with client.session_transaction(
            base_url=base_url
        ) as session:

            session["_user_id"] = admin_identity
            session["admin_session_token"] = admin_token

            session["_fresh"] = True

        response = client.get(
            "/admin/campanhas",
            base_url=base_url
        )

        assert response.status_code == 200

        print("\nTESTE 3: FORMULARIO DE CAMPANHA")

        response = client.get(
            "/admin/campanhas/nova",
            base_url=base_url
        )

        assert response.status_code == 200

        html = response.get_data(
            as_text=True
        )

        token = re.search(
            r'name="csrf_token"\s+value="([^"]+)"',
            html
        )

        assert token is not None

        csrf_token = token.group(1)

        print("\nTESTE 4: BLOQUEAR POST SEM CSRF")

        response = client.post(
            "/admin/campanhas/nova",
            base_url=base_url,
            data={
                "name": "Sem CSRF",
                "template_id": template_id
            }
        )

        assert response.status_code == 400

        print("\nTESTE 5: CRIAR RASCUNHO")

        campaign_name = (
            "Campanha de teste "
            + secrets.token_hex(4)
        )

        response = client.post(
            "/admin/campanhas/nova",
            base_url=base_url,
            headers={
                "Referer":
                    base_url + "/admin/campanhas/nova"
            },
            data={
                "csrf_token": csrf_token,
                "name": campaign_name,
                "description": "Teste automatizado",
                "template_id": template_id
            }
        )

        assert response.status_code == 302, (
            response.status_code,
            response.get_data(as_text=True)[:1000]
        )

        conn = get_connection()

        try:

            campaign = conn.execute("""
                SELECT *

                FROM campaigns

                WHERE name = ?

            """, (campaign_name,)).fetchone()

            assert campaign is not None

            assert campaign["status"] == "draft"

            campaign_id = campaign["id"]

            total = conn.execute("""
                SELECT COUNT(*)

                FROM campaign_recipients

                WHERE campaign_id = ?

            """, (campaign_id,)).fetchone()[0]

            assert total == 0

            assert campaign["scheduled_at"] is None

        finally:

            conn.close()

        print("\nTESTE 6: DETALHES DA CAMPANHA")

        response = client.get(
            f"/admin/campanhas/{campaign_id}",
            base_url=base_url
        )

        assert response.status_code == 200

        print("\nTESTE 7: TEMPLATE INVALIDO")

        response = client.post(
            "/admin/campanhas/nova",
            base_url=base_url,
            headers={
                "Referer":
                    base_url + "/admin/campanhas/nova"
            },
            data={
                "csrf_token": csrf_token,
                "name": "Campanha invalida",
                "template_id": "999999999"
            }
        )

        assert response.status_code == 200

        conn = get_connection()

        try:

            total = conn.execute("""
                SELECT COUNT(*)
                FROM campaigns
            """).fetchone()[0]

            assert total == original_total + 1

        finally:

            conn.close()

        print("\nTESTE 8: RESTRICOES DE PERFIL")

        viewer_client = app.test_client()

        with viewer_client.session_transaction(
            base_url=base_url
        ) as session:

            session["_user_id"], session["admin_session_token"] = sessao_teste(viewer["id"])

            session["_fresh"] = True

        for route in [
            "/admin/campanhas",
            "/admin/campanhas/nova",
            f"/admin/campanhas/{campaign_id}"
        ]:

            response = viewer_client.get(
                route,
                base_url=base_url
            )

            assert response.status_code == 403

            print("Bloqueio correto:", route)

        print("\nTESTE 9: CAMPANHA INEXISTENTE")

        response = client.get(
            "/admin/campanhas/999999999",
            base_url=base_url
        )

        assert response.status_code == 404

        print(
            "\nTODOS OS TESTES CONCLUIDOS COM SUCESSO."
        )


import unittest


class FluxoIntegradoTests(unittest.TestCase):
    def test_fluxo_integrado(self):
        main()
