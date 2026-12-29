"""Reset administrativo com senha + TOTP novo e sessão validada em transação."""
from ..exceptions import MensageriaError
from . import mfa, recovery_hold
from .smtp_service import mailbox, EmailError, SMTPService

ERROR = "Não foi possível redefinir o MFA. Confira as credenciais e o estado da conta."


def reset(mfa_service, sessions, users, *, token, identity, target_id, version,
          password, code, ip=None):
    # Autenticação primária existente (scrypt, limitação e auditoria) fora do lock.
    initial = sessions.validate(token, identity, touch=False)
    if (not initial or initial["role"] != "admin" or not initial["mfa_verified"]
            or initial["id"] == target_id or not isinstance(version, int)
            or not isinstance(password, str) or not 1 <= len(password) <= 128):
        raise MensageriaError(ERROR)
    primary = users.authenticate(initial["username"], password, ip_address=ip,
                                 primary_only=True)
    if not primary:
        raise MensageriaError(ERROR)
    now = int(mfa_service.clock())
    result = None
    with mfa_service.transaction() as conn:
        actor = sessions.validated_actor(conn, token)
        if (not actor or sessions.identity(actor) != identity
                or actor["role"] != "admin" or not actor["mfa_verified"]
                or actor["user_id"] != primary["id"]
                or actor["session_version"] != primary["session_version"]
                or actor["user_id"] == target_id
                or mfa._password_locked(conn, actor["username"], now)
                or mfa._blocked(conn, actor["user_id"], now)):
            raise MensageriaError(ERROR)
        target = mfa._account(conn, target_id)
        if (not target or target["session_version"] != version
                or not (mfa._factor(conn,target_id) or mfa._reset(conn,target_id))):
            raise MensageriaError("Conta alterada, inativa ou sem MFA. Reabra o cadastro.")
        i = actor["user_id"]
        factor = mfa._factor(conn,i)
        key = mfa_service.key()
        step = mfa.valid_step(mfa.unseal(key,i,factor["secret_box"]),code,
                              now,factor["last_step"]) if factor else None
        if step is None:
            deadline = mfa._failure(conn,i,now)
            mfa_service.audit(conn,"mfa_reset_web","failed",i,actor["username"],ip,
                              {"target_user_id":target_id})
            if deadline:
                mfa_service.audit(conn,"mfa_lock","blocked",i,actor["username"],ip)
                conn.execute("DELETE FROM admin_mfa_challenges WHERE user_id=?",(i,))
        else:
            conn.execute("UPDATE admin_mfa_factors SET last_step=? WHERE user_id=?",(step,i))
            conn.execute("DELETE FROM admin_mfa_attempts WHERE user_id=?",(i,))
            reset_code = mfa_service._replace_factor(conn,target,now)
            conn.execute("DELETE FROM admin_sessions WHERE user_id=?",(target_id,))
            # A senha não é alterada. O recadastro sempre exige o código gerado.
            # O aviso não contém o código, senha, token, QR ou link de recuperação.
            conn.execute("DELETE FROM admin_mfa_reset_notices WHERE user_id=?",(target_id,))
            queued = False
            if target["email"] and not recovery_hold.active(conn):
                try:
                    recipient = mailbox(target["email"])
                except EmailError:
                    recipient = None
                if recipient:
                    conn.execute("""INSERT INTO admin_mfa_reset_notices
                        (user_id,actor_id,recipient,requested_at) VALUES(?,?,?,?)""",
                        (target_id,i,recipient,now))
                    queued = True
            mfa_service.audit(conn,"mfa_reset_web","success",i,actor["username"],ip,
                              {"target_user_id":target_id,"notification_queued":queued})
            result = {"code":reset_code,"expires_in":mfa.RESET_SECONDS,
                      "notification_queued":queued}
    if result is None:
        raise MensageriaError(ERROR)
    return result


def deliver_one(service, send=None):
    """Fila de avisos sem segredo. Reserva antes de SMTP; jamais reenvia tentativa."""
    now = int(service.clock())
    with service.transaction() as conn:
        # Compatibilidade até a migração; nenhum envio no modo de recuperação.
        if recovery_hold.active(conn) or not conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='admin_mfa_reset_notices'"
        ).fetchone():
            return "idle"
        conn.execute("DELETE FROM admin_mfa_reset_notices WHERE requested_at<=?",(now-86400,))
        row = conn.execute("""SELECT n.*,u.email,u.active,u.username
            FROM admin_mfa_reset_notices n JOIN admin_users u ON u.id=n.user_id
            ORDER BY n.requested_at,n.user_id LIMIT 1""").fetchone()
        if not row:
            return "idle"
        item = dict(row)
        conn.execute("DELETE FROM admin_mfa_reset_notices WHERE user_id=?",(item["user_id"],))
        if not item["active"] or item["email"] != item["recipient"]:
            service.audit(conn,"mfa_reset_notice","failed",item["user_id"],item["username"],
                          details={"reason":"account_changed"})
            return "cancelled"
        service.audit(conn,"mfa_reset_notice","recorded",item["user_id"],item["username"])
    state = "uncertain"
    try:
        if send is None:
            send = SMTPService().send
        response = send(item["recipient"],"Conasems Mensageria — redefinição do MFA",
            "A administração solicitou a redefinição da autenticação em dois fatores da sua conta. "
            "As sessões anteriores foram revogadas. Para voltar a acessar, contate a administração "
            "por um canal conhecido. Se você não reconhece a operação, informe a administração. "
            "Este e-mail não contém códigos nem links de recuperação.")
        state = "sent" if response.get("status") == "aceito" else "uncertain"
    except EmailError as exc:
        state = "uncertain" if exc.uncertain else "failed"
    except Exception:
        pass
    with service.transaction() as conn:
        service.audit(conn,"mfa_reset_notice","success" if state=="sent" else "failed",
                      item["user_id"],item["username"],details={"state":state})
    return state
