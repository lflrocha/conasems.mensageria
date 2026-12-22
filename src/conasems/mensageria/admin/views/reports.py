from io import BytesIO
from flask import abort, flash, redirect, render_template, request, send_file, url_for
from flask_login import current_user
from ...storage import get_connection
from ...services.admin_users import AdminUserService
from ...services.report_exports import (campaign_list,campaign_csv,contacts_csv,messages_csv,collection_arg,bounds)
from ..permissions import permission_required,has_permission
from ...services.recipient_exports import campaign_info, recipients_csv, FILTERS

def allowed(kind):
    base=has_permission(current_user,"reports.view")
    if kind in ("campaigns","sets"):
        return base and has_permission(current_user,"analytics.view")
    if kind=="recipients":
        return base and all(has_permission(current_user,p) for p in ("contacts.view","campaigns.view","analytics.view"))
    if kind=="contacts":
        return base and has_permission(current_user,"contacts.view")
    if kind=="messages":
        return base and has_permission(current_user,"messages.history") and has_permission(current_user,"messages.view")
    return False

def filters(source):
    cid=collection_arg(source.get("campanha",""))
    start=source.get("inicio","")
    end=source.get("fim","")
    bounds(start,end)
    return cid,start,end

def register_reports(bp):
    @bp.get("/relatorios")
    @permission_required("reports.view")
    def reports():
        try:
            cid,start,end=filters(request.args)
        except ValueError as exc:
            flash(str(exc),"warning")
            return redirect(url_for("admin.reports"))
        permissions={k:allowed(k) for k in ("campaigns","sets","contacts","messages","recipients")}
        conn=get_connection()
        try:
            conn.execute("PRAGMA query_only=ON")
            conn.execute("BEGIN")
            choices=[dict(r) for r in conn.execute("SELECT id,name FROM campaign_collections ORDER BY name,id")] if any(permissions.values()) else []
            items=campaign_list(conn,cid,start,end) if permissions["campaigns"] else []
        finally:
            conn.close()
        return render_template("reports/index.html",permissions=permissions,choices=choices,items=items,
                               selected=cid,start=start,end=end)

    @bp.route("/relatorios/destinatarios/<int:collection_id>",methods=["GET","POST"])
    @permission_required("reports.view")
    def reports_recipients(collection_id):
        if not allowed("recipients"):
            abort(403)
        conn=get_connection()
        try:
            conn.execute("PRAGMA query_only=ON")
            conn.execute("BEGIN")
            campaign=campaign_info(conn,collection_id)
            if campaign is None:
                abort(404)
            if request.method=="GET":
                return render_template("reports/recipients.html",campaign=campaign,filters=FILTERS)
            if request.form.get("confirmar")!="yes":
                abort(400)
            try:
                set_id=collection_arg(request.form.get("conjunto",""))
                status_filter=request.form.get("situacao","")
                payload,n=recipients_csv(conn,collection_id,set_id=set_id,status_filter=status_filter)
            except ValueError as exc:
                flash(str(exc),"warning")
                return redirect(url_for("admin.reports_recipients",collection_id=collection_id))
        finally:
            conn.close()
        # Nenhum arquivo com dados pessoais é entregue se a auditoria falhar.
        audit=get_connection()
        try:
            AdminUserService.audit(audit,action="export_campaign_recipients",outcome="success",
                user_id=current_user.id,username=current_user.username,
                details={"campaign_id":collection_id,"set_id":set_id,"status_filter":status_filter,"records":n})
            audit.commit()
        finally:
            audit.close()
        return send_file(BytesIO(payload),mimetype="text/csv",as_attachment=True,
                         download_name=f"destinatarios-campanha-{collection_id}.csv",max_age=0)

    @bp.get("/relatorios/csv/<kind>")
    @permission_required("reports.view")
    def reports_csv(kind):
        if kind not in ("campaigns","sets") or not allowed(kind): abort(403)
        try:
            cid,start,end=filters(request.args)
            conn=get_connection()
            try:
                conn.execute("PRAGMA query_only=ON")
                conn.execute("BEGIN")
                payload,n=campaign_csv(conn,cid=cid,start=start,end=end,sets=kind=="sets",
                                        finance=has_permission(current_user,"finance.view"))
            finally:
                conn.close()
        except ValueError as exc:
            flash(str(exc),"warning")
            return redirect(url_for("admin.reports"))
        return send_file(BytesIO(payload),mimetype="text/csv",as_attachment=True,
                         download_name=("conjuntos.csv" if kind=="sets" else "campanhas.csv"),max_age=0)

    @bp.post("/relatorios/dados/<kind>")
    @permission_required("reports.view")
    def reports_private_csv(kind):
        if kind not in ("contacts","messages") or not allowed(kind): abort(403)
        if request.form.get("confirmar")!="yes": abort(400)
        try:
            cid,start,end=filters(request.form)
            option=request.form.get("consentimento" if kind=="contacts" else "direcao","")
            conn=get_connection()
            try:
                conn.execute("PRAGMA query_only=ON")
                conn.execute("BEGIN")
                if kind=="contacts":
                    payload,n=contacts_csv(conn,cid=cid,start=start,end=end,consent=option)
                else:
                    payload,n=messages_csv(conn,cid=cid,start=start,end=end,direction=option)
            finally:
                conn.close()
        except ValueError as exc:
            flash(str(exc),"warning")
            return redirect(url_for("admin.reports"))
        # Fail closed: do not deliver personal data unless the audit commits.
        audit=get_connection()
        try:
            AdminUserService.audit(audit,action="export_contacts" if kind=="contacts" else "export_messages",
                outcome="success",user_id=current_user.id,username=current_user.username,
                details={"campaign_id":cid,"start":start,"end":end,"filter":option,"records":n})
            audit.commit()
        finally:
            audit.close()
        return send_file(BytesIO(payload),mimetype="text/csv",as_attachment=True,
                         download_name="contatos.csv" if kind=="contacts" else "mensagens.csv",max_age=0)
