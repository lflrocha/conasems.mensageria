"""Página de manutenção, exclusivamente de leitura e exclusiva do admin."""
from flask import abort, render_template
from flask_login import current_user

from ..permissions import permission_required
from ...exceptions import MensageriaError
from ...storage import get_connection
from ...services.user_management import administrator
from ...services import package_updates


def register_package_updates(bp):
    @bp.get("/administracao/atualizacoes")
    @permission_required("updates.view")
    def user_package_updates():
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
        return render_template("users/package_updates.html", data=package_updates.snapshot())
