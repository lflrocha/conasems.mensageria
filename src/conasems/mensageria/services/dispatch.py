
import json

from ..storage import get_connection
from .collection_gate import assert_set_open
from ..exceptions import MensageriaError

from .identity import now
from .contact_delivery import DeliveryBlocked
from .retry_gate import retry_allowed, RetryBlocked, REASON
from .sender import Sender
from .recipients import RecipientService
from .template_variables import TemplateVariables
from .campaign_validation import CampaignValidationService
from .campaign_status import CampaignStatusService

from .financial_reservation import (
    FinancialReservationService,
    FinancialBlockError
)

from .campaign_control import CampaignControlService
from .messaging_quota import (MessagingQuotaService, QuotaBlockError, quota_check, reserve_campaign, quota_send_context)


class DispatchService:

    def __init__(self, sender=None):

        self.sender = sender or Sender()

    def next_recipient(self, campaign_id):

        conn = get_connection()

        try:

            row = conn.execute("""
                SELECT
                    r.id AS recipient_id,
                    r.campaign_id,
                    r.contact_id,
                    r.parameters,
                    r.attempts,
                    c.phone,
                    c.wa_id,
                    c.name,
                    c.opt_in,
                    ca.template_name,
                    ca.language,
                    ca.template_fingerprint

                FROM campaign_recipients r

                JOIN campaigns ca
                    ON ca.id = r.campaign_id

                JOIN contacts c
                    ON c.id = r.contact_id

                WHERE r.campaign_id = ?
                  AND r.status = 'queued'
                  AND r.attempts = 0
                  AND r.message_id IS NULL
                  AND ca.status IN (
                      'scheduled', 'running'
                  )
                  AND julianday(ca.scheduled_at)
                      <= julianday(?)
                  AND julianday(r.next_attempt_at)
                      <= julianday(?)

                ORDER BY r.id

                LIMIT 1

            """, (
                campaign_id,
                now(),
                now()
            )).fetchone()

            return dict(row) if row else None

        finally:

            conn.close()

    def claim(self, candidate, template):

        conn = get_connection()

        try:

            conn.execute("PRAGMA foreign_keys = ON")
            conn.execute("BEGIN IMMEDIATE")

            recipient_id = candidate["recipient_id"]

            row = conn.execute("""
                SELECT
                    r.id AS recipient_id,
                    r.campaign_id,
                    r.contact_id,
                    r.parameters,
                    r.status AS recipient_status,
                    r.attempts,
                    r.message_id,
                    r.next_attempt_at,

                    c.id,
                    c.phone,
                    c.wa_id,
                    c.name,
                    c.opt_in,

                    ca.status AS campaign_status,
                    ca.scheduled_at,
                    ca.template_name,
                    ca.language,
                    ca.template_fingerprint

                FROM campaign_recipients r

                JOIN contacts c
                    ON c.id = r.contact_id

                JOIN campaigns ca
                    ON ca.id = r.campaign_id

                WHERE r.id = ?
                  AND julianday(ca.scheduled_at)
                      <= julianday(?)
                  AND julianday(r.next_attempt_at)
                      <= julianday(?)

            """, (
                recipient_id,
                now(),
                now()
            )).fetchone()

            if not row:

                conn.rollback()
                return None

            recipient = dict(row)

            if (
                recipient["recipient_status"] != "queued"
                or recipient["attempts"] != 0
                or recipient["message_id"] is not None
                or recipient["campaign_status"] not in (
                    "scheduled",
                    "running"
                )
            ):

                conn.rollback()
                return None

            assert_set_open(conn, recipient["campaign_id"])

            # Nao processa outro destinatario enquanto
            # existir uma tentativa em andamento.

            processing = conn.execute("""
                SELECT id
                FROM campaign_recipients
                WHERE status = 'processing'
                LIMIT 1
            """).fetchone()

            if processing:

                raise MensageriaError(
                    "Existe um disparo em processamento. "
                    "Verifique a tentativa anterior."
                )

            fingerprint = (
                CampaignValidationService._fingerprint(
                    template
                )
            )

            if (
                template["status"] != "APPROVED"
                or template["name"]
                    != recipient["template_name"]
                or template["language"]
                    != recipient["language"]
                or fingerprint
                    != recipient["template_fingerprint"]
            ):

                raise MensageriaError(
                    "Template alterado ou nao aprovado."
                )

            eligible, reason = (
                RecipientService.eligibility(
                    conn,
                    recipient
                )
            )

            if eligible and not retry_allowed(conn,recipient_id,fingerprint):
                eligible,reason=False,REASON

            timestamp = now()

            if not eligible:

                conn.execute("""
                    UPDATE campaign_recipients
                    SET
                        status = 'skipped',
                        error_code = ?,
                        error_message = ?,
                        updated_at = ?
                    WHERE id = ?
                """, (
                    reason,
                    "Destinatario nao elegivel.",
                    timestamp,
                    recipient_id
                ))

                conn.commit()

                return {
                    "recipient_id": recipient_id,
                    "campaign_id": recipient["campaign_id"],
                    "status": "skipped",
                    "reason": reason
                }

            variables = TemplateVariables(template)

            parameters = json.loads(
                recipient["parameters"]
            )

            if not isinstance(parameters, list):

                raise MensageriaError(
                    "Parametros invalidos."
                )

            variables.validate(parameters)

            quota = MessagingQuotaService()
            try:
                quota_check(conn, quota)
            except QuotaBlockError as exc:
                conn.rollback()
                return {"recipient_id": recipient_id, "campaign_id": recipient["campaign_id"],
                        "status": "quota_wait", "reason": str(exc)}


            try:

                reservation = (
                    FinancialReservationService.reserve(
                        conn,
                        recipient,
                        template
                    )
                )

            except FinancialBlockError as exc:

                campaign = RecipientService._get_campaign(
                    conn,
                    recipient["campaign_id"]
                )

                conn.execute("""
                    UPDATE campaigns
                    SET
                        status = 'paused',
                        updated_at = ?
                    WHERE id = ?
                      AND status IN (
                          'scheduled',
                          'running'
                      )
                """, (
                    now(),
                    recipient["campaign_id"]
                ))

                CampaignControlService._audit(
                    conn=conn,
                    campaign=campaign,
                    action="financial_block",
                    new_status="paused",
                    operator="system",
                    reason=str(exc),
                    details={
                        "recipient_id": recipient_id,
                        "category": template["category"]
                    }
                )

                conn.commit()

                return {
                    "recipient_id": recipient_id,
                    "campaign_id": recipient["campaign_id"],
                    "status": "financial_block",
                    "reason": str(exc)
                }



            try:
                reserve_campaign(conn, quota, recipient)
            except QuotaBlockError as exc:
                conn.rollback()
                return {"recipient_id": recipient_id, "campaign_id": recipient["campaign_id"],
                        "status": "quota_wait", "reason": str(exc)}

            cursor = conn.execute("""
                UPDATE campaign_recipients
                SET
                    status = 'processing',
                    attempts = attempts + 1,
                    last_attempt_at = ?,
                    next_attempt_at = NULL,
                    updated_at = ?
                WHERE id = ?
                  AND status = 'queued'
                  AND attempts = 0
            """, (
                timestamp,
                timestamp,
                recipient_id
            ))

            if cursor.rowcount != 1:

                conn.rollback()
                return None

            conn.execute("""
                UPDATE campaigns
                SET
                    status = 'running',
                    started_at = COALESCE(
                        started_at, ?
                    ),
                    updated_at = ?
                WHERE id = ?
                  AND status IN (
                      'scheduled',
                      'running'
                  )
            """, (
                timestamp,
                timestamp,
                recipient["campaign_id"]
            ))

            conn.commit()

            recipient["parameters"] = parameters
            recipient["financial_reservation"] = reservation
            recipient["status"] = "processing"

            return recipient

        except Exception:

            conn.rollback()
            raise

        finally:

            conn.close()

    def preflight(self, recipient):

        conn = get_connection()

        try:

            row = conn.execute("""
                SELECT
                    c.*,
                    r.status AS recipient_status,
                    ca.status AS campaign_status

                FROM campaign_recipients r

                JOIN contacts c
                    ON c.id = r.contact_id

                JOIN campaigns ca
                    ON ca.id = r.campaign_id

                WHERE r.id = ?
            """, (
                recipient["recipient_id"],
            )).fetchone()

            if not row:

                return False, "recipient_not_found"

            contact = dict(row)

            if contact["recipient_status"] != "processing":

                return False, "invalid_recipient_status"

            if contact["campaign_status"] != "running":

                return False, "campaign_not_running"

            if contact["phone"] != recipient["phone"]:

                return False, "phone_changed"

            eligible, reason = (
                RecipientService.eligibility(
                    conn,
                    contact
                )
            )

            if not eligible:

                return False, reason
            if not retry_allowed(conn,recipient["recipient_id"]):
                return False, REASON

            return (
                FinancialReservationService
                .validate_reservation(
                    conn,
                    recipient["recipient_id"]
                )
            )

        finally:

            conn.close()

    def finish(
        self,
        recipient_id,
        status,
        wamid=None,
        error_code=None,
        error_message=None
    ):

        conn = get_connection()

        try:

            conn.execute("PRAGMA foreign_keys = ON")
            conn.execute("BEGIN IMMEDIATE")

            message_id = None

            if wamid:

                message = conn.execute("""
                    SELECT id, status
                    FROM messages
                    WHERE wamid = ?
                """, (wamid,)).fetchone()

                if not message:

                    raise MensageriaError(
                        "Mensagem aceita pela Meta, "
                        "mas nao localizada no banco."
                    )

                message_id = message["id"]

                if message["status"] in (
                    "accepted",
                    "sent",
                    "delivered",
                    "read",
                    "failed"
                ):

                    status = message["status"]

            cursor = conn.execute("""
                UPDATE campaign_recipients
                SET
                    status = ?,
                    message_id = ?,
                    error_code = ?,
                    error_message = ?,
                    updated_at = ?
                WHERE id = ?
                  AND status = 'processing'

            """, (
                status,
                message_id,
                error_code,
                error_message,
                now(),
                recipient_id
            ))

            if cursor.rowcount != 1:

                raise MensageriaError(
                    "Destinatario fora do estado processing."
                )



            financial = (
                FinancialReservationService.settle(
                    conn=conn,
                    recipient_id=recipient_id,
                    recipient_status=status,
                    message_id=message_id,
                    notes=error_message,
                    required=True
                )
            )

            if message_id is not None:

                CampaignStatusService.sync_message(
                    conn,
                    message_id
                )

            conn.commit()

            return {
                "recipient_id": recipient_id,
                "status": status,
                "message_id": message_id,
                "wamid": wamid,
                "error_code": error_code,
                "financial": financial,
            }

        except Exception:

            conn.rollback()
            raise

        finally:

            conn.close()

    def update_campaign(self, campaign_id):

        conn = get_connection()

        try:

            conn.execute("BEGIN IMMEDIATE")

            pending = conn.execute("""
                SELECT COUNT(*)
                FROM campaign_recipients
                WHERE campaign_id = ?
                  AND status IN (
                      'pending',
                      'queued',
                      'processing'
                  )
            """, (campaign_id,)).fetchone()[0]

            uncertain = conn.execute("""
                SELECT COUNT(*)
                FROM campaign_recipients
                WHERE campaign_id = ?
                  AND status = 'uncertain'
            """, (campaign_id,)).fetchone()[0]

            timestamp = now()

            if uncertain:

                conn.execute("""
                    UPDATE campaigns
                    SET
                        status = 'paused',
                        updated_at = ?
                    WHERE id = ?
                      AND status = 'running'
                """, (
                    timestamp,
                    campaign_id
                ))

            elif pending == 0:

                conn.execute("""
                    UPDATE campaigns
                    SET
                        status = 'completed',
                        finished_at = ?,
                        updated_at = ?
                    WHERE id = ?
                      AND status IN (
                          'running',
                          'scheduled'
                      )
                """, (
                    timestamp,
                    timestamp,
                    campaign_id
                ))

            conn.commit()

        except Exception:

            conn.rollback()
            raise

        finally:

            conn.close()

    def dispatch_one(self, campaign_id):

        candidate = self.next_recipient(
            campaign_id
        )

        if not candidate:

            return None

        validator = CampaignValidationService()

        template = validator._get_live_template(
            campaign_id
        )

        recipient = self.claim(
            candidate,
            template
        )

        if not recipient:

            return None


        recipient_id = recipient["recipient_id"]

        if recipient["status"] in ("financial_block", "quota_wait"):

            return recipient

        if recipient["status"] == "skipped":

            self.update_campaign(campaign_id)

            return recipient

        eligible, reason = self.preflight(
            recipient
        )

        if not eligible:

            result = self.finish(
                recipient_id=recipient_id,
                status="skipped",
                error_code=reason,
                error_message="Envio bloqueado."
            )

            self.update_campaign(campaign_id)

            return result

        try:

            with quota_send_context(recipient):
                response = self.sender.send_template(
                    phone=recipient["phone"],
                    template_name=recipient["template_name"],
                    parameters=recipient["parameters"],
                    language=recipient["language"]
                )

        except (DeliveryBlocked,RetryBlocked) as exc:
            # Rejeitado antes de iniciar a requisição HTTP.
            result = self.finish(recipient_id=recipient_id, status="skipped",
                                 error_code=exc.reason, error_message=str(exc))
            self.update_campaign(campaign_id)
            return result

        except Exception as exc:

            result = self.finish(
                recipient_id=recipient_id,
                status="uncertain",
                error_code=type(exc).__name__,
                error_message=(
                    "Resultado incerto. "
                    "Necessaria analise administrativa."
                )
            )

            self.update_campaign(campaign_id)

            return result

        # Se a gravacao falhar depois da resposta da Meta,
        # preserva processing e a reserva financeira.
        #
        # A recuperacao administrativa tratara o caso.
        # Nunca executa um segundo envio.

        result = self.finish(
            recipient_id=recipient_id,
            status="accepted",
            wamid=response["wamid"]
        )

        if response.get("identity_conflict"):

            conn = get_connection()

            try:

                conn.execute("""
                    UPDATE campaigns
                    SET
                        status = 'paused',
                        updated_at = ?
                    WHERE id = ?
                      AND status = 'running'
                """, (
                    now(),
                    campaign_id
                ))

                conn.commit()

            finally:

                conn.close()

            result["identity_conflict"] = True

        self.update_campaign(campaign_id)

        return result


