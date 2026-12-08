
import json

from ..storage import get_connection
from ..exceptions import MensageriaError

from .identity import (
    resolve_contact,
    now,
)


class ConflictService:

    @staticmethod
    def register(
        conn,
        phone_contact_id,
        wa_contact_id,
        phone,
        wa_id,
        wamid,
        payload=None
    ):

        timestamp = now()

        conn.execute("""
            INSERT INTO contact_conflicts (
                phone_contact_id,
                wa_contact_id,
                phone,
                wa_id,
                wamid,
                payload,
                status,
                created_at,
                updated_at
            )
            VALUES (
                ?, ?, ?, ?, ?, ?,
                'pending', ?, ?
            )

            ON CONFLICT(wamid) DO NOTHING

        """, (
            phone_contact_id,
            wa_contact_id,
            phone,
            wa_id,
            wamid,
            json.dumps(
                payload or {},
                ensure_ascii=False
            ),
            timestamp,
            timestamp
        ))

        row = conn.execute("""
            SELECT id
            FROM contact_conflicts
            WHERE wamid = ?
        """, (wamid,)).fetchone()

        return row["id"]

    def list(
        self,
        status=None,
        limit=100,
        offset=0
    ):

        conn = get_connection()

        try:

            query = """
                SELECT *
                FROM contact_conflicts
                WHERE 1 = 1
            """

            parameters = []

            if status:

                query += " AND status = ?"
                parameters.append(status)

            query += """
                ORDER BY created_at DESC, id DESC
                LIMIT ? OFFSET ?
            """

            parameters.extend([
                max(1, limit),
                max(0, offset)
            ])

            rows = conn.execute(
                query,
                parameters
            ).fetchall()

            return [dict(row) for row in rows]

        finally:

            conn.close()

    def get(self, conflict_id):

        conn = get_connection()

        try:

            row = conn.execute("""
                SELECT *
                FROM contact_conflicts
                WHERE id = ?
            """, (conflict_id,)).fetchone()

            return dict(row) if row else None

        finally:

            conn.close()

    @staticmethod
    def has_pending(conn, identifier):

        contact_id = resolve_contact(
            conn,
            identifier
        )

        row = conn.execute("""
            SELECT id
            FROM contact_conflicts
            WHERE status = 'pending'
              AND (
                    phone = ?
                    OR wa_id = ?
                    OR phone_contact_id = ?
                    OR wa_contact_id = ?
              )
            LIMIT 1

        """, (
            identifier,
            identifier,
            contact_id,
            contact_id
        )).fetchone()

        return row is not None

    def assert_can_send(self, identifier):

        conn = get_connection()

        try:

            if self.has_pending(conn, identifier):

                raise MensageriaError(
                    "Envio bloqueado: contato possui "
                    "conflito de identidade pendente."
                )

        finally:

            conn.close()

    def resolve(
        self,
        conflict_id,
        resolution,
        resolved_by
    ):

        if not resolution or not resolution.strip():

            raise MensageriaError(
                "Informe a justificativa da resolucao."
            )

        if not resolved_by or not resolved_by.strip():

            raise MensageriaError(
                "Informe o responsavel pela resolucao."
            )

        conn = get_connection()

        try:

            conn.execute("BEGIN IMMEDIATE")

            conflict = conn.execute("""
                SELECT *
                FROM contact_conflicts
                WHERE id = ?
            """, (conflict_id,)).fetchone()

            if not conflict:

                raise MensageriaError(
                    "Conflito nao encontrado."
                )

            if conflict["status"] != "pending":

                raise MensageriaError(
                    "Conflito nao esta pendente."
                )

            phone_id = resolve_contact(
                conn,
                conflict["phone"]
            )

            wa_contact_id = resolve_contact(
                conn,
                conflict["wa_id"]
            )

            if (
                phone_id is None
                or wa_contact_id is None
                or phone_id != wa_contact_id
            ):

                raise MensageriaError(
                    "Os identificadores ainda nao "
                    "pertencem ao mesmo contato."
                )

            timestamp = now()

            conn.execute("""
                UPDATE contact_conflicts
                SET
                    status = 'resolved',
                    resolution = ?,
                    resolved_by = ?,
                    resolved_at = ?,
                    updated_at = ?
                WHERE id = ?

            """, (
                resolution,
                resolved_by,
                timestamp,
                timestamp,
                conflict_id
            ))

            conn.commit()

            return {
                "id": conflict_id,
                "status": "resolved"
            }

        except Exception:

            conn.rollback()
            raise

        finally:

            conn.close()

