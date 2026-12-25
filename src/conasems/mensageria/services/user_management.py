"""Administração de equipe com autorização transacional e auditoria."""
import re
from werkzeug.security import check_password_hash, generate_password_hash
from ..exceptions import MensageriaError
from ..storage import get_connection
from .admin_users import AdminUserService
from .identity import now

# 'operator' continua sendo a chave histórica do novo perfil Atendente.
ROLES = AdminUserService.ROLES
STAFF = ("manager", "operator")


def administrator(c, actor_id):
    actor = c.execute("SELECT * FROM admin_users WHERE id=? AND active=1 AND role='admin'", (actor_id,)).fetchone()
    if not actor:
        raise MensageriaError("Ação exclusiva de administradores ativos.")
    return actor


def audit(c, actor, action, target, details, ip):
    AdminUserService.audit(c, action, "success", actor["id"], actor["username"], ip,
                           {"target_user_id": target, **details})


def users(c):
    return [dict(r) for r in c.execute("""SELECT u.id,u.username,u.name,u.email,u.role,u.active,
       u.session_version,u.last_login_at,
       EXISTS(SELECT 1 FROM admin_mfa_factors f WHERE f.user_id=u.id) AS mfa_enrolled,
       EXISTS(SELECT 1 FROM admin_mfa_resets r WHERE r.user_id=u.id) AS mfa_reset_pending,
       EXISTS(SELECT 1 FROM admin_reply_permissions p
       WHERE p.user_id=u.id) AS reply_enabled FROM admin_users u ORDER BY u.name COLLATE NOCASE,u.id""")]


def validate_profile(name, email, role, reply):
    name = name.strip()
    email = email.strip().lower() or None
    if not 1 <= len(name) <= 160:
        raise MensageriaError("Informe um nome de até 160 caracteres.")
    if email and (len(email)>254 or not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+",email)):
        raise MensageriaError("E-mail inválido.")
    if role not in ROLES:
        raise MensageriaError("Perfil inválido.")
    if reply and role not in STAFF:
        raise MensageriaError("A autorização individual se aplica a gestores e atendentes.")
    return name,email


def set_reply(c, user_id, actor_id, enabled):
    if enabled:
        c.execute("""INSERT OR IGNORE INTO admin_reply_permissions(user_id,granted_by,granted_at)
                  VALUES(?,?,?)""", (user_id,actor_id,now()))
    else:
        c.execute("DELETE FROM admin_reply_permissions WHERE user_id=?", (user_id,))


def create(actor_id, username, name, email, role, reply, password, confirmation, ip=None):
    name,email=validate_profile(name,email,role,reply)
    username=AdminUserService.normalize_username(username)
    if not re.fullmatch(r"[a-z0-9._-]{3,64}",username):
        raise MensageriaError("Login inválido: use 3 a 64 letras, números, pontos, hífens ou sublinhados.")
    if password!=confirmation:
        raise MensageriaError("As senhas não correspondem.")
    AdminUserService.validate_password(password)
    password_hash=generate_password_hash(password,method="scrypt")
    c=get_connection()
    try:
        c.execute("PRAGMA foreign_keys=ON")
        c.execute("BEGIN IMMEDIATE")
        actor=administrator(c,actor_id)
        if c.execute("SELECT 1 FROM admin_users WHERE username=? OR email=?", (username,email)).fetchone():
            raise MensageriaError("Usuário ou e-mail já cadastrado.")
        stamp=now()
        user_id=c.execute("""INSERT INTO admin_users(username,name,email,password_hash,role,active,created_at,updated_at)
            VALUES(?,?,?,?,?,1,?,?)""",(username,name,email,password_hash,role,stamp,stamp)).lastrowid
        set_reply(c,user_id,actor_id,reply)
        audit(c,actor,"create_user",user_id,{"role":role,"reply_enabled":reply,"username":username},ip)
        c.commit()
        return user_id
    finally:
        c.close()


def edit(actor_id, user_id, version, name, email, role, active, reply, ip=None):
    name,email=validate_profile(name,email,role,reply)
    c=get_connection()
    try:
        c.execute("PRAGMA foreign_keys=ON")
        c.execute("BEGIN IMMEDIATE")
        actor=administrator(c,actor_id)
        old=c.execute("SELECT * FROM admin_users WHERE id=?",(user_id,)).fetchone()
        if not old or old["session_version"]!=version:
            raise MensageriaError("Cadastro alterado ou indisponível. Reabra a página.")
        if user_id==actor_id and (not active or role!="admin"):
            raise MensageriaError("Não é possível desativar ou alterar o próprio perfil administrativo.")
        if c.execute("SELECT 1 FROM admin_users WHERE email=? AND id<>?",(email,user_id)).fetchone():
            raise MensageriaError("E-mail já cadastrado.")
        old_reply=bool(c.execute("SELECT 1 FROM admin_reply_permissions WHERE user_id=?",(user_id,)).fetchone())
        # Revogação de acesso também invalida todas as sessões existentes.
        c.execute("""UPDATE admin_users SET name=?,email=?,role=?,active=?,session_version=session_version+1,
                   updated_at=? WHERE id=?""",(name,email,role,int(active),now(),user_id))
        set_reply(c,user_id,actor_id,reply and active)
        # Invalida atribuições de pessoas que deixaram de ter acesso ao atendimento.
        if not active or role not in ("admin",*STAFF):
            c.execute("""UPDATE inbox_conversation_state SET assigned_user_id=NULL,version=version+1,
                       updated_at=? WHERE assigned_user_id=?""",(now(),user_id))
        audit(c,actor,"update_user",user_id,{"previous_role":old["role"],"role":role,
              "previous_active":bool(old["active"]),"active":active,"previous_reply_enabled":old_reply,
              "reply_enabled":reply and active,"name_changed":old["name"]!=name,"email_changed":old["email"]!=email},ip)
        c.commit()
    finally:
        c.close()


def password(actor_id,user_id,version,new,confirmation,current=None,ip=None):
    if new!=confirmation:
        raise MensageriaError("As senhas não correspondem.")
    AdminUserService.validate_password(new)
    hashed=generate_password_hash(new,method="scrypt")
    c=get_connection()
    try:
        c.execute("PRAGMA foreign_keys=ON")
        c.execute("BEGIN IMMEDIATE")
        actor=c.execute("SELECT * FROM admin_users WHERE id=? AND active=1",(actor_id,)).fetchone()
        if not actor or (actor_id!=user_id and actor["role"]!="admin"):
            raise MensageriaError("Ação não autorizada.")
        target=c.execute("SELECT * FROM admin_users WHERE id=?",(user_id,)).fetchone()
        if not target or target["session_version"]!=version:
            raise MensageriaError("Cadastro alterado. Reabra a página.")
        if actor_id==user_id and (not current or len(current)>128 or not check_password_hash(target["password_hash"],current)):
            raise MensageriaError("Senha atual inválida.")
        c.execute("UPDATE admin_users SET password_hash=?,session_version=session_version+1,updated_at=? WHERE id=?",
                  (hashed,now(),user_id))
        c.execute("DELETE FROM admin_login_limits WHERE username=?",(target["username"],))
        audit(c,actor,"change_password",user_id,{"self":actor_id==user_id},ip)
        c.commit()
    finally:
        c.close()
