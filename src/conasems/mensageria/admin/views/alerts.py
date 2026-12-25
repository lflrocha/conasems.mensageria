"""Monitoramento operacional: consulta restrita ao administrador."""
from flask import abort, render_template, request, url_for
from flask_login import current_user

from ..permissions import permission_required
from ...exceptions import MensageriaError
from ...storage import get_connection
from ...services.user_management import administrator
from ...services import alert_admin


def register_alerts(bp):
    @bp.get("/administracao/alertas")
    @permission_required("alerts.view")
    def user_alerts():
        conn = get_connection()
        try:
            conn.execute("PRAGMA query_only=ON")
            try:
                actor = administrator(conn, current_user.id)
                if actor["session_version"] != current_user.session_version:
                    abort(403)
            except MensageriaError:
                abort(403)
        finally:
            conn.close()
        try:
            selected = alert_admin.filters(request.args)
        except ValueError:
            abort(400)
        data = alert_admin.snapshot(selected)
        p = data["pagination"]
        if p:
            params = {k: selected[k] for k in alert_admin.FILTERS if selected[k]}
            p["previous_url"] = url_for("admin.user_alerts", page=p["page"]-1, **params) if p["page"] > 1 else None
            p["next_url"] = url_for("admin.user_alerts", page=p["page"]+1, **params) if p["page"] < p["pages"] else None
        return render_template("users/alerts.html", data=data, selected=selected,
                               filter_options=alert_admin.FILTERS)
