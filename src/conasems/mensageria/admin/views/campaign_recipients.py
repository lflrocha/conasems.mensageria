
from flask import (
    request,
    render_template,
    redirect,
    url_for,
    flash,
    abort
)

from flask_login import current_user

from ...exceptions import MensageriaError

from ...services.admin_recipients import (
    AdminRecipientService
)

from ..permissions import permission_required

from ..pagination import (
    get_pagination,
    pagination_data
)

from .campaigns import get_campaign


def actor():

    return {
        "id": current_user.id,
        "username": current_user.username
    }


def get_recipient(campaign_id, recipient_id):

    get_campaign(campaign_id)

    try:

        return AdminRecipientService().detail(
            campaign_id,
            recipient_id
        )

    except MensageriaError:

        abort(404)


def register_campaign_recipients(bp):

    @bp.get(
        "/campanhas/<int:campaign_id>/destinatarios"
    )
    @permission_required("campaigns.view")
    def campaign_recipients(campaign_id):

        get_campaign(campaign_id)

        search = request.args.get(
            "search", ""
        ).strip()[:200]

        status = request.args.get(
            "status", ""
        )

        eligibility = request.args.get(
            "eligibility", ""
        )

        service = AdminRecipientService()

        if status not in service.STATUSES:

            status = ""

        if eligibility not in (
            "",
            "eligible",
            "ineligible",
            *service.REASONS
        ):

            eligibility = ""

        page, per_page = get_pagination()

        result = service.list(
            campaign_id,
            search=search,
            status=status,
            eligibility=eligibility,
            limit=per_page,
            offset=(page - 1) * per_page
        )

        return render_template(
            "campaigns/recipients.html",
            campaign=result["campaign"],
            recipients=result["recipients"],
            counters=result["counters"],
            reasons=service.REASONS,
            statuses=service.STATUSES,
            search=search,
            status=status,
            eligibility=eligibility,
            pagination=pagination_data(
                result["total"],
                page,
                per_page,
                campaign_id=campaign_id
            )
        )

    @bp.post("/campanhas/<int:campaign_id>/destinatarios/remover-bloqueados")
    @permission_required("campaigns.edit")
    def campaign_remove_blocked(campaign_id):
        try:
            expected=request.form.get("count",type=int)
            if not expected or request.form.get("confirm")!="yes":
                raise MensageriaError("Confirme a remoção dos destinatários bloqueados.")
            count=AdminRecipientService().remove_blocked(campaign_id,expected,actor())
            flash(f"{count:,}".replace(",",".")+" destinatários retirados do rascunho. Contatos preservados.","success")
        except MensageriaError as exc:
            flash(str(exc),"warning")
        return redirect(url_for("admin.campaign_recipients",campaign_id=campaign_id))

    @bp.get(
        "/campanhas/<int:campaign_id>"
        "/destinatarios/<int:recipient_id>"
    )
    @permission_required("campaigns.view")
    def campaign_recipient_detail(
        campaign_id,
        recipient_id
    ):

        result = get_recipient(
            campaign_id,
            recipient_id
        )

        return render_template(
            "campaigns/recipient_detail.html",
            reasons=AdminRecipientService.REASONS,
            **result
        )

    @bp.route(
        "/campanhas/<int:campaign_id>"
        "/destinatarios/<int:recipient_id>/editar",
        methods=["GET", "POST"]
    )
    @permission_required("campaigns.edit")
    def campaign_recipient_edit(
        campaign_id,
        recipient_id
    ):

        result = get_recipient(
            campaign_id,
            recipient_id
        )

        recipient = result["recipient"]

        if not recipient["editable"]:

            abort(409)

        if (
            result["body"] is None
            or result["template"]["status"] != "APPROVED"
        ):

            flash(
                "Template indisponivel para edicao.",
                "danger"
            )

            return redirect(
                url_for(
                    "admin.campaign_recipient_detail",
                    campaign_id=campaign_id,
                    recipient_id=recipient_id
                )
            )

        positions = result["positions"]

        values = {
            number: (
                recipient["parameters"][number - 1]

                if number <= len(recipient["parameters"])
                else ""
            )

            for number in positions
        }

        if request.method == "POST":

            values = {
                number: request.form.get(
                    f"parameter_{number}", ""
                ).strip()

                for number in positions
            }

            parameters = [
                values[number]
                for number in positions
            ]

            try:

                AdminRecipientService().update_parameters(
                    campaign_id,
                    recipient_id,
                    parameters,
                    actor()
                )

                flash(
                    "Parametros atualizados.",
                    "success"
                )

                return redirect(
                    url_for(
                        "admin.campaign_recipient_detail",
                        campaign_id=campaign_id,
                        recipient_id=recipient_id
                    )
                )

            except MensageriaError as exc:

                flash(str(exc), "danger")

        return render_template(
            "campaigns/recipient_edit.html",
            values=values,
            **result
        )

    @bp.route(
        "/campanhas/<int:campaign_id>"
        "/destinatarios/<int:recipient_id>/remover",
        methods=["GET", "POST"]
    )
    @permission_required("campaigns.edit")
    def campaign_recipient_remove(
        campaign_id,
        recipient_id
    ):

        result = get_recipient(
            campaign_id,
            recipient_id
        )

        if not result["recipient"]["editable"]:

            abort(409)

        if request.method == "POST":

            try:

                if request.form.get("confirm") != "yes":

                    raise MensageriaError(
                        "Confirme a remocao."
                    )

                AdminRecipientService().remove(
                    campaign_id,
                    recipient_id,
                    actor()
                )

                flash(
                    "Destinatario removido da campanha.",
                    "success"
                )

                return redirect(
                    url_for(
                        "admin.campaign_recipients",
                        campaign_id=campaign_id
                    )
                )

            except MensageriaError as exc:

                flash(str(exc), "danger")

        return render_template(
            "campaigns/recipient_remove.html",
            **result
        )

