
from datetime import datetime, timezone

from ..storage import get_connection
from ..exceptions import MensageriaError
from .contact_delivery import refresh_message


class CampaignStatusService:

    VALID_STATUSES = (
        "accepted",
        "sent",
        "delivered",
        "read",
        "failed"
    )

    @staticmethod
    def now():

        return datetime.now(
            timezone.utc
        ).isoformat()

    @classmethod
    def sync_message(cls, conn, message_id):

        message = conn.execute("""
            SELECT
                id,
                status,
                status_at,
                direction
            FROM messages
            WHERE id = ?
        """, (message_id,)).fetchone()

        if not message:

            return 0

        if message["direction"] != "outbound":

            return 0

        status = message["status"]

        if status not in cls.VALID_STATUSES:

            return 0

        error_code = None
        error_message = None

        if status == "failed":

            error = conn.execute("""
                SELECT
                    error_code,
                    error_message
                FROM message_status
                WHERE message_id = ?
                  AND status = 'failed'
                ORDER BY julianday(event_at) DESC,
                         id DESC
                LIMIT 1
            """, (message_id,)).fetchone()

            if error:

                error_code = error["error_code"]
                error_message = error["error_message"]

        cursor = conn.execute("""
            UPDATE campaign_recipients
            SET
                status = ?,
                error_code = ?,
                error_message = ?,
                updated_at = ?

            WHERE message_id = ?

              AND status IN (
                  'accepted',
                  'sent',
                  'delivered',
                  'read',
                  'failed'
              )

              AND (
                  status IS NOT ?
                  OR error_code IS NOT ?
                  OR error_message IS NOT ?
              )

        """, (
            status,
            error_code,
            error_message,
            cls.now(),
            message_id,
            status,
            error_code,
            error_message
        ))

        refresh_message(conn, message_id)
        return cursor.rowcount

    def reconcile(
        self,
        campaign_id=None,
        dry_run=False
    ):

        conn = get_connection()

        result = {
            "campaign_id": campaign_id,
            "analyzed": 0,
            "updated": 0,
            "unchanged": 0,
            "transitions": {},
            "dry_run": dry_run
        }

        try:

            conn.execute("PRAGMA foreign_keys = ON")
            conn.execute("BEGIN IMMEDIATE")

            if campaign_id is not None:

                campaign = conn.execute("""
                    SELECT id
                    FROM campaigns
                    WHERE id = ?
                """, (campaign_id,)).fetchone()

                if not campaign:

                    raise MensageriaError(
                        "Campanha nao encontrada."
                    )

            query = """
                SELECT
                    r.id,
                    r.message_id,
                    r.status AS recipient_status,
                    m.status AS message_status

                FROM campaign_recipients r

                JOIN messages m
                    ON m.id = r.message_id

                WHERE m.direction = 'outbound'

                  AND r.status IN (
                      'accepted',
                      'sent',
                      'delivered',
                      'read',
                      'failed'
                  )
            """

            parameters = []

            if campaign_id is not None:

                query += " AND r.campaign_id = ?"

                parameters.append(campaign_id)

            query += " ORDER BY r.id"

            rows = conn.execute(
                query,
                parameters
            ).fetchall()

            for row in rows:

                result["analyzed"] += 1

                updated = self.sync_message(
                    conn,
                    row["message_id"]
                )

                if updated:

                    result["updated"] += updated

                    transition = (
                        f"{row['recipient_status']}"
                        f" -> {row['message_status']}"
                    )

                    result["transitions"][transition] = (
                        result["transitions"].get(
                            transition, 0
                        ) + updated
                    )

                else:

                    result["unchanged"] += 1

            if dry_run:

                conn.rollback()

            else:

                conn.commit()

            return result

        except Exception:

            conn.rollback()
            raise

        finally:

            conn.close()

