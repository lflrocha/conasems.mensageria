"""Auditoria administrativa somente para consulta."""
from flask import abort, render_template, request, url_for
from flask_login import current_user

from ..permissions import permission_required
from ...storage import get_connection
from ...exceptions import MensageriaError
from ...services.user_management import administrator
from ...services import admin_audit_view as audit


def register_audit(bp):
    @bp.get("/administracao/auditoria")
    @permission_required("audit.view")
    def user_audit():
        error=None
        items=[]
        pagination=None
        try:
            filters=audit.read_filters(request.args)
        except ValueError as exc:
            filters=audit.read_filters({})
            error=str(exc)
        conn=get_connection()
        try:
            conn.execute("PRAGMA query_only=ON")
            conn.execute("BEGIN")
            try:
                actor=administrator(conn,current_user.id)
                if actor["session_version"]!=current_user.session_version:
                    abort(403)
            except MensageriaError:
                abort(403)
            if not error:
                try:
                    items,pagination=audit.listing(conn,filters)
                except ValueError as exc:
                    error=str(exc)
        finally:
            conn.close()
        if pagination:
            params={k:filters[k] for k in ("inicio","fim","origem","resultado","responsavel","operacao")}
            page=pagination["page"]
            pages=pagination["pages"]
            pagination["previous_url"]=url_for("admin.user_audit",page=page-1,**params) if page>1 else None
            pagination["next_url"]=url_for("admin.user_audit",page=page+1,**params) if page<pages else None
        return render_template("users/audit.html",items=items,pagination=pagination,
            filters=filters,error=error,sources=audit.SOURCES,outcomes=audit.OUTCOMES)
