
from ..storage import get_connection
from ..exceptions import MensageriaError

from .identity import now


class CampaignService:

    def create(
        self,
        name,
        template_name,
        created_by,
        description=None,
        language="pt_BR"
    ):

        name = str(name or "").strip()
        template_name = str(template_name or "").strip()
        created_by = str(created_by or "").strip()
        language = str(language or "").strip()

        if not name:
            raise MensageriaError(
                "Informe o nome da campanha."
            )

        if not template_name:
            raise MensageriaError(
                "Informe o nome do template."
            )

        if not created_by:
            raise MensageriaError(
                "Informe o responsavel pela campanha."
            )

        if not language:
            raise MensageriaError(
                "Informe o idioma do template."
            )

        timestamp = now()

        conn = get_connection()

        try:

            conn.execute("PRAGMA foreign_keys = ON")
            conn.execute("BEGIN IMMEDIATE")

            template = conn.execute("""
                SELECT *
                FROM templates
                WHERE name = ?
                  AND language = ?
                ORDER BY updated_at DESC
                LIMIT 1
            """, (
                template_name,
                language
            )).fetchone()

            if not template:

                raise MensageriaError(
                    "Template nao encontrado na base local. "
                    "Sincronize os templates."
                )

            cursor = conn.execute("""
                INSERT INTO campaigns (
                    name,
                    description,
                    template_name,
                    language,
                    status,
                    created_by,
                    created_at,
                    updated_at
                )
                VALUES (
                    ?, ?, ?, ?,
                    'draft', ?, ?, ?
                )
            """, (
                name,
                description,
                template_name,
                language,
                created_by,
                timestamp,
                timestamp
            ))

            campaign_id = cursor.lastrowid

            row = conn.execute("""
                SELECT *
                FROM campaigns
                WHERE id = ?
            """, (campaign_id,)).fetchone()

            result = dict(row)

            conn.commit()

            return result

        except Exception:

            conn.rollback()
            raise

        finally:

            conn.close()

    def get(self, campaign_id):

        conn = get_connection()

        try:

            row = conn.execute("""
                SELECT
                    c.*,
                    (
                        SELECT COUNT(*)
                        FROM campaign_recipients r
                        WHERE r.campaign_id = c.id
                    ) AS total_recipients
                FROM campaigns c
                WHERE c.id = ?
            """, (campaign_id,)).fetchone()

            return dict(row) if row else None

        finally:

            conn.close()

    def list(
        self,
        status=None,
        search=None,
        limit=100,
        offset=0
    ):

        conn = get_connection()

        try:

            query = """
                SELECT
                    c.*,
                    (
                        SELECT COUNT(*)
                        FROM campaign_recipients r
                        WHERE r.campaign_id = c.id
                    ) AS total_recipients
                FROM campaigns c
                WHERE 1 = 1
            """

            parameters = []

            if status:

                query += " AND c.status = ?"
                parameters.append(status)

            if search:

                query += """
                    AND (
                        c.name LIKE ?
                        OR c.description LIKE ?
                        OR c.template_name LIKE ?
                    )
                """

                parameters.extend([
                    f"%{search}%",
                    f"%{search}%",
                    f"%{search}%"
                ])

            query += """
                ORDER BY c.created_at DESC, c.id DESC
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

    def update(
        self,
        campaign_id,
        name=None,
        description=None
    ):

        conn = get_connection()

        try:

            conn.execute("BEGIN IMMEDIATE")

            row = conn.execute("""
                SELECT *
                FROM campaigns
                WHERE id = ?
            """, (campaign_id,)).fetchone()

            if not row:

                raise MensageriaError(
                    "Campanha nao encontrada."
                )

            if row["status"] != "draft":

                raise MensageriaError(
                    "Somente campanhas em rascunho "
                    "podem ser editadas."
                )

            if name is not None:

                name = name.strip()

                if not name:

                    raise MensageriaError(
                        "O nome nao pode ser vazio."
                    )

            conn.execute("""
                UPDATE campaigns
                SET
                    name = COALESCE(?, name),
                    description = COALESCE(
                        ?, description
                    ),
                    updated_at = ?
                WHERE id = ?
            """, (
                name,
                description,
                now(),
                campaign_id
            ))

            updated = conn.execute("""
                SELECT *
                FROM campaigns
                WHERE id = ?
            """, (campaign_id,)).fetchone()

            conn.commit()

            return dict(updated)

        except Exception:

            conn.rollback()
            raise

        finally:

            conn.close()

    def cancel(self, campaign_id):

        conn = get_connection()

        try:

            conn.execute("PRAGMA foreign_keys = ON")
            conn.execute("BEGIN IMMEDIATE")

            row = conn.execute("""
                SELECT *
                FROM campaigns
                WHERE id = ?
            """, (campaign_id,)).fetchone()

            if not row:

                raise MensageriaError(
                    "Campanha nao encontrada."
                )

            if row["status"] != "draft":

                raise MensageriaError(
                    "Somente campanhas em rascunho "
                    "podem ser canceladas nesta versao."
                )

            timestamp = now()

            conn.execute("""
                UPDATE campaign_recipients
                SET
                    status = 'cancelled',
                    updated_at = ?
                WHERE campaign_id = ?
                  AND status IN ('pending', 'queued')
            """, (
                timestamp,
                campaign_id
            ))

            conn.execute("""
                UPDATE campaigns
                SET
                    status = 'cancelled',
                    finished_at = ?,
                    updated_at = ?
                WHERE id = ?
            """, (
                timestamp,
                timestamp,
                campaign_id
            ))

            conn.commit()

            return {
                "id": campaign_id,
                "status": "cancelled"
            }

        except Exception:

            conn.rollback()
            raise

        finally:

            conn.close()

    def statistics(self, campaign_id):

        conn = get_connection()

        try:

            campaign = conn.execute("""
                SELECT id
                FROM campaigns
                WHERE id = ?
            """, (campaign_id,)).fetchone()

            if not campaign:

                raise MensageriaError(
                    "Campanha nao encontrada."
                )

            rows = conn.execute("""
                SELECT
                    status,
                    COUNT(*) AS total
                FROM campaign_recipients
                WHERE campaign_id = ?
                GROUP BY status
            """, (campaign_id,)).fetchall()

            result = {
                "pending": 0,
                "queued": 0,
                "processing": 0,
                "accepted": 0,
                "sent": 0,
                "delivered": 0,
                "read": 0,
                "failed": 0,
                "skipped": 0,
                "cancelled": 0,
                "uncertain": 0
            }

            for row in rows:

                result[row["status"]] = row["total"]

            result["total"] = sum(result.values())

            return result

        finally:

            conn.close()

