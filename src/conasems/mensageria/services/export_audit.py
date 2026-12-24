"""Reconfere o perfil e registra exportações pessoais antes de entregar bytes."""
from ..access_policy import export_allowed
from ..exceptions import MensageriaError
from ..storage import get_connection
from .admin_users import AdminUserService

def record(kind, user_id, session_version, action, details, ip=None):
    conn=get_connection()
    try:
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("BEGIN IMMEDIATE")
        actor=conn.execute("SELECT id,username,role,active,session_version FROM admin_users WHERE id=?",
            (user_id,)).fetchone()
        if (not actor or not actor["active"] or actor["session_version"]!=session_version
                or not export_allowed(actor["role"],kind)):
            raise MensageriaError("Permissão de exportação alterada. Entre novamente.")
        AdminUserService.audit(conn,action=action,outcome="success",user_id=actor["id"],
            username=actor["username"],ip_address=ip,details=details)
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    finally:
        conn.close()
