
import json

from datetime import datetime, timezone

from ..storage import get_connection
from ..exceptions import MensageriaError

from .identity import now
from .recipients import RecipientService
from .template_variables import TemplateVariables
from .campaign_validation import CampaignValidationService
from .approval_finance import assert_finance, audit_transition, schedule_date
from .collection_gate import assert_set_open
from .retry_gate import retry_allowed, REASON


class QueueService:

    def enqueue(
        self,
        campaign_id,
        scheduled_at=None,
        max_recipients=None,
        operator=None,
        reason=None
    ):

        # Consulta a configuracao atual diretamente na Meta.

        validator = CampaignValidationService()

        template = validator._get_live_template(
            campaign_id
        )

        if template["status"] != "APPROVED":

            raise MensageriaError(
                "Template nao aprovado pela Meta."
            )

        variables = TemplateVariables(template)

        fingerprint = validator._fingerprint(
            template
        )

        # Normaliza o agendamento para UTC.

        if scheduled_at is None:

            scheduled_at = now()

        else:

            try:

                scheduled = datetime.fromisoformat(
                    scheduled_at.replace("Z", "+00:00")
                )

                if scheduled.tzinfo is None:

                    raise ValueError(
                        "Fuso horario obrigatorio."
                    )

                scheduled_at = scheduled.astimezone(
                    timezone.utc
                ).isoformat()

            except ValueError as exc:

                raise MensageriaError(
                    "Data invalida. Utilize ISO 8601 "
                    "com fuso horario."
                ) from exc

        conn = get_connection()

        try:

            conn.execute("PRAGMA foreign_keys = ON")
            conn.execute("BEGIN IMMEDIATE")

            campaign = RecipientService._get_campaign(
                conn,
                campaign_id
            )

            assert_set_open(conn, campaign_id)

            if campaign["status"] != "ready":

                raise MensageriaError(
                    "Somente campanhas ready podem "
                    "ser colocadas na fila."
                )

            if (
                campaign["template_fingerprint"]
                != fingerprint
            ):

                raise MensageriaError(
                    "Template alterado desde a validacao. "
                    "Reabra e valide novamente a campanha."
                )

            report = json.loads(
                campaign["validation_report"] or "{}"
            )

            if not report.get("valid"):

                raise MensageriaError(
                    "Campanha sem validacao valida."
                )

            # Nesta primeira versao, nao permitimos
            # campanhas parcialmente aprovadas.

            if report.get("ineligible", 0):

                raise MensageriaError(
                    "Campanhas com validacao parcial "
                    "ainda nao suportadas pela fila."
                )

            rows = conn.execute("""
                SELECT
                    r.id AS recipient_id,
                    r.status AS recipient_status,
                    r.parameters,
                    r.attempts,
                    r.message_id,
                    c.id,
                    c.name,
                    c.phone,
                    c.wa_id,
                    c.opt_in

                FROM campaign_recipients r

                JOIN contacts c
                    ON c.id = r.contact_id

                WHERE r.campaign_id = ?

                ORDER BY r.id

            """, (campaign_id,)).fetchall()

            if not rows:

                raise MensageriaError(
                    "Campanha sem destinatarios."
                )

            if len(rows) != report.get("total"):

                raise MensageriaError(
                    "Destinatarios alterados desde "
                    "a validacao."
                )

            if (
                max_recipients is not None
                and len(rows) > max_recipients
            ):

                raise MensageriaError(
                    f"Campanha possui {len(rows)} "
                    f"destinatarios. "
                    f"Limite autorizado: {max_recipients}."
                )

            errors = []

            for row in rows:

                recipient = dict(row)

                recipient_id = recipient["recipient_id"]

                if (
                    recipient["recipient_status"]
                    != "pending"
                    or recipient["attempts"] != 0
                    or recipient["message_id"] is not None
                ):

                    errors.append({
                        "recipient_id": recipient_id,
                        "reason": "invalid_status"
                    })

                    continue

                eligible, eligibility_reason = (
                    RecipientService.eligibility(
                        conn,
                        recipient
                    )
                )

                if eligible and not retry_allowed(conn,recipient_id,fingerprint):
                    eligible, eligibility_reason = False, REASON

                if not eligible:

                    errors.append({
                        "recipient_id": recipient_id,
                        "reason": eligibility_reason
                    })

                    continue

                try:

                    parameters = json.loads(
                        recipient["parameters"]
                    )

                    if not isinstance(parameters, list):

                        raise MensageriaError(
                            "Parametros invalidos."
                        )

                    variables.validate(parameters)

                except (
                    ValueError,
                    TypeError,
                    MensageriaError
                ):

                    errors.append({
                        "recipient_id": recipient_id,
                        "reason": "invalid_parameters"
                    })

            if errors:

                raise MensageriaError(
                    f"{len(errors)} destinatarios "
                    "nao passaram na revalidacao. "
                    "Nenhuma mensagem foi enfileirada."
                )

            if operator is not None:
                financial = assert_finance(conn, campaign, template, schedule_date(scheduled_at), "pending")
                audit_transition(conn, campaign, "schedule", "scheduled", operator, reason,
                    {**financial, "scheduled_at": scheduled_at, "max_recipients": max_recipients})

            timestamp = now()

            cursor = conn.execute("""
                UPDATE campaign_recipients

                SET
                    status = 'queued',
                    next_attempt_at = ?,
                    updated_at = ?

                WHERE campaign_id = ?
                  AND status = 'pending'
                  AND attempts = 0
                  AND message_id IS NULL

            """, (
                scheduled_at,
                timestamp,
                campaign_id
            ))

            queued = cursor.rowcount

            if queued != len(rows):

                raise MensageriaError(
                    "Quantidade enfileirada inconsistente."
                )

            conn.execute("""
                UPDATE campaigns

                SET
                    status = 'scheduled',
                    scheduled_at = ?,
                    updated_at = ?

                WHERE id = ?
                  AND status = 'ready'

            """, (
                scheduled_at,
                timestamp,
                campaign_id
            ))

            conn.commit()

            return {
                "campaign_id": campaign_id,
                "status": "scheduled",
                "queued": queued,
                "scheduled_at": scheduled_at
            }

        except Exception:

            conn.rollback()
            raise

        finally:

            conn.close()

    def list(
        self,
        campaign_id=None,
        status=None,
        limit=100
    ):

        conn = get_connection()

        try:

            query = """
                SELECT
                    r.id,
                    r.campaign_id,
                    ca.name AS campaign_name,
                    ca.status AS campaign_status,
                    c.name,
                    c.phone,
                    r.status,
                    r.attempts,
                    r.next_attempt_at,
                    r.last_attempt_at

                FROM campaign_recipients r

                JOIN campaigns ca
                    ON ca.id = r.campaign_id

                JOIN contacts c
                    ON c.id = r.contact_id

                WHERE r.status != 'pending'
            """

            parameters = []

            if campaign_id is not None:

                query += " AND r.campaign_id = ?"
                parameters.append(campaign_id)

            if status:

                query += " AND r.status = ?"
                parameters.append(status)

            query += """
                ORDER BY
                    r.next_attempt_at,
                    r.id

                LIMIT ?
            """

            parameters.append(max(1, limit))

            rows = conn.execute(
                query,
                parameters
            ).fetchall()

            return [dict(row) for row in rows]

        finally:

            conn.close()

    def statistics(self):

        conn = get_connection()

        try:

            rows = conn.execute("""
                SELECT
                    status,
                    COUNT(*) AS total

                FROM campaign_recipients

                WHERE status != 'pending'

                GROUP BY status
            """).fetchall()

            result = {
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

    def dequeue(self, campaign_id, operator=None, reason=None):

        conn = get_connection()

        try:

            conn.execute("BEGIN IMMEDIATE")

            campaign = RecipientService._get_campaign(
                conn,
                campaign_id
            )

            if campaign["status"] != "scheduled":

                raise MensageriaError(
                    "Somente campanhas scheduled "
                    "podem ser retiradas da fila."
                )

            started = conn.execute("""
                SELECT id

                FROM campaign_recipients

                WHERE campaign_id = ?
                  AND (
                      status != 'queued'
                      OR attempts > 0
                      OR message_id IS NOT NULL
                  )

                LIMIT 1
            """, (campaign_id,)).fetchone()

            if started:

                raise MensageriaError(
                    "Campanha ja possui processamento."
                )

            timestamp = now()

            cursor = conn.execute("""
                UPDATE campaign_recipients

                SET
                    status = 'pending',
                    next_attempt_at = NULL,
                    updated_at = ?

                WHERE campaign_id = ?
                  AND status = 'queued'

            """, (
                timestamp,
                campaign_id
            ))

            removed = cursor.rowcount

            conn.execute("""
                UPDATE campaigns

                SET
                    status = 'ready',
                    scheduled_at = NULL,
                    updated_at = ?

                WHERE id = ?

            """, (
                timestamp,
                campaign_id
            ))

            if operator is not None:
                audit_transition(conn, campaign, "dequeue", "ready", operator, reason,
                    {"removed_from_queue": removed})

            conn.commit()

            return {
                "campaign_id": campaign_id,
                "status": "ready",
                "removed_from_queue": removed
            }

        except Exception:

            conn.rollback()
            raise

        finally:

            conn.close()

