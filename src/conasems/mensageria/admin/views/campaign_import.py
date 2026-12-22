import hashlib
import json

from flask import current_app

from itsdangerous import (
    URLSafeTimedSerializer,
    BadSignature
)


from flask import (
    request,
    render_template,
    redirect,
    url_for,
    flash,
    abort,
    session
)

from flask_login import current_user

from ...storage import get_connection
from ...exceptions import MensageriaError

from ...services.recipients import RecipientService

from ...services.campaign_uploads import (
    CampaignUploadService
)

from ..permissions import (
    permission_required,
    has_permission
)

from .campaigns import get_campaign


SESSION_KEY = "campaign_import"


def actor():

    return {
        "id": current_user.id,
        "username": current_user.username
    }


def require_draft(campaign_id):

    campaign = get_campaign(campaign_id)

    if campaign["status"] != "draft":

        abort(409)

    return campaign


def import_state(campaign_id):

    state = session.get(SESSION_KEY)

    if (
        not state
        or state.get("campaign_id") != campaign_id
        or state.get("user_id") != current_user.id
    ):

        raise MensageriaError(
            "Envie o arquivo CSV novamente."
        )

    return state


def upload_info(state):

    path = CampaignUploadService.get(
        state["token"]
    )

    info = CampaignUploadService.inspect(path)

    if info["sha256"] != state["sha256"]:

        raise MensageriaError(
            "Arquivo foi modificado."
        )

    return path, info


def available_groups():

    if not has_permission(
        current_user,
        "groups.manage"
    ):

        return []

    conn = get_connection()

    try:

        rows = conn.execute("""
            SELECT id, name

            FROM contact_groups

            ORDER BY name COLLATE NOCASE

        """).fetchall()

        return [dict(row) for row in rows]

    finally:

        conn.close()


def read_mappings(info, template):

    mappings = []

    for number in template["positions"]:

        mode = request.form.get(
            f"mode_{number}"
        )

        if mode == "column":

            field = request.form.get(
                f"column_{number}", ""
            )

            if field not in info["fields"]:

                raise MensageriaError(
                    f"Coluna invalida na variavel {number}."
                )

            mappings.append("@" + field)

        elif mode == "fixed":

            value = request.form.get(
                f"fixed_{number}", ""
            ).strip()

            if (
                not value
                or len(value) > 1000
                or value.startswith("@")
            ):

                raise MensageriaError(
                    f"Valor fixo invalido "
                    f"na variavel {number}."
                )

            mappings.append(value)

        else:

            raise MensageriaError(
                f"Configure a variavel {number}."
            )

    return mappings


def read_group():

    mode = request.form.get(
        "group_mode", "none"
    )

    if mode == "none":

        return {
            "group_id": None,
            "new_group_name": None
        }

    if not has_permission(
        current_user,
        "groups.manage"
    ):

        abort(403)

    if mode == "existing":

        group_id = request.form.get(
            "group_id",
            type=int
        )

        if not group_id:

            raise MensageriaError(
                "Selecione um grupo."
            )

        return {
            "group_id": group_id,
            "new_group_name": None
        }

    if mode == "new":

        name = request.form.get(
            "new_group_name", ""
        ).strip()

        if not name:

            raise MensageriaError(
                "Informe o nome do grupo."
            )

        return {
            "group_id": None,
            "new_group_name": name
        }

    raise MensageriaError(
        "Opcao de grupo invalida."
    )


def confirmation_serializer():

    return URLSafeTimedSerializer(
        current_app.config["SECRET_KEY"],
        salt="campaign-import-confirmation-v1"
    )


def template_fingerprint(campaign_id):

    conn = get_connection()

    try:

        campaign = RecipientService._get_campaign(
            conn,
            campaign_id,
            draft_only=True
        )

        template = RecipientService._get_template(
            conn,
            campaign
        )

        payload = {
            "name": template["name"],
            "language": template["language"],
            "category": template["category"],
            "status": template["status"],
            "components": template["components"]
        }

        return hashlib.sha256(
            json.dumps(
                payload,
                sort_keys=True,
                ensure_ascii=False
            ).encode("utf-8")
        ).hexdigest()

    finally:

        conn.close()



def register_campaign_import(bp):

    @bp.route(
        "/campanhas/<int:campaign_id>/importar",
        methods=["GET", "POST"]
    )
    @permission_required("campaigns.import")
    def campaign_import_upload(campaign_id):

        campaign = require_draft(campaign_id)

        try:

            template = RecipientService().template_info(
                campaign_id
            )

        except MensageriaError as exc:

            flash(str(exc), "danger")

            return redirect(
                url_for(
                    "admin.campaign_detail",
                    campaign_id=campaign_id
                )
            )

        if request.method == "POST":

            uploaded_file = request.files.get("csv")

            try:

                if template["status"] != "APPROVED":

                    raise MensageriaError(
                        "Template nao aprovado."
                    )

                if not uploaded_file:

                    raise MensageriaError(
                        "Selecione um arquivo CSV."
                    )

                result = CampaignUploadService.save(
                    uploaded_file
                )

                previous = session.pop(
                    SESSION_KEY, None
                )

                if previous:

                    CampaignUploadService.remove(
                        previous["token"]
                    )

                session[SESSION_KEY] = {
                    "campaign_id": campaign_id,
                    "user_id": current_user.id,
                    "token": result["token"],
                    "sha256": result["sha256"]
                }

                return redirect(
                    url_for(
                        "admin.campaign_import_mapping",
                        campaign_id=campaign_id
                    )
                )

            except MensageriaError as exc:

                flash(str(exc), "danger")

        return render_template(
            "campaigns/import_upload.html",
            campaign=campaign,
            template=template
        )

    @bp.route(
        "/campanhas/<int:campaign_id>/importar/variaveis",
        methods=["GET", "POST"]
    )
    @permission_required("campaigns.import")
    def campaign_import_mapping(campaign_id):

        campaign = require_draft(campaign_id)

        try:

            state = import_state(campaign_id)
            path, info = upload_info(state)

            service = RecipientService()

            template = service.template_info(
                campaign_id
            )

            if template["status"] != "APPROVED":

                raise MensageriaError(
                    "Template nao aprovado."
                )

        except MensageriaError as exc:

            flash(str(exc), "danger")

            return redirect(
                url_for(
                    "admin.campaign_import_upload",
                    campaign_id=campaign_id
                )
            )

        if request.method == "POST":

            try:

                mappings = read_mappings(
                    info,
                    template
                )

                group = read_group()

                fingerprint = template_fingerprint(
                    campaign_id
                )

                report = service.import_csv(
                    campaign_id,
                    str(path),
                    mappings,
                    dry_run=True,
                    actor=actor(),
                    **group
                )

                preview = None

                from ...services.template_variables import (
                    TemplateVariables
                )

                variables = TemplateVariables({
                    "components": [{
                        "type": "BODY",
                        "text": template["body"]
                    }]
                })

                for row in info["preview"]:

                    try:

                        parameters = service._get_parameters(
                            row,
                            mappings
                        )

                        preview = variables.render(
                            parameters
                        )

                        break

                    except MensageriaError:

                        continue



                if fingerprint != template_fingerprint(
                    campaign_id
                ):

                    raise MensageriaError(
                        "O template foi alterado. "
                        "Realize novamente a validacao."
                    )

                ticket = confirmation_serializer().dumps({
                    "campaign_id": campaign_id,
                    "user_id": current_user.id,
                    "token": state["token"],
                    "sha256": state["sha256"],
                    "template_fingerprint": fingerprint,
                    "mappings": mappings,
                    "group": group,
                    "report": {
                        key: value
                        for key, value in report.items()
                        if key != "errors"
                    }
                })

                return render_template(
                    "campaigns/import_review.html",
                    campaign=campaign,
                    report=report,
                    preview=preview,
                    mappings=mappings,
                    group=group,
                    template=template,
                    ticket=ticket
                )



            except MensageriaError as exc:

                flash(str(exc), "danger")

        return render_template(
            "campaigns/import_mapping.html",
            campaign=campaign,
            template=template,
            info=info,
            groups=available_groups(),
            values=request.form
        )


    @bp.post(
        "/campanhas/<int:campaign_id>"
        "/importar/confirmar"
    )
    @permission_required("campaigns.import")
    def campaign_import_confirm(campaign_id):

        require_draft(campaign_id)

        try:

            if request.form.get("confirm") != "yes":

                raise MensageriaError(
                    "Confirme a importacao."
                )

            state = import_state(campaign_id)

            ticket = confirmation_serializer().loads(
                request.form.get("ticket", ""),
                max_age=900
            )

            if (
                ticket["campaign_id"] != campaign_id
                or ticket["user_id"] != current_user.id
                or ticket["token"] != state["token"]
                or ticket["sha256"] != state["sha256"]
            ):

                abort(403)

            path, info = upload_info(state)

            if (
                ticket["template_fingerprint"]
                != template_fingerprint(campaign_id)
            ):

                raise MensageriaError(
                    "Template alterado. "
                    "Valide a importacao novamente."
                )

            group = ticket["group"]

            if (
                group["group_id"] is not None
                or group["new_group_name"]
            ):

                if not has_permission(
                    current_user,
                    "groups.manage"
                ):

                    abort(403)

            report = ticket["report"]

            if not (
                report["inserted"]
                + report["updated"]
            ):

                raise MensageriaError(
                    "Nenhum destinatario valido."
                )

            result = RecipientService().import_csv(
                campaign_id,
                str(path),
                ticket["mappings"],
                dry_run=False,
                actor=actor(),
                expected_report=report,
                expected_template_fingerprint=(
                    ticket["template_fingerprint"]
                ),                
                **group
            )

        except BadSignature:

            flash(
                "Confirmacao invalida ou expirada. "
                "Realize novamente a pre-validacao.",
                "danger"
            )

            return redirect(
                url_for(
                    "admin.campaign_import_mapping",
                    campaign_id=campaign_id
                )
            )

        except MensageriaError as exc:

            flash(str(exc), "danger")

            return redirect(
                url_for(
                    "admin.campaign_import_mapping",
                    campaign_id=campaign_id
                )
            )

        session.pop(SESSION_KEY, None)

        try:

            CampaignUploadService.remove(
                state["token"]
            )

        except OSError:

            current_app.logger.warning(
                "Falha ao remover upload temporario."
            )

        flash(
            "Importacao concluida: "
            f"{result['inserted']} novos destinatarios, "
            f"{result['updated']} atualizados e "
            f"{result['new_contacts']} novos contatos. "
            f"{result.get('cross_set_duplicates', 0)} já presentes em outros conjuntos.",
            "success"
        )

        return redirect(
            url_for(
                "admin.campaign_detail",
                campaign_id=campaign_id
            )
        )

    @bp.post(
        "/campanhas/<int:campaign_id>"
        "/importar/cancelar"
    )
    @permission_required("campaigns.import")
    def campaign_import_cancel(campaign_id):

        try:

            state = import_state(campaign_id)

        except MensageriaError:

            pass

        else:

            CampaignUploadService.remove(
                state["token"]
            )

            session.pop(SESSION_KEY, None)

        return redirect(
            url_for(
                "admin.campaign_detail",
                campaign_id=campaign_id
            )
        )


