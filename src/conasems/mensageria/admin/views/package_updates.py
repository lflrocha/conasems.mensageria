"""Consulta de manutenção exclusiva do administrador; acionamento assíncrono sem sudo."""
from flask import abort, render_template, flash, redirect, url_for, request
from flask_login import current_user

from ..permissions import permission_required
from ...exceptions import MensageriaError
from ...storage import get_connection
from ...services.user_management import administrator
from ...services import package_updates, updates_requests
from ...services.admin_users import AdminUserService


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
        return render_template("users/package_updates.html", data=package_updates.snapshot(),
                               refresh=updates_requests.status())

    @bp.post("/administracao/atualizacoes/consultar")
    @permission_required("updates.view")
    def user_package_updates_refresh():
        conn = get_connection()
        try:
            conn.execute("BEGIN IMMEDIATE")
            try:
                actor = administrator(conn, current_user.id)
                if actor["session_version"] != current_user.session_version:
                    abort(403)
            except MensageriaError:
                abort(403)
            # Registrar a solicitação antes de criar o sinal, sem afirmar execução.
            AdminUserService.audit(conn,"package_updates_request","recorded",actor["id"],
                                   actor["username"],request.remote_addr)
            conn.commit()
        finally:
            conn.close()
        result = updates_requests.request_refresh()
        messages={
            "requested":("Consulta solicitada. Aguarde alguns instantes e atualize a página.","success"),
            "running":("Já há uma consulta em andamento.","warning"),
            "queued":("Já há uma consulta aguardando execução.","warning"),
            "delayed":("Solicitação pendente há mais de dois minutos. Verifique o serviço no servidor.","warning"),
            "cooldown":("Aguarde cinco minutos entre consultas.","warning"),
            "error_wait":("A última consulta apresentou falha. Aguarde cinco minutos antes de repetir.","warning"),
        }
        message,category=messages.get(result,("Não foi possível solicitar a consulta. Verifique o serviço.","warning"))
        flash(message,category)
        return redirect(url_for("admin.user_package_updates"),code=303)
