
from ..storage import get_connection
from ..exceptions import MensageriaError

from .contacts import ContactService
from .admin_users import AdminUserService
from .identity import now
from .conflicts import ConflictService


class AdminContactService:

    @staticmethod
    def _get(conn, contact_id):

        row = conn.execute("""
            SELECT *

            FROM contacts

            WHERE id = ?

        """, (contact_id,)).fetchone()

        if row is None:

            raise MensageriaError(
                "Contato nao encontrado."
            )

        return dict(row)

    @staticmethod
    def _validate_name(name):

        name = (name or "").strip()

        if len(name) > 200:

            raise MensageriaError(
                "Nome excede 200 caracteres."
            )

        return name or None

    @staticmethod
    def _audit(conn, actor, action, details):

        AdminUserService.audit(
            conn,
            action=action,
            outcome="success",
            user_id=actor["id"],
            username=actor["username"],
            details=details
        )

    def create(self, name, phone, actor):

        phone = ContactService.normalize_input_phone(
            phone
        )

        name = self._validate_name(name)

        conn = get_connection()

        try:

            conn.execute("PRAGMA foreign_keys = ON")
            conn.execute("BEGIN IMMEDIATE")

            result = ContactService._upsert(
                conn,
                phone,
                name
            )

            contact = result["contact"]

            if not result["created"]:

                raise MensageriaError(
                    "Telefone ja cadastrado. "
                    "Localize o contato existente."
                )

            self._audit(
                conn,
                actor,
                "contact.create",
                {
                    "contact_id": contact["id"]
                }
            )

            conn.commit()

            return contact

        except Exception:

            conn.rollback()
            raise

        finally:

            conn.close()

    def update(self, contact_id, name, actor):

        name = self._validate_name(name)

        conn = get_connection()

        try:

            conn.execute("BEGIN IMMEDIATE")

            previous = self._get(
                conn,
                contact_id
            )

            if previous["name"] == name:

                conn.rollback()

                return previous

            conn.execute("""
                UPDATE contacts

                SET
                    name = ?,
                    updated_at = ?

                WHERE id = ?

            """, (
                name,
                now(),
                contact_id
            ))

            self._audit(
                conn,
                actor,
                "contact.update",
                {
                    "contact_id": contact_id,
                    "changed_fields": ["name"]
                }
            )

            result = self._get(
                conn,
                contact_id
            )

            conn.commit()

            return result

        except Exception:

            conn.rollback()
            raise

        finally:

            conn.close()

    def set_consent(
        self,
        contact_id,
        authorized,
        source,
        evidence,
        actor
    ):

        if type(authorized) is not bool:

            raise MensageriaError(
                "Operacao de consentimento invalida."
            )

        source = (source or "").strip()
        evidence = (evidence or "").strip()

        if not source or len(source) > 200:

            raise MensageriaError(
                "Informe uma origem valida."
            )

        if (authorized and not evidence) or len(evidence) > 2000:

            raise MensageriaError(
                "Informe a evidencia ou justificativa."
            )

        conn = get_connection()

        try:

            conn.execute("PRAGMA foreign_keys = ON")
            conn.execute("BEGIN IMMEDIATE")

            contact = self._get(
                conn,
                contact_id
            )

            if authorized:
                from .contact_corrections import replacement
                if replacement(conn,contact_id):
                    raise MensageriaError("Número substituído. Registre autorização no novo cadastro.")

                phone = ContactService.normalize_phone(
                    contact["phone"]
                )

                if ConflictService.has_pending(
                    conn,
                    phone
                ):

                    raise MensageriaError(
                        "Contato possui conflito "
                        "de identidade pendente."
                    )

            timestamp = now()

            if authorized:

                action = "opt_in"

                conn.execute("""
                    UPDATE contacts

                    SET
                        opt_in = 1,
                        opt_in_at = ?,
                        updated_at = ?

                    WHERE id = ?

                """, (
                    timestamp,
                    timestamp,
                    contact_id
                ))

            else:

                action = "opt_out"

                conn.execute("""
                    UPDATE contacts

                    SET
                        opt_in = 0,
                        opt_out_at = ?,
                        updated_at = ?

                    WHERE id = ?

                """, (
                    timestamp,
                    timestamp,
                    contact_id
                ))

            conn.execute("""
                INSERT INTO contact_consents (

                    contact_id,
                    action,
                    source,
                    evidence,
                    created_at

                )

                VALUES (?, ?, ?, ?, ?)

            """, (
                contact_id,
                action,
                source,
                evidence,
                timestamp
            ))

            self._audit(
                conn,
                actor,
                "contact.consent",
                {
                    "contact_id": contact_id,
                    "previous_opt_in": bool(
                        contact["opt_in"]
                    ),
                    "authorized": authorized,
                    "source": source
                }
            )

            conn.commit()

            return {
                "contact_id": contact_id,
                "authorized": authorized,
                "action": action
            }

        except Exception:

            conn.rollback()
            raise

        finally:

            conn.close()

