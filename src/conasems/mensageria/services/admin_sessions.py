"""Sessões revogáveis no servidor, independentes do cookie assinado.

A autoridade é a linha persistida, a revisão atual da conta e a política MFA.
O identificador público da linha não é uma credencial. Não exportar token/hash.
"""
import secrets
import time
from contextlib import contextmanager
from datetime import datetime, timezone

from ..exceptions import MensageriaError
from ..storage import get_connection
from .mfa import token_digest

TOUCH_SECONDS = 30
VALID = """
    u.active=1 AND u.session_version=s.session_version
    AND NOT EXISTS(SELECT 1 FROM admin_mfa_resets r WHERE r.user_id=u.id)
    AND ((s.mfa_verified=1 AND EXISTS(SELECT 1 FROM admin_mfa_factors f WHERE f.user_id=u.id))
      OR (s.mfa_verified=0 AND u.role='viewer' AND NOT EXISTS(
          SELECT 1 FROM admin_mfa_factors f WHERE f.user_id=u.id)))
    AND s.created_at>?-MIN(s.absolute_seconds,?) AND s.last_seen>?-MIN(s.idle_seconds,?)
    AND s.created_at<=? AND s.last_seen<=?
"""
JOIN = " FROM admin_sessions s JOIN admin_users u ON u.id=s.user_id "
PUBLIC = """s.id,s.user_id,u.username,u.name,u.role,s.mfa_verified,
    s.created_at,s.last_seen,s.ip_address,s.idle_seconds,s.absolute_seconds"""
ERROR = "Sessão indisponível. Entre novamente."


class SessionService:
    def __init__(self, audit, *, idle_minutes=60, absolute_minutes=480,
                 connect=get_connection, clock=time.time):
        if not (5 <= idle_minutes <= 60 and idle_minutes <= absolute_minutes <= 480):
            raise ValueError("Duração de sessão inválida.")
        self.audit, self.connect, self.clock = audit, connect, clock
        self.idle, self.absolute = idle_minutes*60, absolute_minutes*60

    def limits(self, now):
        return (now,self.absolute,now,self.idle,now,now)

    @contextmanager
    def transaction(self):
        c = self.connect()
        try:
            c.execute("PRAGMA foreign_keys=ON")
            c.execute("BEGIN IMMEDIATE")
            yield c
            c.commit()
        except Exception:
            c.rollback()
            raise
        finally:
            c.close()

    def _valid(self, c, token, now):
        digest = token_digest(token)
        if not digest:
            return None
        return c.execute("SELECT " + PUBLIC + ",u.session_version,u.email,u.active" + JOIN
                         + "WHERE s.token_hash=? AND " + VALID,
                         (digest,*self.limits(now))).fetchone()

    def validated_actor(self, conn, token):
        """Revalidação dentro da transação do chamador; sem renovar a sessão."""
        return self._valid(conn, token, int(self.clock()))

    def _audit(self, c, actor, action, ip=None, **details):
        self.audit(c, action=action, outcome="success", user_id=actor["user_id"],
                   username=actor["username"], ip_address=ip, details=details)

    def _prune(self, c, now):
        # Não preserva credenciais antigas desnecessariamente; auditoria fica separada.
        return c.execute("DELETE FROM admin_sessions WHERE id NOT IN (SELECT s.id"
                         + JOIN + "WHERE " + VALID + ")", self.limits(now)).rowcount

    def issue(self, result, ip=None):
        """Chamado exclusivamente após retorno autenticado do serviço MFA."""
        data, verified = result["user"], bool(result["verified"])
        now = int(self.clock())
        token = secrets.token_urlsafe(32)
        with self.transaction() as c:
            self._prune(c, now)
            cursor = c.execute("""INSERT INTO admin_sessions
                (user_id,token_hash,session_version,mfa_verified,created_at,last_seen,ip_address,idle_seconds,absolute_seconds)
                SELECT id,?,?,?,?,?,?,?,? FROM admin_users
                WHERE id=? AND active=1 AND session_version=?""",
                (token_digest(token),data["session_version"],int(verified),now,now,ip,self.idle,self.absolute,
                 data["id"],data["session_version"]))
            row = self._valid(c, token, now) if cursor.rowcount else None
            if not row:
                raise MensageriaError(ERROR)
            self._audit(c,row,"session_open",ip,session_id=row["id"],mfa=verified)
        return token

    def validate(self, token, identity, *, touch=True):
        now = int(self.clock())
        c = self.connect()
        try:
            row = self._valid(c,token,now)
            obsolete = not row and token_digest(token) and c.execute(
                "SELECT 1 FROM admin_sessions WHERE token_hash=?", (token_digest(token),)
            ).fetchone()
        finally:
            c.close()
        if obsolete:
            # Ao observar expiração ou invalidade, elimine definitivamente a credencial.
            with self.transaction() as c:
                if not self._valid(c,token,int(self.clock())):
                    c.execute("DELETE FROM admin_sessions WHERE token_hash=?",(token_digest(token),))
        if not row or identity != self.identity(row):
            return None
        if touch and now-row["last_seen"] >= TOUCH_SECONDS:
            # Revalida sob lock de escrita; não ressuscitar sessão revogada/expirada.
            with self.transaction() as c:
                row = self._valid(c,token,now)
                if not row or identity != self.identity(row):
                    return None
                if now-row["last_seen"] >= TOUCH_SECONDS:
                    c.execute("UPDATE admin_sessions SET last_seen=? WHERE id=?",(now,row["id"]))
        data = dict(row)
        data["id"] = data.pop("user_id")
        return data

    @staticmethod
    def identity(row):
        return f'{row["user_id"]}:{row["session_version"]}' + (":mfa" if row["mfa_verified"] else "")

    def list(self, token, target=None):
        now = int(self.clock())
        c = self.connect()
        try:
            c.execute("BEGIN")
            actor = self._valid(c,token,now)
            if not actor:
                raise MensageriaError(ERROR)
            target = actor["user_id"] if target is None else target
            if target != actor["user_id"] and actor["role"] != "admin":
                raise MensageriaError("Ação não autorizada.")
            user = c.execute("SELECT id,username,name,active FROM admin_users WHERE id=?",(target,)).fetchone()
            if not user:
                raise MensageriaError("Usuário não encontrado.")
            rows = c.execute("SELECT " + PUBLIC + JOIN + "WHERE s.user_id=? AND " + VALID
                             + " ORDER BY s.created_at DESC,s.id DESC",(target,*self.limits(now)))
            items=[]
            for r in rows:
                item=dict(r)
                item["current"]=r["id"]==actor["id"]
                item["expires_at"]=min(r["created_at"]+min(self.absolute,r["absolute_seconds"]),
                                       r["last_seen"]+min(self.idle,r["idle_seconds"]))
                for k in ("created_at","last_seen","expires_at"):
                    item[k]=datetime.fromtimestamp(item[k],timezone.utc).isoformat()
                items.append(item)
            return dict(user),items
        finally:
            c.close()

    def revoke(self, token, *, session_id=None, others=False, target=None, all_target=False, ip=None):
        """Uma sessão própria; todas as demais próprias; ou todas de uma conta por admin."""
        now = int(self.clock())
        with self.transaction() as c:
            actor = self._valid(c,token,now)
            if not actor:
                raise MensageriaError(ERROR)
            if all_target:
                if actor["role"]!="admin" or target is None:
                    raise MensageriaError("Ação não autorizada.")
                user=c.execute("SELECT id FROM admin_users WHERE id=?",(target,)).fetchone()
                if not user:
                    raise MensageriaError("Usuário não encontrado.")
                count=c.execute("DELETE FROM admin_sessions WHERE user_id=?",(target,)).rowcount
                # Aborta também desafios MFA emitidos antes do encerramento administrativo.
                c.execute("UPDATE admin_users SET session_version=session_version+1 WHERE id=?",(target,))
                c.execute("DELETE FROM admin_mfa_challenges WHERE user_id=?",(target,))
                self._audit(c,actor,"session_revoke_all",ip,target_user_id=target,count=count)
                return count, target==actor["user_id"]
            if others:
                count=c.execute("DELETE FROM admin_sessions WHERE user_id=? AND id<>?",
                                (actor["user_id"],actor["id"])).rowcount
                self._audit(c,actor,"session_revoke_others",ip,count=count)
                return count,False
            if type(session_id) is not int:
                raise MensageriaError("Sessão inválida.")
            count=c.execute("DELETE FROM admin_sessions WHERE user_id=? AND id=?",
                            (actor["user_id"],session_id)).rowcount
            self._audit(c,actor,"session_revoke",ip,session_id=session_id,count=count)
            return count,session_id==actor["id"]

    def logout(self, token, ip=None):
        now = int(self.clock())
        with self.transaction() as c:
            actor=self._valid(c,token,now)
            if actor:
                c.execute("DELETE FROM admin_sessions WHERE id=?",(actor["id"],))
                self._audit(c,actor,"logout",ip,session_id=actor["id"])
            # Se já expirou, a credencial continua inválida.

    def terminal_revoke(self, username, operator):
        """Administração local de emergência; exige acesso ao banco pelo SSH."""
        if not isinstance(operator,str) or not 1<=len(operator.strip())<=100:
            raise MensageriaError("Informe o responsável.")
        with self.transaction() as c:
            user=c.execute("SELECT id FROM admin_users WHERE username=?",(username.strip().lower(),)).fetchone()
            if not user:
                raise MensageriaError("Usuário não encontrado.")
            i=user["id"]
            count=c.execute("DELETE FROM admin_sessions WHERE user_id=?",(i,)).rowcount
            c.execute("UPDATE admin_users SET session_version=session_version+1 WHERE id=?",(i,))
            c.execute("DELETE FROM admin_mfa_challenges WHERE user_id=?",(i,))
            self.audit(c,action="session_revoke_all",outcome="success",user_id=i,
                       username=operator.strip(),details={"target_user_id":i,"count":count,"origin":"cli"})
            return count

    def cleanup(self):
        with self.transaction() as c:
            return self._prune(c,int(self.clock()))
