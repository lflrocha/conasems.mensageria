
import json
import hashlib

from ..storage import get_connection
from ..exceptions import MensageriaError
from ..templates import Templates

from .identity import now
from .recipients import RecipientService
from .campaign_collection_creation import collection_for_set, cross_set_duplicate
from .retry_gate import is_retry_set, retry_allowed, REASON
from .template_variables import TemplateVariables
from .approval_finance import assert_finance, audit_transition


class CampaignValidationService:

    @staticmethod
    def _fingerprint(template):

        data = {
            "name": template["name"],
            "language": template["language"],
            "category": template["category"],
            "components": template["components"]
        }

        serialized = json.dumps(
            data,
            sort_keys=True,
            ensure_ascii=False
        )

        return hashlib.sha256(
            serialized.encode("utf-8")
        ).hexdigest()

    def _get_live_template(self, campaign_id):

        conn = get_connection()

        try:

            campaign = RecipientService._get_campaign(
                conn,
                campaign_id
            )

        finally:

            conn.close()

        template = Templates().get(
            campaign["template_name"],
            campaign["language"]
        )

        if not template:

            raise MensageriaError(
                "Template nao encontrado na Meta."
            )

        return template

    def _validate(self, conn, campaign_id, template):

        campaign = RecipientService._get_campaign(
            conn,
            campaign_id
        )

        result = {
            "campaign_id": campaign_id,
            "campaign_name": campaign["name"],
            "campaign_status": campaign["status"],
            "template": template["name"],
            "template_status": template["status"],
            "template_category": template["category"],
            "total": 0,
            "eligible": 0,
            "ineligible": 0,
            "reasons": {},
            "errors": [],
            "warnings": [],
            "valid": False
        }

        retry_set=is_retry_set(conn,campaign_id)
        collection = collection_for_set(conn, campaign_id)
        if collection:
            if (campaign["template_name"], campaign["language"]) != (
                collection["template_name"], collection["language"]
            ):
                result["errors"].append("Template divergente da campanha consolidada.")
            duplicated = conn.execute("""
                SELECT COUNT(*) FROM campaign_recipients r
                WHERE r.campaign_id=? AND EXISTS (
                    SELECT 1 FROM campaign_collection_sets s
                    JOIN campaign_recipients other ON other.campaign_id=s.campaign_id
                    WHERE s.collection_id=? AND s.campaign_id<>r.campaign_id
                      AND other.contact_id=r.contact_id
                )
            """, (campaign_id, collection["id"])).fetchone()[0]
            if duplicated and not retry_set:
                result["errors"].append(
                    f"{duplicated} contatos também presentes em outros conjuntos da campanha."
                )

        if campaign["status"] != "draft":

            result["errors"].append(
                "A campanha precisa estar em rascunho."
            )

        if (
            template["name"] != campaign["template_name"]
            or template["language"] != campaign["language"]
        ):

            result["errors"].append(
                "Template diferente do configurado."
            )

        if template["status"] != "APPROVED":

            result["errors"].append(
                "Template nao aprovado pela Meta."
            )

        if template["category"] not in (
            "UTILITY",
            "MARKETING",
            "AUTHENTICATION"
        ):

            result["errors"].append(
                "Categoria do template desconhecida."
            )

        if template["category"] != "UTILITY":

            result["warnings"].append(
                "Template nao classificado como UTILITY."
            )

        try:

            variables = TemplateVariables(template)

        except MensageriaError as exc:

            result["errors"].append(str(exc))

            return result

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
        """, (campaign_id,))

        for row in rows:

            recipient = dict(row)

            result["total"] += 1

            reason = None

            if (
                recipient["recipient_status"] != "pending"
                or recipient["attempts"] != 0
                or recipient["message_id"] is not None
            ):

                reason = "invalid_recipient_status"

            elif retry_set and not retry_allowed(conn,recipient["recipient_id"],self._fingerprint(template)):

                reason = REASON

            else:

                eligible, reason = (
                    RecipientService.eligibility(
                        conn,
                        recipient
                    )
                )

                if eligible:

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

                        reason = "invalid_parameters"

            if reason:

                result["ineligible"] += 1

                result["reasons"][reason] = (
                    result["reasons"].get(reason, 0) + 1
                )

            else:

                result["eligible"] += 1

        if not result["total"]:

            result["errors"].append(
                "Campanha sem destinatarios."
            )

        elif not result["eligible"]:

            result["errors"].append(
                "Nenhum destinatario elegivel."
            )

        if result["ineligible"]:

            result["warnings"].append(
                "Existem destinatarios nao elegiveis."
            )

        result["valid"] = not bool(result["errors"])

        result["template_fingerprint"] = (
            self._fingerprint(template)
        )

        return result

    def validate(self, campaign_id):

        template = self._get_live_template(campaign_id)

        conn = get_connection()

        try:

            conn.execute("BEGIN")

            return self._validate(
                conn,
                campaign_id,
                template
            )

        finally:

            conn.rollback()
            conn.close()

    def prepare(
        self,
        campaign_id,
        allow_partial=False,
        operator=None,
        reason=None,
        reference_date=None
    ):

        template = self._get_live_template(campaign_id)

        conn = get_connection()

        try:

            conn.execute("PRAGMA foreign_keys = ON")
            conn.execute("BEGIN IMMEDIATE")

            result = self._validate(
                conn,
                campaign_id,
                template
            )

            if not result["valid"]:

                raise MensageriaError(
                    "Campanha invalida: "
                    + "; ".join(result["errors"])
                )

            if (
                result["ineligible"]
                and not allow_partial
            ):

                raise MensageriaError(
                    "Existem destinatarios nao elegiveis. "
                    "Corrija os problemas ou autorize "
                    "explicitamente a preparacao parcial."
                )

            if operator is not None:
                if result["ineligible"]:
                    raise MensageriaError("Aprovacao parcial nao permitida.")
                from .finance import FinanceService
                campaign = RecipientService._get_campaign(conn, campaign_id)
                financial = assert_finance(conn, campaign, template,
                    reference_date or FinanceService.today(), "pending")
                audit_transition(conn, campaign, "approve", "ready", operator, reason, financial)

            timestamp = now()

            conn.execute("""
                UPDATE campaigns
                SET
                    status = 'ready',
                    validated_at = ?,
                    template_fingerprint = ?,
                    validation_report = ?,
                    updated_at = ?
                WHERE id = ?
                  AND status = 'draft'
            """, (
                timestamp,
                result["template_fingerprint"],
                json.dumps(
                    result,
                    ensure_ascii=False
                ),
                timestamp,
                campaign_id
            ))

            conn.commit()

            result["campaign_status"] = "ready"
            result["validated_at"] = timestamp

            return result

        except Exception:

            conn.rollback()
            raise

        finally:

            conn.close()

    def reopen(self, campaign_id, operator=None, reason=None):

        conn = get_connection()

        try:

            conn.execute("BEGIN IMMEDIATE")

            campaign = RecipientService._get_campaign(
                conn,
                campaign_id
            )

            if campaign["status"] != "ready":

                raise MensageriaError(
                    "Somente campanhas ready "
                    "podem retornar ao rascunho."
                )

            started = conn.execute("""
                SELECT id
                FROM campaign_recipients
                WHERE campaign_id = ?
                  AND (
                      status != 'pending'
                      OR attempts > 0
                      OR message_id IS NOT NULL
                  )
                LIMIT 1
            """, (campaign_id,)).fetchone()

            if started:

                raise MensageriaError(
                    "Campanha ja possui processamento."
                )

            conn.execute("""
                UPDATE campaigns
                SET
                    status = 'draft',
                    validated_at = NULL,
                    template_fingerprint = NULL,
                    validation_report = NULL,
                    updated_at = ?
                WHERE id = ?
            """, (
                now(),
                campaign_id
            ))

            if operator is not None:
                audit_transition(conn, campaign, "reopen", "draft", operator, reason)

            conn.commit()

            return {
                "campaign_id": campaign_id,
                "status": "draft"
            }

        except Exception:

            conn.rollback()
            raise

        finally:

            conn.close()

