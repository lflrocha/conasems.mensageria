from flask import abort, render_template, request, redirect, url_for, flash, send_file
from io import BytesIO
from flask_login import current_user
from ...storage import get_connection
from ...services.campaign_collections import summarize
from ...services import campaign_retries, campaign_deletion
from ...services.collection_analytics import report as collection_report, overview_report
from ...services.campaign_pdf import build_pdf, report_ready
from ...services.campaign_timing import attach_timing
from ...config import Config
from ...services.collection_control import CollectionControlService, ACTIONS, history
from ...services.collection_finance import overview, set_budget
from ...services.money import format_money
from ..permissions import permission_required, has_permission
from ...exceptions import MensageriaError
from ...services.operation_notes import campaign_note, reason_mode, confirmation_required, operation_note
from ...services.campaign_collection_creation import (
    approved_templates, create_collection, create_set
)


def register_campaign_collections(bp):
    def load(collection_id=None):
        conn = get_connection()
        try:
            conn.execute("PRAGMA query_only=ON")
            conn.execute("BEGIN")
            finance = has_permission(current_user, "finance.view")
            data = summarize(conn, collection_id, finance=finance)
            if collection_id is not None:
                for item in data:
                    attach_timing(conn, item)
            if finance and collection_id is not None:
                for item in data:
                    item["global_budget"] = overview(conn,item["id"])
            return data
        finally:
            conn.close()

    @bp.get("/campanhas-consolidadas")
    @permission_required("campaigns.view")
    def campaign_collections():
        return render_template("campaign_collections/index.html", collections=load())

    @bp.get("/analytics", endpoint="analytics")
    @bp.get("/analytics/campanhas")
    @permission_required("analytics.view")
    def campaign_collection_analytics_index():
        # Analytics concede consulta aos indicadores agregados; operações de campanha têm suas próprias permissões.
        conn = get_connection()
        try:
            conn.execute("PRAGMA query_only=ON")
            conn.execute("BEGIN")
            data = overview_report(conn)
            return render_template("analytics/collections.html", data=data)
        finally:
            conn.close()

    @bp.get("/analytics/campanhas/<int:collection_id>")
    @permission_required("analytics.view")
    def campaign_collection_analytics(collection_id):
        # Analytics concede consulta aos indicadores agregados; operações de campanha têm suas próprias permissões.
        conn = get_connection()
        try:
            conn.execute("PRAGMA query_only=ON")
            conn.execute("BEGIN")
            try:
                data = collection_report(
                    conn, collection_id, finance=has_permission(current_user,"finance.view"),
                    waba=Config.WABA_ID, start=request.args.get("inicio"), end=request.args.get("fim"))
            except ValueError:
                abort(400)
            if data is None:
                abort(404)
            attach_timing(conn, data)
            return render_template("analytics/collection.html", data=data, pdf_ready=report_ready(data))
        finally:
            conn.close()

    @bp.get("/analytics/campanhas/<int:collection_id>/relatorio.pdf")
    @permission_required("analytics.view")
    def campaign_collection_pdf(collection_id):
        if not has_permission(current_user,"reports.view"):
            abort(403)
        conn = get_connection()
        try:
            conn.execute("PRAGMA query_only=ON")
            conn.execute("BEGIN")
            try:
                data=collection_report(conn,collection_id,finance=has_permission(current_user,"finance.view"),
                    waba=Config.WABA_ID,start=request.args.get("inicio"),end=request.args.get("fim"))
            except ValueError:
                abort(400)
            if data is None:
                abort(404)
            attach_timing(conn, data)
            if not report_ready(data):
                abort(409,description="Relatório disponível quando todos os conjuntos estiverem encerrados.")
        finally:
            conn.close()
        try:
            pdf=build_pdf(data)
        except ImportError:
            abort(503,description="Gerador PDF ainda não instalado.")
        return send_file(BytesIO(pdf),mimetype="application/pdf",as_attachment=True,
                         download_name=f"relatorio-campanha-{collection_id}.pdf",max_age=0)

    @bp.get("/campanhas-consolidadas/<int:collection_id>")
    @permission_required("campaigns.view")
    def campaign_collection_detail(collection_id):
        data = load(collection_id)
        if not data:
            abort(404)
        conn = get_connection()
        try:
            conn.execute("BEGIN")
            audit = history(conn, collection_id)
            can_delete = has_permission(current_user,"campaigns.delete") and campaign_deletion.review(conn,"collection",collection_id)["allowed"]
        finally:
            conn.close()
        return render_template("campaign_collections/detail.html", collection=data[0],
                               control_actions=ACTIONS, control_history=audit, can_delete=can_delete)

    @bp.route("/campanhas-consolidadas/<int:collection_id>/acoes/<action>", methods=["GET","POST"])
    @permission_required("campaigns.view")
    def campaign_collection_action(collection_id, action):
        if action not in ACTIONS:
            abort(404)
        label, permission = ACTIONS[action]
        if not has_permission(current_user, permission):
            abort(403)
        data = load(collection_id)
        if not data:
            abort(404)
        reason = request.form.get("reason", "").strip()
        if request.method == "POST":
            try:
                if confirmation_required(action) and request.form.get("confirm") != "yes":
                    raise MensageriaError("Confirme a operação.")
                result = CollectionControlService().execute(
                    collection_id, action, current_user.username,
                    campaign_note(action, reason, collection=True))
                flash(f"Operação concluída. Conjuntos alterados: {len(result['changed'])}.", "success")
                return redirect(url_for("admin.campaign_collection_detail", collection_id=collection_id))
            except MensageriaError as exc:
                flash(str(exc), "danger")
        return render_template("campaign_collections/action.html",
                               collection=data[0], action=action, label=label, reason=reason,
                               reason_mode=reason_mode(action), needs_confirmation=confirmation_required(action))

    @bp.route("/campanhas-consolidadas/<int:collection_id>/orcamento", methods=["GET","POST"])
    @permission_required("finance.approve_budget")
    def campaign_collection_budget(collection_id):
        if not has_permission(current_user, "campaigns.view"):
            abort(403)
        conn = get_connection()
        try:
            collection = conn.execute("SELECT * FROM campaign_collections WHERE id=?",
                                      (collection_id,)).fetchone()
            if not collection:
                abort(404)
            budget = overview(conn,collection_id)
            values = {
                "amount": format_money(budget["limit_micros"]).replace(".",",")
                    if budget["limit_micros"] is not None else "",
                "reason": ""
            }
            if request.method == "POST":
                values = {"amount": request.form.get("amount","").strip(),
                          "reason": request.form.get("reason","").strip()}
                try:
                    if len(values["amount"]) > 24 or len(values["reason"]) > 2000:
                        raise MensageriaError("Valor ou justificativa excede o limite.")
                    set_budget(conn,collection_id,values["amount"].replace(",","."),
                               current_user.username,operation_note(values["reason"],
                                   "Autorização de orçamento global da campanha."))
                    flash("Orçamento global autorizado.", "success")
                    return redirect(url_for("admin.campaign_collection_detail",collection_id=collection_id))
                except MensageriaError as exc:
                    flash(str(exc),"danger")
                    budget=overview(conn,collection_id)
            return render_template("campaign_collections/budget.html", collection=collection,
                                   budget=budget,values=values)
        finally:
            conn.close()

    @bp.route("/campanhas-consolidadas/nova", methods=["GET", "POST"])
    @permission_required("campaigns.create")
    def campaign_collection_create():
        conn = get_connection()
        try:
            values = {"name": request.form.get("name", ""),
                      "template_id": request.form.get("template_id", "")}
            if request.method == "POST":
                try:
                    cid = create_collection(conn, **values, actor={
                        "id": current_user.id, "username": current_user.username})
                    flash("Campanha criada. Adicione o primeiro conjunto de envios.", "success")
                    return redirect(url_for("admin.campaign_collection_detail", collection_id=cid))
                except MensageriaError as exc:
                    flash(str(exc), "danger")
            return render_template("campaign_collections/form.html", collection=None,
                                   values=values, templates=approved_templates(conn))
        finally:
            conn.close()

    @bp.route("/campanhas-consolidadas/<int:collection_id>/conjuntos/novo", methods=["GET", "POST"])
    @permission_required("campaigns.create")
    def campaign_collection_set_create(collection_id):
        data = load(collection_id)
        if not data:
            abort(404)
        values = {"label": request.form.get("label", ""),
                  "description": request.form.get("description", "")}
        if request.method == "POST":
            conn = get_connection()
            try:
                cid = create_set(conn, collection_id=collection_id, **values, actor={
                    "id": current_user.id, "username": current_user.username})
                flash("Conjunto criado. Importe os destinatários para continuar.", "success")
                return redirect(url_for("admin.campaign_detail", campaign_id=cid))
            except MensageriaError as exc:
                flash(str(exc), "danger")
            finally:
                conn.close()
        return render_template("campaign_collections/form.html", collection=data[0],
                               values=values, templates=[])

    @bp.route("/campanhas-consolidadas/<int:collection_id>/reprocessar", methods=["GET","POST"])
    @permission_required("campaigns.create")
    def campaign_collection_retry(collection_id):
        if not has_permission(current_user,"campaigns.approve"):
            abort(403)
        fields=request.form if request.method=="POST" else request.args
        code=fields.get("code","")
        raw=fields.get("source_set","")
        source_set=None
        try:
            if raw:
                source_set=int(raw)
            if request.method=="POST":
                if fields.get("confirm")!="yes":
                    raise MensageriaError("Confirme a criação do rascunho.")
                cid=campaign_retries.create(collection_id,code,source_set,fields.get("label"),
                    operation_note(fields.get("reason"), "Criação de conjunto de reprocessamento de falhas elegíveis.", limit=1000),fields.get("token"),
                    {"id":current_user.id,"username":current_user.username})
                flash("Conjunto de reprocessamento criado. Nenhuma mensagem enviada.", "success")
                return redirect(url_for("admin.campaign_detail",campaign_id=cid))
            result=campaign_retries.preview(collection_id,code,source_set)
        except (MensageriaError,ValueError) as exc:
            flash(str(exc),"danger")
            return redirect(url_for("admin.campaign_collection_detail",collection_id=collection_id))
        return render_template("campaign_collections/retry.html",p=result,code=code,
            source_set=source_set,codes=campaign_retries.CODES,exclusions=campaign_retries.EXCLUSIONS,
            max_rows=campaign_retries.MAX_ROWS)

    @bp.post("/campanhas/<int:campaign_id>/reprocessamento/retirar-inelegiveis")
    @permission_required("campaigns.edit")
    def campaign_retry_remove_invalid(campaign_id):
        if not has_permission(current_user,"campaigns.approve"):
            abort(403)
        try:
            if request.form.get("confirm")!="yes":
                raise MensageriaError("Confirme a remoção dos registros inelegíveis.")
            count=campaign_retries.remove_invalid(campaign_id,request.form.get("token"),
                {"id":current_user.id,"username":current_user.username})
            flash(f"Registros inelegíveis retirados do rascunho: {count}. Histórico original preservado.","success")
        except MensageriaError as exc:
            flash(str(exc),"danger")
        return redirect(url_for("admin.campaign_detail",campaign_id=campaign_id))

    def delete_view(kind, entity_id):
        try:
            p=campaign_deletion.preview(kind,entity_id)
        except MensageriaError:
            abort(404)
        if kind=="collection":
            back=url_for("admin.campaign_collection_detail",collection_id=entity_id)
        else:
            back=url_for("admin.campaign_detail",campaign_id=entity_id)
        reason=request.form.get("reason","")
        if request.method=="POST":
            try:
                if request.form.get("confirm")!="yes":
                    raise MensageriaError("Confirme a exclusão.")
                result=campaign_deletion.delete(kind,entity_id,request.form.get("token"),
                    operation_note(reason, "Exclusão de campanha sem disparos." if kind=="collection" else "Exclusão de conjunto sem disparos.", limit=1000),
                    {"id":current_user.id,"username":current_user.username})
                flash("Campanha excluída." if kind=="collection" else "Conjunto de envios excluído.","success")
                if kind=="set" and result["return_collection"]:
                    return redirect(url_for("admin.campaign_collection_detail",collection_id=result["return_collection"]))
                return redirect(url_for("admin.campaign_collections" if kind=="collection" else "admin.campaigns"))
            except MensageriaError as exc:
                flash(str(exc),"danger")
                # Nova confirmação sempre exigida; jamais reutilizar o token antigo.
                try:
                    p=campaign_deletion.preview(kind,entity_id)
                except MensageriaError:
                    return redirect(url_for("admin.campaign_collections"))
        return render_template("campaign_collections/delete.html",p=p,back=back,reason=reason)

    @bp.route("/campanhas-consolidadas/<int:collection_id>/excluir", methods=["GET","POST"])
    @permission_required("campaigns.delete")
    def campaign_collection_delete(collection_id):
        return delete_view("collection",collection_id)

    @bp.route("/campanhas/<int:campaign_id>/excluir", methods=["GET","POST"])
    @permission_required("campaigns.delete")
    def campaign_set_delete(campaign_id):
        return delete_view("set",campaign_id)
