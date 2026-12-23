
from flask import (
    request,
    render_template,
    abort
)

from ...exceptions import MensageriaError

from ...services.campaign_validation import (
    CampaignValidationService
)

from ...services.finance import FinanceService

from ...services.admin_recipients import (
    AdminRecipientService
)

from ..permissions import permission_required

from .campaigns import get_campaign


REPORT_LABELS = {
    "campaign_id": "ID da campanha",
    "total": "Total de destinatarios",
    "total_recipients": "Total de destinatarios",
    "eligible": "Destinatarios elegiveis",
    "eligible_recipients": "Destinatarios elegiveis",
    "ineligible": "Destinatarios inelegiveis",
    "invalid": "Registros invalidos",
    "invalid_parameters": "Parametros invalidos",
    "retry_source_invalid": "Origem do reprocessamento não elegível",
    "without_consent": "Sem consentimento",
    "blocked_error": "Bloqueado por erro",
    "blocked_manual": "Bloqueado manualmente",
    "identity_conflict": "Conflito de identidade",
    "possible_duplicate": "Possivel duplicidade",
    "missing_phone": "Telefone ausente",
    "invalid_phone": "Telefone invalido",
    "template_name": "Template",
    "template_status": "Situacao do template",
    "category": "Categoria",
    "language": "Idioma",
    "errors": "Erros",
    "warnings": "Advertencias",
    "valid": "Validacao bem-sucedida",
    "ready": "Pronta",
    "currency": "Moeda",
    "country": "Pais",
    "reference_date": "Data de referencia",
    "month": "Mes de referencia",
    "rate": "Tarifa",
    "estimated_cost": "Custo estimado",
    "monthly_budget": "Orcamento mensal",
    "campaign_budget": "Orcamento da campanha",
    "monthly_available": "Saldo mensal disponivel",
    "campaign_available": "Saldo da campanha",
    "monthly_committed": "Valor mensal comprometido",
    "campaign_committed": "Valor comprometido na campanha",
    "monthly_budget_ok": "Orcamento mensal suficiente",
    "campaign_budget_ok": "Orcamento da campanha suficiente"
}


def register_campaign_validation(bp):

    @bp.route(
        "/campanhas/<int:campaign_id>/validar",
        methods=["GET", "POST"]
    )
    @permission_required("campaigns.edit")
    def campaign_validate(campaign_id):

        campaign = get_campaign(campaign_id)

        if campaign["status"] != "draft":

            abort(409)

        result = AdminRecipientService().list(
            campaign_id,
            limit=1
        )

        counters = result["counters"]

        validation = None
        validation_error = None

        financial = None
        financial_error = None

        executed = request.method == "POST"

        if executed:

            try:

                validation = (
                    CampaignValidationService()
                    .validate(campaign_id)
                )

            except MensageriaError as exc:

                validation_error = str(exc)

            try:

                financial = FinanceService().estimate(
                    campaign_id
                )

            except MensageriaError as exc:

                financial_error = str(exc)

        return render_template(
            "campaigns/validation.html",
            campaign=campaign,
            counters=counters,
            validation=validation,
            validation_error=validation_error,
            financial=financial,
            financial_error=financial_error,
            report_labels=REPORT_LABELS,
            executed=executed
        )

