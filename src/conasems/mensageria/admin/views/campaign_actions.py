from datetime import datetime

from flask import request, render_template, redirect, url_for, flash, abort
from flask_login import current_user, login_required

from ...exceptions import MensageriaError
from ...services.operation_notes import campaign_note, reason_mode, confirmation_required
from ...services.campaign_validation import CampaignValidationService
from ...services.campaign_control import CampaignControlService
from ...services.queue import QueueService
from ...services.finance import FinanceService
from ..permissions import has_permission, permission_required
from .campaigns import get_campaign
from ...storage import get_connection


ACTIONS = {
    "approve": ("Aprovar campanha", "campaigns.approve", ("draft",)),
    "reopen": ("Retornar ao rascunho", "campaigns.approve", ("ready",)),
    "schedule": ("Agendar campanha", "campaigns.schedule", ("ready",)),
    "dequeue": ("Retirar da fila", "campaigns.schedule", ("scheduled",)),
    "pause": ("Pausar campanha", "campaigns.pause", ("scheduled", "running")),
    "resume": ("Retomar campanha", "campaigns.resume", ("paused",)),
    "cancel": ("Cancelar campanha", "campaigns.cancel", ("draft", "ready", "scheduled", "running", "paused")),
    "finish": ("Finalizar campanha", "campaigns.finish", ("paused", "running", "scheduled")),
}


def register_campaign_actions(bp):
    @bp.context_processor
    def campaign_action_context():
        return {"campaign_actions": ACTIONS}

    @bp.route("/campanhas/<int:campaign_id>/acoes/<action>", methods=["GET", "POST"])
    @login_required
    def campaign_action(campaign_id, action):
        config = ACTIONS.get(action)
        if config is None:
            abort(404)
        label, permission, statuses = config
        if not has_permission(current_user, permission):
            abort(403)
        campaign = get_campaign(campaign_id)
        if campaign["status"] not in statuses:
            abort(409)
        conn = get_connection()
        try:
            total = conn.execute("SELECT COUNT(*) FROM campaign_recipients WHERE campaign_id = ?", (campaign_id,)).fetchone()[0]
        finally:
            conn.close()
        values = {"reason": "", "reference_date": FinanceService.today(),
                  "mode": "scheduled", "scheduled_at": "", "max_recipients": str(total)}
        if request.method == "POST":
            values = {key: request.form.get(key, "").strip() for key in values}
            operator = current_user.username
            try:
                if confirmation_required(action) and request.form.get("confirm") != "yes":
                    raise MensageriaError("Confirme a operação.")
                reason = campaign_note(action, values["reason"])
                if action == "approve":
                    date = FinanceService.validate_date(values["reference_date"])
                    if date < FinanceService.today():
                        raise MensageriaError("Data de referencia anterior a hoje.")
                    CampaignValidationService().prepare(campaign_id, allow_partial=False,
                        operator=operator, reason=reason, reference_date=date)
                elif action == "reopen":
                    CampaignValidationService().reopen(campaign_id, operator=operator, reason=reason)
                elif action == "schedule":
                    scheduled = None
                    if values["mode"] == "scheduled":
                        try:
                            parsed = datetime.strptime(values["scheduled_at"], "%Y-%m-%dT%H:%M")
                            parsed = parsed.replace(tzinfo=FinanceService.TIMEZONE)
                            if parsed <= datetime.now(FinanceService.TIMEZONE):
                                raise ValueError()
                            scheduled = parsed.isoformat()
                        except ValueError as exc:
                            raise MensageriaError("Informe uma data e hora futuras, no horario de Brasilia.") from exc
                    elif values["mode"] != "now":
                        raise MensageriaError("Modalidade de agendamento invalida.")
                    try:
                        maximum = int(values["max_recipients"])
                        if maximum < 1:
                            raise ValueError()
                    except ValueError as exc:
                        raise MensageriaError("Limite de destinatarios invalido.") from exc
                    QueueService().enqueue(campaign_id, scheduled_at=scheduled, max_recipients=maximum,
                        operator=operator, reason=reason)
                elif action == "dequeue":
                    QueueService().dequeue(campaign_id, operator=operator, reason=reason)
                else:
                    CampaignControlService().execute(campaign_id, action, operator, reason,
                        allow_skip=False, require_finance=True)
                flash("Operacao concluida com sucesso.", "success")
                return redirect(url_for("admin.campaign_detail", campaign_id=campaign_id))
            except MensageriaError as exc:
                flash(str(exc), "danger")
        return render_template("campaigns/action.html", campaign=campaign, action=action,
            label=label, total=total, values=values, today=FinanceService.today(),
            reason_mode=reason_mode(action), needs_confirmation=confirmation_required(action))

    @bp.get("/campanhas/<int:campaign_id>/historico")
    @permission_required("campaigns.view")
    def campaign_history(campaign_id):
        campaign = get_campaign(campaign_id)
        return render_template("campaigns/history.html", campaign=campaign,
            history=CampaignControlService().history(campaign_id=campaign_id, limit=200), actions=ACTIONS)
