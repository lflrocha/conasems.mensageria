
import json

from ..storage import get_connection
from ..exceptions import MensageriaError

from .identity import now
from .dispatch_lock import dispatch_lock
from .recipients import RecipientService
from .template_variables import TemplateVariables
from .campaign_validation import CampaignValidationService
from .approval_finance import assert_finance, schedule_date


class CampaignControlService:

    @staticmethod
    def _validate_operator(operator, reason):

        if not operator or not operator.strip():

            raise MensageriaError(
                "Operador obrigatorio."
            )

        if not reason or not reason.strip():

            raise MensageriaError(
                "Justificativa obrigatoria."
            )

    @staticmethod
    def _count(conn, campaign_id, statuses):

        placeholders = ",".join(
            "?" for _ in statuses
        )

        row = conn.execute(
            f"""
            SELECT COUNT(*) AS total
            FROM campaign_recipients
            WHERE campaign_id = ?
              AND status IN ({placeholders})
            """,
            (campaign_id, *statuses)
        ).fetchone()

        return row["total"]

    @staticmethod
    def _audit(
        conn,
        campaign,
        action,
        new_status,
        operator,
        reason,
        details=None
    ):

        conn.execute("""
            INSERT INTO campaign_audit (
                campaign_id,
                action,
                previous_status,
                new_status,
                operator,
                reason,
                details,
                created_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)

        """, (
            campaign["id"],
            action,
            campaign["status"],
            new_status,
            operator,
            reason,
            json.dumps(
                details or {},
                ensure_ascii=False
            ),
            now()
        ))

    @staticmethod
    def _assert_no_processing(conn, campaign_id):

        processing = CampaignControlService._count(
            conn,
            campaign_id,
            ("processing",)
        )

        if processing:

            raise MensageriaError(
                "Existem disparos em processamento. "
                "Execute a recuperacao antes de continuar."
            )

    @staticmethod
    def _live_template(campaign_id):

        return CampaignValidationService()._get_live_template(
            campaign_id
        )

    def _validate_resume(
        self,
        conn,
        campaign,
        template,
        allow_skip=False
    ):

        if template["status"] != "APPROVED":

            raise MensageriaError(
                "Template nao aprovado pela Meta."
            )

        if (
            template["name"] != campaign["template_name"]
            or template["language"] != campaign["language"]
        ):

            raise MensageriaError(
                "Template diferente do configurado."
            )

        fingerprint = (
            CampaignValidationService._fingerprint(
                template
            )
        )

        if fingerprint != campaign["template_fingerprint"]:

            raise MensageriaError(
                "Template alterado desde a validacao. "
                "A retomada foi bloqueada."
            )

        variables = TemplateVariables(template)

        rows = conn.execute("""
            SELECT
                r.id AS recipient_id,
                r.parameters,
                r.attempts,
                r.message_id,
                r.next_attempt_at,
                c.id,
                c.phone,
                c.opt_in

            FROM campaign_recipients r

            JOIN contacts c
                ON c.id = r.contact_id

            WHERE r.campaign_id = ?
              AND r.status = 'queued'

            ORDER BY r.id

        """, (campaign["id"],)).fetchall()

        if not rows:

            raise MensageriaError(
                "Nenhum destinatario na fila. "
                "Utilize a operacao finalizar."
            )

        blocked = []

        for row in rows:

            recipient = dict(row)

            if (
                recipient["attempts"] != 0
                or recipient["message_id"] is not None
                or not recipient["next_attempt_at"]
            ):

                raise MensageriaError(
                    "Destinatario com estado inconsistente."
                )

            eligible, reason = (
                RecipientService.eligibility(
                    conn,
                    recipient
                )
            )

            if not eligible:

                blocked.append({
                    "recipient_id": recipient["recipient_id"],
                    "reason": reason
                })

                continue

            try:

                parameters = json.loads(
                    recipient["parameters"]
                )

                if not isinstance(parameters, list):

                    raise ValueError(
                        "Parametros invalidos."
                    )

                variables.validate(parameters)

            except (
                ValueError,
                TypeError,
                MensageriaError
            ) as exc:

                raise MensageriaError(
                    "Parametros invalidos no destinatario "
                    f"{recipient['recipient_id']}."
                ) from exc

        if blocked and not allow_skip:

            raise MensageriaError(
                f"{len(blocked)} destinatarios "
                "nao elegiveis. "
                "Utilize --ignorar-inelegiveis "
                "para autorizar sua exclusao dos disparos."
            )

        if len(blocked) == len(rows):

            raise MensageriaError(
                "Nenhum destinatario elegivel "
                "para retomada."
            )

        for recipient in blocked:

            conn.execute("""
                UPDATE campaign_recipients
                SET
                    status = 'skipped',
                    next_attempt_at = NULL,
                    error_code = ?,
                    error_message = ?,
                    updated_at = ?
                WHERE id = ?
                  AND status = 'queued'
                  AND attempts = 0
                  AND message_id IS NULL

            """, (
                recipient["reason"],
                "Bloqueado na retomada da campanha.",
                now(),
                recipient["recipient_id"]
            ))

        return {
            "eligible": len(rows) - len(blocked),
            "skipped": len(blocked),
            "blocked": blocked
        }

    def execute(
        self,
        campaign_id,
        action,
        operator,
        reason,
        allow_skip=False,
        require_finance=False
    ):

        self._validate_operator(
            operator,
            reason
        )

        if action not in (
            "pause",
            "resume",
            "cancel",
            "finish"
        ):

            raise MensageriaError(
                "Operacao invalida."
            )

        with dispatch_lock():

            template = None

            if action == "resume":

                template = self._live_template(
                    campaign_id
                )

            return self._execute(
                campaign_id,
                action,
                operator,
                reason,
                template,
                allow_skip,
                require_finance
            )

    def _execute(
        self,
        campaign_id,
        action,
        operator,
        reason,
        template,
        allow_skip,
        require_finance=False
    ):

        conn = get_connection()

        try:

            conn.execute("PRAGMA foreign_keys = ON")
            conn.execute("BEGIN IMMEDIATE")

            campaign = RecipientService._get_campaign(
                conn,
                campaign_id
            )

            current = campaign["status"]

            self._assert_no_processing(
                conn,
                campaign_id
            )

            uncertain = self._count(
                conn,
                campaign_id,
                ("uncertain",)
            )

            details = {}
            timestamp = now()

            # PAUSAR

            if action == "pause":

                if current not in (
                    "scheduled",
                    "running"
                ):

                    raise MensageriaError(
                        "Campanha nao pode ser pausada."
                    )

                new_status = "paused"

                details["queued"] = self._count(
                    conn,
                    campaign_id,
                    ("queued",)
                )

            # RETOMAR

            elif action == "resume":

                if current != "paused":

                    raise MensageriaError(
                        "Somente campanhas pausadas "
                        "podem ser retomadas."
                    )

                if uncertain:

                    raise MensageriaError(
                        "Existem resultados incertos "
                        "pendentes de resolucao."
                    )

                pending = self._count(
                    conn,
                    campaign_id,
                    ("pending",)
                )

                if pending:

                    raise MensageriaError(
                        "Campanha possui destinatarios "
                        "fora da fila."
                    )

                if not campaign["scheduled_at"]:

                    raise MensageriaError(
                        "Agendamento inexistente."
                    )

                details = self._validate_resume(
                    conn,
                    campaign,
                    template,
                    allow_skip
                )

                if require_finance:
                    details["financial"] = assert_finance(conn, campaign, template,
                        schedule_date(campaign["scheduled_at"]), "queued")

                new_status = (
                    "running"
                    if campaign["started_at"]
                    else "scheduled"
                )

            # CANCELAR

            elif action == "cancel":

                if current not in (
                    "draft",
                    "ready",
                    "scheduled",
                    "running",
                    "paused"
                ):

                    raise MensageriaError(
                        "Campanha nao pode ser cancelada."
                    )

                if uncertain:

                    raise MensageriaError(
                        "Resolva os resultados incertos "
                        "antes de cancelar."
                    )

                inconsistent = conn.execute("""
                    SELECT id
                    FROM campaign_recipients
                    WHERE campaign_id = ?
                      AND status IN ('pending', 'queued')
                      AND (
                          attempts != 0
                          OR message_id IS NOT NULL
                      )
                    LIMIT 1

                """, (campaign_id,)).fetchone()

                if inconsistent:

                    raise MensageriaError(
                        "Destinatario com estado inconsistente."
                    )

                cursor = conn.execute("""
                    UPDATE campaign_recipients
                    SET
                        status = 'cancelled',
                        next_attempt_at = NULL,
                        updated_at = ?
                    WHERE campaign_id = ?
                      AND status IN (
                          'pending',
                          'queued'
                      )
                      AND attempts = 0
                      AND message_id IS NULL

                """, (
                    timestamp,
                    campaign_id
                ))

                details["cancelled_recipients"] = (
                    cursor.rowcount
                )

                new_status = "cancelled"

            # FINALIZAR

            else:

                if current not in (
                    "paused",
                    "running",
                    "scheduled"
                ):

                    raise MensageriaError(
                        "Campanha nao pode ser finalizada."
                    )

                remaining = self._count(
                    conn,
                    campaign_id,
                    (
                        "pending",
                        "queued",
                        "processing",
                        "uncertain"
                    )
                )

                if remaining:

                    raise MensageriaError(
                        f"Existem {remaining} destinatarios "
                        "pendentes de processamento "
                        "ou resolucao."
                    )

                new_status = "completed"

            finished_at = (
                timestamp
                if new_status in (
                    "completed",
                    "cancelled"
                )
                else None
            )

            conn.execute("""
                UPDATE campaigns
                SET
                    status = ?,
                    finished_at = ?,
                    updated_at = ?
                WHERE id = ?

            """, (
                new_status,
                finished_at,
                timestamp,
                campaign_id
            ))

            self._audit(
                conn,
                campaign,
                action,
                new_status,
                operator,
                reason,
                details
            )

            conn.commit()

            return {
                "campaign_id": campaign_id,
                "action": action,
                "previous_status": current,
                "status": new_status,
                "operator": operator,
                "details": details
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
                FROM campaign_audit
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

            results = []

            for row in rows:

                item = dict(row)

                item["details"] = json.loads(
                    item["details"] or "{}"
                )

                results.append(item)

            return results

        finally:

            conn.close()

