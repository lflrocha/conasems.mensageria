
from ..storage import get_connection
from ..exceptions import MensageriaError

from .dispatch import DispatchService
from . import recovery_hold

from .dispatch_lock import (
    dispatch_lock,
    DispatchLockBusy
)


class DispatchSafetyError(MensageriaError):

    pass


class ContinuousDispatchService:

    def __init__(self, dispatch=None):

        self.dispatch = (
            dispatch
            if dispatch is not None
            else DispatchService()
        )

    @staticmethod
    def assert_safe(conn):

        if recovery_hold.active(conn):
            raise DispatchSafetyError(recovery_hold.REASON)

        processing = conn.execute("""
            SELECT
                id,
                campaign_id

            FROM campaign_recipients

            WHERE status = 'processing'

            LIMIT 1

        """).fetchone()

        if processing:

            raise DispatchSafetyError(
                "Existe uma tentativa em processamento "
                f"sem conclusao. Destinatario: "
                f"{processing['id']}. "
                "Execute a recuperacao administrativa."
            )

        uncertain = conn.execute("""
            SELECT
                r.id,
                r.campaign_id

            FROM campaign_recipients r

            JOIN campaigns c
                ON c.id = r.campaign_id

            WHERE r.status = 'uncertain'

              AND c.status IN (
                  'scheduled',
                  'running'
              )

            LIMIT 1

        """).fetchone()

        if uncertain:

            raise DispatchSafetyError(
                "Campanha ativa possui resultado incerto. "
                f"Campanha: {uncertain['campaign_id']}."
            )

    @staticmethod
    def next_campaign(conn):

        row = conn.execute("""
            SELECT
                c.id,
                c.name,
                c.status,
                c.scheduled_at

            FROM campaigns c

            WHERE c.status IN (
                'scheduled',
                'running'
            )

              AND julianday(c.scheduled_at)
                  <= julianday('now')

              AND EXISTS (

                  SELECT 1

                  FROM campaign_recipients r

                  WHERE r.campaign_id = c.id

                    AND r.status = 'queued'

                    AND r.attempts = 0

                    AND r.message_id IS NULL

                    AND julianday(r.next_attempt_at)
                        <= julianday('now')
              )

            ORDER BY

                CASE
                    WHEN c.status = 'running'
                    THEN 0
                    ELSE 1
                END,

                julianday(c.scheduled_at),
                c.id

            LIMIT 1

        """).fetchone()

        return dict(row) if row else None

    def process_one(self):

        try:

            with dispatch_lock():

                conn = get_connection()

                try:

                    conn.execute("BEGIN")

                    self.assert_safe(conn)

                    campaign = self.next_campaign(
                        conn
                    )

                finally:

                    conn.rollback()
                    conn.close()

                if campaign is None:

                    return {
                        "status": "idle"
                    }

                result = self.dispatch.dispatch_one(
                    campaign["id"]
                )

                if result is None:

                    return {
                        "status": "idle"
                    }

                result = dict(result)

                result.setdefault(
                    "campaign_id",
                    campaign["id"]
                )

                return result

        except DispatchLockBusy:

            return {
                "status": "busy"
            }

    def status(self):

        conn = get_connection()

        try:

            campaigns = conn.execute("""
                SELECT
                    status,
                    COUNT(*) AS total

                FROM campaigns

                GROUP BY status

            """).fetchall()

            recipients = conn.execute("""
                SELECT
                    status,
                    COUNT(*) AS total

                FROM campaign_recipients

                GROUP BY status

            """).fetchall()

            next_campaign = self.next_campaign(
                conn
            )

            try:

                self.assert_safe(conn)

                safe = True
                safety_reason = None

            except DispatchSafetyError as exc:

                safe = False
                safety_reason = str(exc)

            capacity = None
            if isinstance(self.dispatch, DispatchService):
                from .messaging_quota import MessagingQuotaService
                capacity = MessagingQuotaService().status()

            return {
                "capacity": capacity,
                "safe": safe,
                "safety_reason": safety_reason,
                "next_campaign": next_campaign,
                "campaigns": {
                    row["status"]: row["total"]
                    for row in campaigns
                },
                "recipients": {
                    row["status"]: row["total"]
                    for row in recipients
                }
            }

        finally:

            conn.close()

