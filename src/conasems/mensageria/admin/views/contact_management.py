
from flask import (
    request,
    render_template,
    redirect,
    url_for,
    flash,
    abort,
    Response,
    current_app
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

from ..permissions import permission_required,can_export
from ...services.export_audit import record
import csv
import io
from ...services import contact_corrections
from ...services.contact_delivery import block_kind
from ...services import contact_quality_batch as quality
from itsdangerous import URLSafeTimedSerializer, BadSignature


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


    @bp.route("/contatos/<int:contact_id>/entregabilidade/<action>", methods=["GET", "POST"])
    @permission_required("contacts.manage")
    def contact_delivery_action(contact_id, action):
        if action not in ("block", "reactivate", "replace_phone"):
            abort(404)
        contact=get_contact(contact_id)
        conn=get_connection()
        try:
            kind=block_kind(conn,contact_id)
            retired=contact_corrections.replacement(conn,contact_id)
        finally:
            conn.close()
        if retired or (action=="block" and kind=="manual") or (action!="block" and not kind):
            flash("Operação indisponível para o estado atual do contato.", "warning")
            return redirect(url_for("admin.contact_detail",contact_id=contact_id))
        values={"reason":"","reason_code":"","phone":""}
        if request.method=="POST":
            values={key:request.form.get(key,"") for key in values}
            try:
                if request.form.get("confirm")!="yes":
                    raise MensageriaError("Confirme a operação.")
                target=contact_corrections.apply(contact_id,action,values["reason"],
                    actor(),reason_code=values["reason_code"],phone=values["phone"],
                    expected=request.form.get("expected",""))
                flash("Telefone substituído. Registre o consentimento para o novo número."
                      if action=="replace_phone" else "Situação de entregabilidade atualizada.", "success")
                return redirect(url_for("admin.contact_detail",contact_id=target))
            except (MensageriaError,InvalidPhoneError) as exc:
                flash(str(exc),"danger")
        return render_template("contacts/delivery_action.html",contact=contact,
            action=action,kind=kind,reasons=contact_corrections.REASONS,values=values)

    def quality_token():
        return URLSafeTimedSerializer(current_app.secret_key,salt="contact-quality-batch-v1")

    def read_quality_token(token,kind):
        try:
            payload=quality_token().loads(token,max_age=1800)
            if payload.get("actor")!=current_user.id or payload.get("kind")!=kind:
                raise BadSignature("invalid scope")
            return payload["rows"]
        except (BadSignature,KeyError,TypeError) as exc:
            raise MensageriaError("Prévia inválida ou expirada. Importe o arquivo novamente.") from exc

    @bp.route("/contatos/qualidade",methods=["GET","POST"])
    @permission_required("contacts.manage")
    def contact_quality():
        preview=None
        result=None
        token=error_token=""
        if request.method=="POST":
            try:
                operation=request.form.get("operation")
                if operation=="preview":
                    file=request.files.get("file")
                    if not file:
                        raise MensageriaError("Selecione o arquivo CSV.")
                    preview=quality.preview(file.stream.read(quality.MAX_BYTES+1),actor())
                    if preview["valid"]:
                        token=quality_token().dumps({"actor":current_user.id,"kind":"apply","rows":preview["valid"]})
                    if preview["errors"]:
                        error_token=quality_token().dumps({"actor":current_user.id,"kind":"errors","rows":preview["errors"]})
                elif operation=="apply":
                    if request.form.get("confirm")!="yes":
                        raise MensageriaError("Confirme a aplicação das correções.")
                    rows=read_quality_token(request.form.get("token",""),"apply")
                    result=quality.confirm(rows,actor())
                    flash("Correções aplicadas com sucesso. Nenhuma mensagem foi enviada.","success")
                elif operation=="errors":
                    if not can_export(current_user,"quality_errors"):
                        abort(403)
                    rows=read_quality_token(request.form.get("token",""),"errors")
                    data=quality.errors_csv(rows)
                    record("quality_errors",current_user.id,current_user.session_version,"export_contact_quality_errors",
                        {"records":len(rows)},request.remote_addr)
                    return Response(data,mimetype="text/csv",headers={
                        "Content-Disposition":'attachment; filename="impedimentos_correcoes.csv"',
                        "Cache-Control":"no-store"})
                else:
                    raise MensageriaError("Operação inválida.")
            except MensageriaError as exc:
                flash(str(exc),"danger")
        return render_template("contacts/quality.html",counts=quality.counts(),
            filters=quality.FILTERS,preview=preview,result=result,token=token,error_token=error_token)

    @bp.post("/contatos/qualidade/exportar")
    @permission_required("contacts.manage")
    def contact_quality_export():
        if not can_export(current_user,"quality"):
            abort(403)
        if request.form.get("confirmar")!="yes":
            abort(400)
        try:
            batch=request.form.get("batch",default=1,type=int)
            filter_key=request.form.get("filter","todos")
            data=quality.export_csv(filter_key,batch)
            n=sum(1 for _ in csv.reader(io.StringIO(data.decode("utf-8-sig"),newline=""),delimiter=";"))-1
            record("quality",current_user.id,current_user.session_version,"export_contact_quality",
                {"filter":filter_key,"batch":batch,"records":n},request.remote_addr)
            return Response(data,mimetype="text/csv",headers={
                "Content-Disposition":'attachment; filename="qualidade_contatos.csv"',
                "Cache-Control":"no-store"})
        except MensageriaError as exc:
            flash(str(exc),"danger")
            return redirect(url_for("admin.contact_quality"))
