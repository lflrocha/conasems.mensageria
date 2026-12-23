
import json

from ..storage import get_connection
from ..exceptions import MensageriaError

from .recipients import RecipientService
from .template_variables import TemplateVariables
from .admin_users import AdminUserService
from .identity import now


class AdminRecipientService:

    REASONS = {
        "without_consent": "Sem consentimento",
        "blocked_error": "Bloqueado por erro",
        "blocked_manual": "Bloqueado manualmente",
        "identity_conflict": "Conflito de identidade",
        "possible_duplicate": "Possível duplicidade",
        "missing_phone": "Telefone ausente",
        "invalid_phone": "Telefone inválido"
    }

    STATUSES = (
        "pending",
        "queued",
        "processing",
        "accepted",
        "sent",
        "delivered",
        "read",
        "failed",
        "skipped",
        "cancelled",
        "uncertain"
    )

    @staticmethod
    def _get(conn, campaign_id, recipient_id):

        row = conn.execute("""
            SELECT
                r.*,
                c.name,
                c.phone,
                c.wa_id,
                c.opt_in

            FROM campaign_recipients r

            JOIN contacts c
                ON c.id = r.contact_id

            WHERE r.campaign_id = ?
              AND r.id = ?

        """, (
            campaign_id,
            recipient_id
        )).fetchone()

        if row is None:

            raise MensageriaError(
                "Destinatario nao encontrado."
            )

        recipient = dict(row)

        recipient["parameters"] = json.loads(
            recipient["parameters"]
        )

        return recipient

    @staticmethod
    def _eligibility(conn, recipient):

        contact = {
            "id": recipient["contact_id"],
            "phone": recipient["phone"],
            "opt_in": recipient["opt_in"]
        }

        try:

            return RecipientService.eligibility(
                conn,
                contact
            )

        except MensageriaError:

            return False, "identity_conflict"

    @staticmethod
    def _editable(campaign, recipient):

        return (
            campaign["status"] == "draft"
            and recipient["status"] == "pending"
            and recipient["attempts"] == 0
            and recipient["message_id"] is None
        )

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

    def list(
        self,
        campaign_id,
        search="",
        status="",
        eligibility="",
        limit=25,
        offset=0
    ):

        search = search.strip().casefold()

        limit = max(1, min(int(limit), 100))
        offset = max(0, int(offset))

        conn = get_connection()

        try:

            conn.execute("BEGIN")

            campaign = RecipientService._get_campaign(
                conn,
                campaign_id
            )

            rows = conn.execute("""
                SELECT
                    r.*,
                    c.name,
                    c.phone,
                    c.wa_id,
                    c.opt_in

                FROM campaign_recipients r

                JOIN contacts c
                    ON c.id = r.contact_id

                WHERE r.campaign_id = ?

                ORDER BY r.id

            """, (campaign_id,))

            counters = {
                "total": 0,
                "eligible": 0,
                "without_consent": 0,
                "blocked_error": 0,
                "blocked_manual": 0,
                "identity_conflict": 0,
                "possible_duplicate": 0,
                "missing_phone": 0,
                "invalid_phone": 0
            }

            filtered_total = 0
            results = []

            for row in rows:

                recipient = dict(row)

                eligible, reason = self._eligibility(
                    conn,
                    recipient
                )

                recipient["eligible"] = eligible
                recipient["eligibility_reason"] = reason

                counters["total"] += 1

                if eligible:

                    counters["eligible"] += 1

                else:

                    counters[reason] += 1

                if search:

                    searchable = " ".join([
                        recipient["name"] or "",
                        recipient["phone"] or "",
                        recipient["wa_id"] or ""
                    ]).casefold()

                    if search not in searchable:
                        continue

                if status and recipient["status"] != status:
                    continue

                if eligibility == "eligible" and not eligible:
                    continue

                if eligibility == "ineligible" and eligible:
                    continue

                if eligibility in self.REASONS:

                    if reason != eligibility:
                        continue

                if (
                    filtered_total >= offset
                    and len(results) < limit
                ):

                    recipient["parameters"] = json.loads(
                        recipient["parameters"]
                    )

                    recipient["editable"] = self._editable(
                        campaign,
                        recipient
                    )

                    results.append(recipient)

                filtered_total += 1

            counters["other_impediments"] = (
                counters["total"]
                - counters["eligible"]
                - counters["without_consent"]
            )

            return {
                "campaign": campaign,
                "recipients": results,
                "counters": counters,
                "total": filtered_total
            }

        finally:

            conn.rollback()
            conn.close()

    def detail(self, campaign_id, recipient_id):

        conn = get_connection()

        try:

            conn.execute("BEGIN")

            campaign = RecipientService._get_campaign(
                conn,
                campaign_id
            )

            recipient = self._get(
                conn,
                campaign_id,
                recipient_id
            )

            eligible, reason = self._eligibility(
                conn,
                recipient
            )

            recipient["eligible"] = eligible
            recipient["eligibility_reason"] = reason

            recipient["editable"] = self._editable(
                campaign,
                recipient
            )

            template = None
            variables = None
            preview = None
            preview_error = None

            try:

                template = RecipientService._get_template(
                    conn,
                    campaign
                )

                variables = TemplateVariables(template)

                preview = variables.render(
                    recipient["parameters"]
                )

            except MensageriaError as exc:

                preview_error = str(exc)

            return {
                "campaign": campaign,
                "recipient": recipient,
                "template": template,
                "body": variables.body if variables else None,
                "positions": (
                    variables.positions
                    if variables else []
                ),
                "preview": preview,
                "preview_error": preview_error
            }

        finally:

            conn.rollback()
            conn.close()

    def update_parameters(
        self,
        campaign_id,
        recipient_id,
        parameters,
        actor
    ):

        conn = get_connection()

        try:

            conn.execute("PRAGMA foreign_keys = ON")
            conn.execute("BEGIN IMMEDIATE")

            campaign = RecipientService._get_campaign(
                conn,
                campaign_id,
                draft_only=True
            )

            from .retry_gate import is_retry_set
            if is_retry_set(conn,campaign_id):
                raise MensageriaError("Parâmetros de reprocessamento são preservados da tentativa original.")

            recipient = self._get(
                conn,
                campaign_id,
                recipient_id
            )

            if not self._editable(campaign, recipient):

                raise MensageriaError(
                    "Destinatario nao pode ser editado."
                )

            template = RecipientService._get_template(
                conn,
                campaign
            )

            if template["status"] != "APPROVED":

                raise MensageriaError(
                    "O template nao esta aprovado."
                )

            variables = TemplateVariables(template)

            variables.validate(parameters)

            parameters = [
                value.strip()
                for value in parameters
            ]

            if any(
                len(value) > 1000
                for value in parameters
            ):

                raise MensageriaError(
                    "Parametro excede 1000 caracteres."
                )

            if recipient["parameters"] == parameters:

                conn.rollback()

                return False

            timestamp = now()

            conn.execute("""
                UPDATE campaign_recipients

                SET parameters = ?,
                    updated_at = ?

                WHERE id = ?
                  AND campaign_id = ?

            """, (
                json.dumps(
                    parameters,
                    ensure_ascii=False
                ),
                timestamp,
                recipient_id,
                campaign_id
            ))

            conn.execute("""
                UPDATE campaigns

                SET updated_at = ?,
                    validated_at = NULL,
                    template_fingerprint = NULL,
                    validation_report = NULL

                WHERE id = ?

            """, (
                timestamp,
                campaign_id
            ))

            self._audit(
                conn,
                actor,
                "campaign.recipient_update",
                {
                    "campaign_id": campaign_id,
                    "recipient_id": recipient_id,
                    "contact_id": recipient["contact_id"],
                    "changed_positions": [
                        index + 1

                        for index, value in enumerate(parameters)

                        if (
                            index >= len(recipient["parameters"])
                            or recipient["parameters"][index] != value
                        )
                    ]
                }
            )

            conn.commit()

            return True

        except Exception:

            conn.rollback()
            raise

        finally:

            conn.close()

    def remove(
        self,
        campaign_id,
        recipient_id,
        actor
    ):

        conn = get_connection()

        try:

            conn.execute("PRAGMA foreign_keys = ON")
            conn.execute("BEGIN IMMEDIATE")

            campaign = RecipientService._get_campaign(
                conn,
                campaign_id,
                draft_only=True
            )

            recipient = self._get(
                conn,
                campaign_id,
                recipient_id
            )

            if not self._editable(campaign, recipient):

                raise MensageriaError(
                    "Destinatario nao pode ser removido."
                )

            cursor = conn.execute("""
                DELETE FROM campaign_recipients

                WHERE id = ?
                  AND campaign_id = ?
                  AND status = 'pending'
                  AND attempts = 0
                  AND message_id IS NULL

            """, (
                recipient_id,
                campaign_id
            ))

            if cursor.rowcount != 1:

                raise MensageriaError(
                    "Nao foi possivel remover o destinatario."
                )

            conn.execute("""
                UPDATE campaigns

                SET updated_at = ?,
                    validated_at = NULL,
                    template_fingerprint = NULL,
                    validation_report = NULL

                WHERE id = ?

            """, (
                now(),
                campaign_id
            ))

            self._audit(
                conn,
                actor,
                "campaign.recipient_remove",
                {
                    "campaign_id": campaign_id,
                    "recipient_id": recipient_id,
                    "contact_id": recipient["contact_id"]
                }
            )

            conn.commit()

            return True

        except Exception:

            conn.rollback()
            raise

        finally:

            conn.close()


    def remove_blocked(self, campaign_id, expected_count, actor):
        """Remoção coletiva somente de destinatários nunca tentados em rascunho."""
        conn=get_connection()
        try:
            conn.execute("PRAGMA foreign_keys=ON")
            conn.execute("BEGIN IMMEDIATE")
            RecipientService._get_campaign(conn,campaign_id,draft_only=True)
            rows=conn.execute("""SELECT r.id,r.contact_id FROM campaign_recipients r
                JOIN contact_delivery_health h ON h.contact_id=r.contact_id
                WHERE r.campaign_id=? AND r.status='pending' AND r.attempts=0
                  AND r.message_id IS NULL AND h.block_kind IS NOT NULL ORDER BY r.id""",
                (campaign_id,)).fetchall()
            if not rows or expected_count!=len(rows):
                raise MensageriaError("A quantidade de bloqueados mudou. Atualize a página e confira novamente.")
            conn.executemany("""DELETE FROM campaign_recipients WHERE id=? AND campaign_id=?
                AND status='pending' AND attempts=0 AND message_id IS NULL""",
                [(r["id"],campaign_id) for r in rows])
            conn.execute("""UPDATE campaigns SET updated_at=?,validated_at=NULL,
                template_fingerprint=NULL,validation_report=NULL WHERE id=?""",(now(),campaign_id))
            self._audit(conn,actor,"campaign.recipients_remove_blocked",{
                "campaign_id":campaign_id,"count":len(rows),
                "recipient_ids":[r["id"] for r in rows]})
            conn.commit()
            return len(rows)
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()
