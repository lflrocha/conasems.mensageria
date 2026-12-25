
import re
import json

from werkzeug.security import (
    generate_password_hash,
    check_password_hash
)

from ..storage import get_connection
from ..exceptions import MensageriaError

from .identity import now
from . import login_protection


DUMMY_HASH = generate_password_hash(
    "invalid-user-placeholder",
    method="scrypt"
)


class AdminUserService:

    ROLES = (
        "admin",
        "manager",
        "operator",
        "viewer"
    )

    MAX_FAILURES = login_protection.MAX_FAILURES
    LOCK_MINUTES = login_protection.LOCK_MINUTES

    @staticmethod
    def normalize_username(username):

        return username.strip().lower()

    @staticmethod
    def validate_password(password):

        if len(password) < 12:

            raise MensageriaError(
                "A senha deve possuir pelo menos "
                "12 caracteres."
            )

        if len(password) > 128:

            raise MensageriaError(
                "Senha excede o tamanho permitido."
            )

    @staticmethod
    def public_user(row):

        result = dict(row)

        result.pop("password_hash", None)

        return result

    @staticmethod
    def audit(
        conn,
        action,
        outcome,
        user_id=None,
        username=None,
        ip_address=None,
        details=None
    ):

        conn.execute("""
            INSERT INTO admin_audit (
                user_id,
                username,
                action,
                outcome,
                ip_address,
                details,
                created_at
            )

            VALUES (?, ?, ?, ?, ?, ?, ?)

        """, (
            user_id,
            username,
            action,
            outcome,
            ip_address,
            json.dumps(
                details or {},
                ensure_ascii=False
            ),
            now()
        ))

    def create(
        self,
        username,
        name,
        password,
        role="viewer",
        email=None,
        operator="cli"
    ):

        username = self.normalize_username(
            username
        )

        if not re.fullmatch(
            r"[a-z0-9._-]{3,64}",
            username
        ):

            raise MensageriaError(
                "Nome de usuario invalido."
            )

        if not name.strip():

            raise MensageriaError(
                "Nome obrigatorio."
            )

        if role not in self.ROLES:

            raise MensageriaError(
                "Perfil invalido."
            )

        self.validate_password(password)

        password_hash = generate_password_hash(
            password,
            method="scrypt"
        )

        email = (
            email.strip().lower()
            if email else None
        )

        conn = get_connection()

        try:

            conn.execute("BEGIN IMMEDIATE")

            existing = conn.execute("""
                SELECT id
                FROM admin_users
                WHERE username = ?
                   OR email = ?
            """, (
                username,
                email
            )).fetchone()

            if existing:

                raise MensageriaError(
                    "Usuario ou email ja cadastrado."
                )

            timestamp = now()

            cursor = conn.execute("""
                INSERT INTO admin_users (
                    username,
                    name,
                    email,
                    password_hash,
                    role,
                    active,
                    created_at,
                    updated_at
                )

                VALUES (?, ?, ?, ?, ?, 1, ?, ?)

            """, (
                username,
                name.strip(),
                email,
                password_hash,
                role,
                timestamp,
                timestamp
            ))

            user_id = cursor.lastrowid

            self.audit(
                conn,
                action="create_user",
                outcome="success",
                user_id=user_id,
                username=username,
                details={
                    "operator": operator,
                    "role": role
                }
            )

            conn.commit()

            return {
                "id": user_id,
                "username": username,
                "name": name.strip(),
                "role": role,
                "active": True
            }

        except Exception:

            conn.rollback()
            raise

        finally:

            conn.close()

    def get(self, user_id):

        conn = get_connection()

        try:

            row = conn.execute("""
                SELECT *
                FROM admin_users
                WHERE id = ?
            """, (user_id,)).fetchone()

            return (
                self.public_user(row)
                if row else None
            )

        finally:

            conn.close()

    def list(self):

        conn = get_connection()

        try:

            rows = conn.execute("""
                SELECT *
                FROM admin_users
                ORDER BY username
            """).fetchall()

            return [
                self.public_user(row)
                for row in rows
            ]

        finally:

            conn.close()

    def authenticate(self, username, password, ip_address=None, *, primary_only=False):
        username = self.normalize_username(username)
        if len(username) > 64 or len(password) > 128:
            return None
        return login_protection.authenticate(
            username, password, ip_address,
            connect=get_connection, verify=check_password_hash,
            dummy_hash=DUMMY_HASH, audit=self.audit, primary_only=primary_only
        )

    def login_locks(self):
        conn = get_connection()
        try:
            return login_protection.active_locks(conn, login_protection.utc_now())
        finally:
            conn.close()

    def unlock_login(self, username, operator):
        return login_protection.unlock_login(
            self.normalize_username(username), operator,
            connect=get_connection, audit=self.audit
        )

    def change_password(
        self,
        user_id,
        password,
        operator
    ):

        self.validate_password(password)

        password_hash = generate_password_hash(
            password,
            method="scrypt"
        )

        conn = get_connection()

        try:

            conn.execute("BEGIN IMMEDIATE")

            user = conn.execute("""
                SELECT *
                FROM admin_users
                WHERE id = ?
            """, (user_id,)).fetchone()

            if not user:

                raise MensageriaError(
                    "Usuario nao encontrado."
                )

            conn.execute("""
                UPDATE admin_users

                SET
                    password_hash = ?,
                    session_version =
                        session_version + 1,
                    updated_at = ?

                WHERE id = ?

            """, (
                password_hash,
                now(),
                user_id
            ))

            conn.execute("""
                DELETE FROM admin_login_limits
                WHERE username = ?
            """, (user["username"],))

            self.audit(
                conn,
                action="change_password",
                outcome="success",
                user_id=user_id,
                username=user["username"],
                details={
                    "operator": operator
                }
            )

            conn.commit()

        except Exception:

            conn.rollback()
            raise

        finally:

            conn.close()

