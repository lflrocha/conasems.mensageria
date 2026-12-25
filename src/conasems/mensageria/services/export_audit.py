"""Revalidação da sessão e auditoria antes de entregar dados pessoais."""
from ..access_policy import export_allowed
from ..exceptions import MensageriaError
from ..storage import get_connection
from .admin_users import AdminUserService
from .admin_sessions import SessionService

ACTIONS = {
    "contacts": "export_contacts",
    "messages": "export_messages",
    "recipients": "export_campaign_recipients",
    "set_recipients": "export_set_recipients",
    "quality": "export_contact_quality",
    "quality_errors": "export_contact_quality_errors",
}


def record(kind, user_id, session_version, action, details, ip=None, *,
           token, idle_minutes=60, absolute_minutes=480):
    if ACTIONS.get(kind) != action:
        raise MensageriaError("Exportação não autorizada.")
    conn = get_connection()
    try:
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("BEGIN IMMEDIATE")
        sessions = SessionService(AdminUserService.audit, idle_minutes=idle_minutes,
                                  absolute_minutes=absolute_minutes)
        # Consulta a mesma transação da auditoria (inclui expiração, MFA e revogação).
        actor = sessions.validated_actor(conn, token)
        if (not actor or actor["user_id"] != user_id or actor["session_version"] != session_version
                or not export_allowed(actor["role"], kind)):
            raise MensageriaError("Permissão ou sessão de exportação alterada. Entre novamente.")
        AdminUserService.audit(conn, action=action, outcome="success", user_id=actor["user_id"],
            username=actor["username"], ip_address=ip, details=details)
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    finally:
        conn.close()
