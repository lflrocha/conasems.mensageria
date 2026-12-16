
import os
import json

from datetime import (
    datetime,
    timezone,
    timedelta
)

from dotenv import load_dotenv

from ..storage import get_connection
from ..exceptions import MensageriaError

from .dispatch_lock import dispatch_lock
from .campaign_status import CampaignStatusService

from .financial_reservation import (
    FinancialReservationService
)


class RecoveryService:

    @staticmethod
    def now():

        return datetime.now(
            timezone.utc
        ).isoformat()

    @staticmethod
    def timeout():

        load_dotenv()

        try:

            value = int(
                os.environ.get(
                    "MENSAGERIA_DISPATCHER_RECOVERY_TIMEOUT",
                    "300"
                )
            )

        except ValueError as exc:

            raise MensageriaError(
                "Timeout de recuperacao invalido."
            ) from exc

        if value < 60:

            raise MensageriaError(
                "Timeout minimo: 60 segundos."
            )

        return value

    @staticmethod
    def assert_disabled():

        load_dotenv()

        enabled = os.environ.get(
            "MENSAGERIA_DISPATCHER_ENABLED",
            "false"
        ).strip().lower()

        if enabled != "false":

            raise MensageriaError(
                "Desabilite o dispatcher antes "
                "de executar a recuperacao."
            )

    @classmethod
    def audit(
        cls,
        conn,
        recipient,
        action,
        new_status,
        operator,
        reason,
        details=None
    ):

        conn.execute("""
            INSERT INTO dispatch_audit (
                campaign_id,
                recipient_id,
                action,
                previous_status,
                new_status,
                operator,
                reason,
                details,
                created_at
            )

            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)

        """, (
            recipient["campaign_id"],
            recipient["id"],
            action,
            recipient["status"],
            new_status,
            operator,
            reason,
            json.dumps(
                details or {},
                ensure_ascii=False
            ),
            cls.now()
        ))

    def inspect(self):

        conn = get_connection()

        try:

            rows = conn.execute("""
                SELECT
                    r.id,
                    r.campaign_id,
                    ca.name AS campaign_name,
                    ca.status AS campaign_status,
                    r.status,
                    r.attempts,
                    r.message_id,
                    r.last_attempt_at,
                    r.error_code,
                    r.error_message,
                    CAST(
                        (
                            julianday('now')
                            - julianday(r.last_attempt_at)
                        ) * 86400 AS INTEGER
                    ) AS elapsed_seconds

                FROM campaign_recipients r

                JOIN campaigns ca
                    ON ca.id = r.campaign_id

                WHERE r.status IN (
                    'processing',
                    'uncertain'
                )

                ORDER BY r.id
            """).fetchall()

            return [dict(row) for row in rows]

        finally:

            conn.close()

    def recover(
        self,
        operator,
        dry_run=False
    ):

        if not operator.strip():

            raise MensageriaError(
                "Operador obrigatorio."
            )

        self.assert_disabled()

        with dispatch_lock():

            self.assert_disabled()

            return self._recover(
                operator,
                dry_run
            )

    def _recover(
        self,
        operator,
        dry_run
    ):

        cutoff = (
            datetime.now(timezone.utc)
            - timedelta(seconds=self.timeout())
        ).isoformat()

        result = {
            "analyzed": 0,
            "recovered": 0,
            "campaigns_paused": [],
            "recipients": [],
            "dry_run": dry_run
        }

        conn = get_connection()

        try:

            conn.execute("PRAGMA foreign_keys = ON")
            conn.execute("BEGIN IMMEDIATE")

            rows = conn.execute("""
                SELECT *
                FROM campaign_recipients

                WHERE status = 'processing'

                  AND julianday(last_attempt_at)
                      <= julianday(?)

                ORDER BY id

            """, (cutoff,)).fetchall()

            for row in rows:

                recipient = dict(row)

                result["analyzed"] += 1

                timestamp = self.now()

                cursor = conn.execute("""
                    UPDATE campaign_recipients

                    SET
                        status = 'uncertain',
                        next_attempt_at = NULL,
                        error_code = 'interrupted',
                        error_message = ?,
                        updated_at = ?

                    WHERE id = ?
                      AND status = 'processing'

                """, (
                    "Tentativa interrompida. "
                    "Resultado do envio desconhecido.",
                    timestamp,
                    recipient["id"]
                ))

                if cursor.rowcount != 1:

                    raise MensageriaError(
                        "Estado do destinatario alterado."
                    )

                FinancialReservationService.settle(
                    conn=conn,
                    recipient_id=recipient["id"],
                    recipient_status="uncertain",
                    notes="Tentativa interrompida."
                )


                paused = conn.execute("""
                    UPDATE campaigns

                    SET
                        status = 'paused',
                        updated_at = ?

                    WHERE id = ?
                      AND status IN (
                          'running',
                          'scheduled'
                      )

                """, (
                    timestamp,
                    recipient["campaign_id"]
                ))

                if paused.rowcount:

                    result["campaigns_paused"].append(
                        recipient["campaign_id"]
                    )

                self.audit(
                    conn=conn,
                    recipient=recipient,
                    action="recover_interrupted",
                    new_status="uncertain",
                    operator=operator,
                    reason="Tentativa interrompida.",
                    details={
                        "attempts": recipient["attempts"],
                        "last_attempt_at": (
                            recipient["last_attempt_at"]
                        )
                    }
                )

                result["recovered"] += 1

                result["recipients"].append(
                    recipient["id"]
                )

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

    def resolve(
        self,
        recipient_id,
        operator,
        reason,
        message_id=None,
        close=False
    ):

        if not operator.strip() or not reason.strip():

            raise MensageriaError(
                "Operador e justificativa obrigatorios."
            )

        if (message_id is not None) == close:

            raise MensageriaError(
                "Informe uma mensagem ou autorize "
                "o encerramento sem reenvio."
            )

        self.assert_disabled()

        with dispatch_lock():

            self.assert_disabled()

            return self._resolve(
                recipient_id,
                operator,
                reason,
                message_id,
                close
            )

    def _resolve(
        self,
        recipient_id,
        operator,
        reason,
        message_id,
        close
    ):

        conn = get_connection()

        try:

            conn.execute("PRAGMA foreign_keys = ON")
            conn.execute("BEGIN IMMEDIATE")

            row = conn.execute("""
                SELECT
                    r.*,
                    ca.template_name,
                    ca.status AS campaign_status

                FROM campaign_recipients r

                JOIN campaigns ca
                    ON ca.id = r.campaign_id

                WHERE r.id = ?

            """, (recipient_id,)).fetchone()

            if not row:

                raise MensageriaError(
                    "Destinatario nao encontrado."
                )

            recipient = dict(row)

            if recipient["status"] != "uncertain":

                raise MensageriaError(
                    "Destinatario nao esta uncertain."
                )

            if recipient["campaign_status"] != "paused":

                raise MensageriaError(
                    "A campanha precisa estar pausada."
                )

            if recipient["message_id"] is not None:

                raise MensageriaError(
                    "Destinatario ja possui mensagem."
                )

            timestamp = self.now()

            if close:

                new_status = "skipped"

                conn.execute("""
                    UPDATE campaign_recipients

                    SET
                        status = 'skipped',
                        next_attempt_at = NULL,
                        error_code = 'uncertain_closed',
                        error_message = ?,
                        updated_at = ?

                    WHERE id = ?

                """, (
                    "Resultado desconhecido. "
                    "Encerrado sem reenvio.",
                    timestamp,
                    recipient_id
                ))

                FinancialReservationService.settle(
                    conn=conn,
                    recipient_id=recipient_id,
                    recipient_status="uncertain",
                    notes=(
                        "Ocorrencia encerrada sem reenvio. "
                        "Custo pendente de reconciliacao."
                    )
                )

                action = "close_without_retry"

                details = {
                    "outcome": "unknown",
                    "retry_authorized": False
                }

            else:

                message = conn.execute("""
                    SELECT *
                    FROM messages
                    WHERE id = ?
                      AND direction = 'outbound'

                """, (message_id,)).fetchone()

                if not message:

                    raise MensageriaError(
                        "Mensagem de saida nao encontrada."
                    )

                if (
                    message["contact_id"]
                    != recipient["contact_id"]
                ):

                    raise MensageriaError(
                        "Mensagem pertence a outro contato."
                    )

                if (
                    message["template_name"]
                    != recipient["template_name"]
                ):

                    raise MensageriaError(
                        "Template da mensagem divergente."
                    )

                if message["status"] not in (
                    CampaignStatusService.VALID_STATUSES
                ):

                    raise MensageriaError(
                        "Status da mensagem invalido."
                    )

                valid_time = conn.execute("""
                    SELECT
                        julianday(?)
                        >= julianday(?)
                        AS valid_time

                """, (
                    message["created_at"],
                    recipient["last_attempt_at"]
                )).fetchone()["valid_time"]

                if not valid_time:

                    raise MensageriaError(
                        "Mensagem anterior a tentativa "
                        "ou data invalida."
                    )

                linked = conn.execute("""
                    SELECT id
                    FROM campaign_recipients
                    WHERE message_id = ?

                """, (message_id,)).fetchone()

                if linked:

                    raise MensageriaError(
                        "Mensagem ja vinculada "
                        "a outro destinatario."
                    )

                new_status = message["status"]

                conn.execute("""
                    UPDATE campaign_recipients

                    SET
                        status = ?,
                        message_id = ?,
                        error_code = NULL,
                        error_message = NULL,
                        updated_at = ?

                    WHERE id = ?

                """, (
                    new_status,
                    message_id,
                    timestamp,
                    recipient_id
                ))

                CampaignStatusService.sync_message(
                    conn,
                    message_id
                )

                FinancialReservationService.settle(
                    conn=conn,
                    recipient_id=recipient_id,
                    recipient_status=new_status,
                    message_id=message_id,
                    notes=reason
                )

                action = "link_existing_message"

                details = {
                    "message_id": message_id,
                    "wamid": message["wamid"]
                }

            self.audit(
                conn=conn,
                recipient=recipient,
                action=action,
                new_status=new_status,
                operator=operator,
                reason=reason,
                details=details
            )

            conn.commit()

            return {
                "campaign_id": recipient["campaign_id"],
                "recipient_id": recipient_id,
                "status": new_status,
                "action": action,
                "campaign_status": "paused"
            }

        except Exception:

            conn.rollback()
            raise

        finally:

            conn.close()

    def history(self, campaign_id=None, limit=100):

        conn = get_connection()

        try:

            query = """
                SELECT *
                FROM dispatch_audit
                WHERE 1 = 1
            """

            parameters = []

            if campaign_id is not None:

                query += " AND campaign_id = ?"

                parameters.append(campaign_id)

            query += " ORDER BY id DESC LIMIT ?"

            parameters.append(max(1, limit))

            rows = conn.execute(
                query,
                parameters
            ).fetchall()

            return [dict(row) for row in rows]

        finally:

            conn.close()

