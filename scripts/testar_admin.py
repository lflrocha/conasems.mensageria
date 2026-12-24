
# Entrada padronizada: instala as proteções antes de importar a aplicação.
if __name__ == "__main__":
    from suporte_testes import executar_arquivo
    raise SystemExit(executar_arquivo(__file__))


import os
import tempfile
import secrets

from flask import Flask

from conasems.mensageria.storage import (
    get_connection
)

from conasems.mensageria.admin_schema import (
    ADMIN_SCHEMA
)

from conasems.mensageria.services.admin_users import (
    AdminUserService
)

from conasems.mensageria.admin.auth import (
    AdminUser,
    load_user
)

from conasems.mensageria.admin.permissions import (
    has_permission
)

from conasems.mensageria.admin import (
    init_admin
)


def main():

    with tempfile.TemporaryDirectory() as directory:

        test_db = os.path.join(
            directory,
            "admin-test.db"
        )

        os.environ[
            "MENSAGERIA_DB_PATH"
        ] = test_db

        os.environ[
            "MENSAGERIA_ADMIN_ENABLED"
        ] = "true"

        os.environ[
            "MENSAGERIA_ADMIN_SECRET_KEY"
        ] = secrets.token_hex(48)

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

            conn.executescript(
                ADMIN_SCHEMA
            )

            conn.commit()

        finally:

            conn.close()

        service = AdminUserService()

        password = "Senha-Ficticia-123456"

        print("\nTESTE 1: CRIACAO DE USUARIO")

        created = service.create(
            username="admin.teste",
            name="Administrador de teste",
            password=password,
            role="admin"
        )

        user_id = created["id"]

        assert user_id == 1

        print("\nTESTE 2: PROTECAO DA SENHA")

        conn = get_connection()

        try:

            row = conn.execute("""
                SELECT password_hash
                FROM admin_users
                WHERE id = ?
            """, (user_id,)).fetchone()

            assert row["password_hash"] != password

            assert row["password_hash"].startswith(
                "scrypt:"
            )

        finally:

            conn.close()

        print("\nTESTE 3: AUTENTICACAO VALIDA")

        user = service.authenticate(
            "admin.teste",
            password
        )

        assert user["id"] == user_id

        print("\nTESTE 4: AUTENTICACAO INVALIDA")

        assert service.authenticate(
            "admin.teste",
            "senha-incorreta"
        ) is None

        print("\nTESTE 5: USUARIO INEXISTENTE")

        assert service.authenticate(
            "usuario.inexistente",
            password
        ) is None

        print("\nTESTE 6: BLOQUEIO TEMPORARIO")

        for _ in range(4):

            assert service.authenticate(
                "admin.teste",
                "senha-incorreta"
            ) is None

        assert service.authenticate(
            "admin.teste",
            password
        ) is None

        assert service.login_locks()[0]["username"] == "admin.teste"
        assert service.unlock_login("admin.teste", "teste")["cleared"]
        assert service.login_locks() == []
        assert service.authenticate("admin.teste", password) is not None

        print("\nTESTE 7: PERMISSOES")

        admin = AdminUser(
            service.get(user_id)
        )

        assert has_permission(
            admin,
            "users.manage"
        )

        viewer_data = service.create(
            username="consulta.teste",
            name="Consulta de teste",
            password=password,
            role="viewer"
        )

        viewer = AdminUser(
            service.get(viewer_data["id"])
        )

        assert has_permission(
            viewer,
            "dashboard.view"
        )

        assert not has_permission(
            viewer,
            "campaigns.create"
        )

        assert not has_permission(
            viewer,
            "finance.approve_budget"
        )

        print("\nTESTE 8: INVALIDACAO DE SESSOES")

        old_identity = admin.get_id()
        for _ in range(5):
            assert service.authenticate("admin.teste", "senha-incorreta") is None
        assert service.login_locks()

        service.change_password(
            user_id,
            "Nova-Senha-Ficticia-123456",
            operator="teste"
        )

        assert load_user(
            old_identity
        ) is None
        assert service.login_locks() == []

        assert service.authenticate(
            "admin.teste",
            "Nova-Senha-Ficticia-123456"
        ) is not None

        print("\nTESTE 9: USUARIO DESATIVADO")

        conn = get_connection()

        try:

            conn.execute("""
                UPDATE admin_users
                SET active = 0
                WHERE id = ?
            """, (viewer.id,))

            conn.commit()

        finally:

            conn.close()

        assert load_user(
            viewer.get_id()
        ) is None

        print("\nTESTE 10: PROTECAO DE ROTAS")

        app = Flask(__name__)

        init_admin(app)

        client = app.test_client()

        base_url = "https://localhost"

        response = client.get(
            "/admin/",
            base_url=base_url
        )

        assert response.status_code == 302

        assert "/admin/login" in (
            response.headers["Location"]
        )

        print("\nTESTE 11: TELA DE LOGIN")

        response = client.get(
            "/admin/login",
            base_url=base_url
        )

        assert response.status_code == 200

        assert b"csrf_token" in response.data

        print("\nTESTE 12: PROTECAO CSRF")

        response = client.post(
            "/admin/login",
            data={
                "username": "admin.teste",
                "password": password
            },
            base_url=base_url
        )

        assert response.status_code == 400

        print("\nTESTE 13: CABECALHOS DE SEGURANCA")

        response = client.get(
            "/admin/login",
            base_url=base_url
        )

        assert (
            response.headers["X-Frame-Options"]
            == "DENY"
        )

        assert (
            "no-store"
            in response.headers["Cache-Control"]
        )

        assert (
            "Content-Security-Policy"
            in response.headers
        )

        print("\nTESTE 14: AUDITORIA")

        conn = get_connection()

        try:

            total = conn.execute("""
                SELECT COUNT(*)
                FROM admin_audit
            """).fetchone()[0]

            assert total > 0

        finally:

            conn.close()

        print(
            "\nTODOS OS TESTES CONCLUIDOS COM SUCESSO."
        )


import unittest


class FluxoIntegradoTests(unittest.TestCase):
    def test_fluxo_integrado(self):
        main()
