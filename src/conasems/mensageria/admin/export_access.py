"""Contexto autenticado comum para todas as exportações pessoais HTTP."""
from flask import current_app, request, session
from flask_login import current_user

from ..services import export_audit
from ..services.login_protection import trusted_client_ip


def record(kind, action, details):
    return export_audit.record(
        kind, current_user.id, current_user.session_version, action, details,
        trusted_client_ip(request.remote_addr, request.headers.get("X-Real-IP")),
        token=session.get("admin_session_token"),
        idle_minutes=current_app.config["ADMIN_IDLE_MINUTES"],
        absolute_minutes=current_app.config["ADMIN_ABSOLUTE_MINUTES"],
    )
