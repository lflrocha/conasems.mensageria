
from flask import (
    request,
    render_template,
    redirect,
    url_for,
    flash,
    abort
)

from flask_login import current_user

from ...storage import get_connection

from ...exceptions import (
    MensageriaError,
    InvalidPhoneError
)

from ...services.admin_contacts import (
    AdminContactService
)

from ..permissions import permission_required


def actor():

    return {
        "id": current_user.id,
        "username": current_user.username
    }


def get_contact(contact_id):

    conn = get_connection()

    try:

        row = conn.execute("""
            SELECT *
            FROM contacts
            WHERE id = ?
        """, (contact_id,)).fetchone()

        if not row:

            abort(404)

        return dict(row)

    finally:

        conn.close()


def register_contact_management(bp):

    @bp.route(
        "/contatos/novo",
        methods=["GET", "POST"]
    )
    @permission_required("contacts.manage")
    def contact_create():

        contact = {
            "name": "",
            "phone": ""
        }

        if request.method == "POST":

            contact = {
                "name": request.form.get(
                    "name", ""
                ),
                "phone": request.form.get(
                    "phone", ""
                )
            }

            try:

                saved = AdminContactService().create(
                    name=contact["name"],
                    phone=contact["phone"],
                    actor=actor()
                )

                flash(
                    "Contato cadastrado com sucesso.",
                    "success"
                )

                return redirect(
                    url_for(
                        "admin.contact_detail",
                        contact_id=saved["id"]
                    )
                )

            except (
                MensageriaError,
                InvalidPhoneError
            ) as exc:

                flash(str(exc), "danger")

        return render_template(
            "contacts/form.html",
            contact=contact,
            editing=False
        )

    @bp.route(
        "/contatos/<int:contact_id>/editar",
        methods=["GET", "POST"]
    )
    @permission_required("contacts.manage")
    def contact_edit(contact_id):

        contact = get_contact(contact_id)

        if request.method == "POST":

            contact["name"] = request.form.get(
                "name", ""
            )

            try:

                AdminContactService().update(
                    contact_id=contact_id,
                    name=contact["name"],
                    actor=actor()
                )

                flash(
                    "Contato atualizado.",
                    "success"
                )

                return redirect(
                    url_for(
                        "admin.contact_detail",
                        contact_id=contact_id
                    )
                )

            except MensageriaError as exc:

                flash(str(exc), "danger")

        return render_template(
            "contacts/form.html",
            contact=contact,
            editing=True
        )

    def consent_form(contact_id, authorized):

        contact = get_contact(contact_id)

        values = {
            "source": "",
            "evidence": ""
        }

        if request.method == "POST":

            values = {
                "source": request.form.get(
                    "source", ""
                ),
                "evidence": request.form.get(
                    "evidence", ""
                )
            }

            try:

                if request.form.get("confirm") != "yes":

                    raise MensageriaError(
                        "Confirme a operacao."
                    )

                AdminContactService().set_consent(
                    contact_id=contact_id,
                    authorized=authorized,
                    source=values["source"],
                    evidence=values["evidence"],
                    actor=actor()
                )

                flash(
                    "Consentimento atualizado.",
                    "success"
                )

                return redirect(
                    url_for(
                        "admin.contact_detail",
                        contact_id=contact_id
                    )
                )

            except (
                MensageriaError,
                InvalidPhoneError
            ) as exc:

                flash(str(exc), "danger")

        return render_template(
            "contacts/consent.html",
            contact=contact,
            authorized=authorized,
            values=values
        )

    @bp.route(
        "/contatos/<int:contact_id>/autorizar",
        methods=["GET", "POST"]
    )
    @permission_required("contacts.consent.grant")
    def contact_authorize(contact_id):

        return consent_form(
            contact_id,
            True
        )

    @bp.route(
        "/contatos/<int:contact_id>/revogar",
        methods=["GET", "POST"]
    )
    @permission_required("contacts.consent.revoke")
    def contact_revoke(contact_id):

        return consent_form(
            contact_id,
            False
        )

