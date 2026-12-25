"""Recuperação de senha por e-mail com fila, tokens de uso único e MFA preservado."""
from contextlib import contextmanager
import base64
import hashlib
import hmac
import os
import re
import secrets
import time
from urllib.parse import urlsplit
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.exceptions import InvalidTag

from ..exceptions import MensageriaError
from ..storage import get_connection
from . import recovery_hold
from .smtp_service import SMTPService, SMTPConfig, EmailError, mailbox, valid_host
from .identity import now

TTL = 15 * 60
COOLDOWN = 5 * 60
WINDOW = 15 * 60
TOKEN = re.compile(r"[0-9a-f]{64}\Z")
USERNAME = re.compile(r"[a-z0-9._-]{3,64}\Z")
LIVE = ("sending", "sent", "uncertain")
GENERIC = "Se o usuário estiver ativo e possuir e-mail cadastrado, enviaremos um link de recuperação. Verifique sua caixa de entrada e o spam. Caso não receba, contate a administração."
INVALID = "Link inválido ou expirado. Solicite uma nova recuperação."


def configured_origin(value):
    try:
        u = urlsplit(value)
        if (u.scheme != "https" or not valid_host(u.hostname)
                or u.username or u.password or u.port is not None or u.path not in ("", "/")
                or u.query or u.fragment or u.netloc != u.hostname
                or any(ord(c)<33 or ord(c)>126 for c in value)):
            raise ValueError
        return "https://" + u.hostname
    except (ValueError, TypeError):
        raise MensageriaError("Configure a origem HTTPS pública da plataforma.") from None


def enabled(environ=None):
    e = os.environ if environ is None else environ
    if (e.get("MENSAGERIA_PASSWORD_RESET_ENABLED","false").strip().lower() != "true"
            or e.get("MENSAGERIA_SMTP_ENABLED","false").strip().lower() != "true"):
        return False
    try:
        configured_origin(e.get("MENSAGERIA_PUBLIC_BASE_URL",""))
        return len(e.get("MENSAGERIA_ADMIN_SECRET_KEY","")) >= 64
    except MensageriaError:
        return False


def password_hash(value):
    from .admin_users import AdminUserService
    from werkzeug.security import generate_password_hash
    AdminUserService.validate_password(value)
    return generate_password_hash(value, method="scrypt")


def record_audit(conn, action, outcome, user_id=None, username=None, ip_address=None):
    from .admin_users import AdminUserService
    AdminUserService.audit(conn,action,outcome,user_id,username,ip_address)


class ResetService:
    def __init__(self, *, connect=get_connection, clock=time.time, environ=None, hash_password=password_hash,
                 audit=record_audit):
        self.connect, self.clock = connect, clock
        self.env = os.environ if environ is None else environ
        self.hash_password, self.audit = hash_password, audit

    def available(self):
        return enabled(self.env)

    def key(self, purpose):
        return hmac.digest(self.env["MENSAGERIA_ADMIN_SECRET_KEY"].encode(),
                           b"conasems-password-reset-v1:"+purpose, "sha256")

    def digest(self, token):
        return hmac.new(self.key(b"token"), token.encode("ascii"), hashlib.sha256).hexdigest()

    def aad(self, user_id, version, expires_at):
        return f"password-reset:{user_id}:{version}:{expires_at}".encode("ascii")

    def seal(self, token, user_id, version, expires_at):
        nonce=secrets.token_bytes(12)
        return base64.urlsafe_b64encode(nonce+AESGCM(self.key(b"queue")).encrypt(
            nonce, token.encode("ascii"), self.aad(user_id,version,expires_at))).decode("ascii")

    def unseal(self, row):
        raw=base64.urlsafe_b64decode(row["sealed_token"])
        token=AESGCM(self.key(b"queue")).decrypt(raw[:12],raw[12:],
            self.aad(row["user_id"],row["session_version"],row["expires_at"])).decode("ascii")
        if not TOKEN.fullmatch(token) or not hmac.compare_digest(self.digest(token),row["token_digest"]):
            raise ValueError
        return token

    @contextmanager
    def db(self, write=False):
        c=self.connect()
        try:
            c.execute("PRAGMA foreign_keys=ON")
            if write: c.execute("BEGIN IMMEDIATE")
            else: c.execute("PRAGMA query_only=ON")
            yield c
            if write: c.commit()
        except BaseException:
            if write: c.rollback()
            raise
        finally:
            c.close()

    def bounded(self,c,action,ip,t,ip_limit,global_limit):
        # O limite global também limita a quantidade de chaves IP persistidas.
        # Janelas fixas; considerar a atual e a imediatamente anterior para
        # evitar a duplicação de cota na fronteira entre janelas.
        w=t//WINDOW
        c.execute("DELETE FROM admin_password_reset_limits WHERE window<?",(w-1,))
        scope=action+":global"
        ipkey=action+":ip:"+hmac.new(self.key(b"limits"),str(ip or "unknown").encode(),
                                    hashlib.sha256).hexdigest()
        def count(key):
            return c.execute("SELECT COALESCE(SUM(count),0) FROM admin_password_reset_limits WHERE scope=? AND window>=?",
                             (key,w-1)).fetchone()[0]
        if count(scope)>=global_limit or count(ipkey)>=ip_limit:
            return False
        for key in (scope,ipkey):
            c.execute("""INSERT INTO admin_password_reset_limits(scope,window,count) VALUES(?,?,1)
                      ON CONFLICT(scope,window) DO UPDATE SET count=count+1""",(key,w))
        return True

    @staticmethod
    def clear_expired(c,t):
        c.execute("""UPDATE admin_password_resets SET token_digest=NULL,sealed_token=NULL,state='cancelled'
                   WHERE expires_at<=? AND token_digest IS NOT NULL""",(t,))
        c.execute("DELETE FROM admin_password_resets WHERE requested_at<?",(t-86400,))

    def request(self, username, ip=None):
        if not self.available(): return
        t=int(self.clock())
        username=str(username or "").strip().lower()
        with self.db(True) as c:
            if recovery_hold.active(c) or not self.bounded(c,"request",ip,t,5,12):
                return
            self.clear_expired(c,t)
            # Consulta idêntica para todos; nenhuma chamada SMTP na requisição HTTP.
            user=c.execute("SELECT id,username,email,active,session_version FROM admin_users WHERE username=?",
                           (username if USERNAME.fullmatch(username) else "",)).fetchone()
            if not user or not user["active"] or not user["email"]: return
            try: mailbox(user["email"])
            except EmailError: return
            prior=c.execute("SELECT * FROM admin_password_resets WHERE user_id=?",(user["id"],)).fetchone()
            if prior and prior["session_version"]==user["session_version"]:
                if (prior["token_digest"] and prior["expires_at"]>t and prior["state"] in ("queued",*LIVE)
                        or prior["requested_at"]>t-COOLDOWN):
                    return
            token=secrets.token_hex(32)
            expires=t+TTL
            version=user["session_version"]
            c.execute("""INSERT INTO admin_password_resets(user_id,session_version,token_digest,sealed_token,requested_at,expires_at,state)
                     VALUES(?,?,?,?,?,?,'queued') ON CONFLICT(user_id) DO UPDATE SET
                     session_version=excluded.session_version,token_digest=excluded.token_digest,
                     sealed_token=excluded.sealed_token,requested_at=excluded.requested_at,
                     expires_at=excluded.expires_at,state='queued'""",
                     (user["id"],version,self.digest(token),self.seal(token,user["id"],version,expires),t,expires))
            self.audit(c,"password_reset_request","success",user["id"],user["username"],ip)

    def claim(self):
        """Reserva uma vez; criptograma removido antes de abrir SMTP."""
        if not self.available(): return None
        t=int(self.clock())
        with self.db(True) as c:
            if recovery_hold.active(c): return None
            self.clear_expired(c,t)
            row=c.execute("""SELECT r.*,u.username,u.email,u.active,u.session_version AS current_version
                            FROM admin_password_resets r JOIN admin_users u ON u.id=r.user_id
                            WHERE r.state='queued' ORDER BY r.requested_at,r.user_id LIMIT 1""").fetchone()
            if not row: return None
            if not row["active"] or row["session_version"]!=row["current_version"]:
                c.execute("UPDATE admin_password_resets SET state='cancelled',token_digest=NULL,sealed_token=NULL WHERE user_id=?",
                          (row["user_id"],))
                return {"cancelled":True}
            try:
                recipient=mailbox(row["email"])
                token=self.unseal(row)
            except (ValueError, TypeError, InvalidTag, EmailError):
                c.execute("UPDATE admin_password_resets SET state='failed',token_digest=NULL,sealed_token=NULL WHERE user_id=?",
                          (row["user_id"],))
                self.audit(c,"password_reset_delivery","failure",row["user_id"],row["username"])
                return {"failed":True}
            c.execute("UPDATE admin_password_resets SET state='sending',sealed_token=NULL WHERE user_id=?",(row["user_id"],))
            return {"user_id":row["user_id"],"username":row["username"],"recipient":recipient,
                    "digest":row["token_digest"],"token":token}

    def deliver_one(self, send=None):
        if not self.available(): return "disabled"
        # Validar configuração antes de consumir a fila. Falhas não vazam valores.
        if send is None:
            config=SMTPConfig.from_env(self.env)
            config.validate()
            send=SMTPService(config).send
        item=self.claim()
        if item is None: return "idle"
        if item.get("cancelled"): return "cancelled"
        if item.get("failed"): return "failed"
        origin=configured_origin(self.env["MENSAGERIA_PUBLIC_BASE_URL"])
        link=origin+"/admin/redefinir-senha?token="+item["token"]
        body=("Foi solicitada uma redefinição de senha para sua conta na Conasems Mensageria.\n\n"
              "Para criar uma nova senha, acesse:\n"+link+"\n\n"
              "O link é de uso único e expira 15 minutos após a solicitação. "
              "O MFA continua obrigatório quando aplicável.\n"
              "Se não solicitou, ignore este e-mail e contate a administração se necessário.")
        try:
            result=send(item["recipient"],"Conasems Mensageria — recuperação de senha",body)
            state="sent" if result.get("status")=="aceito" else "uncertain"
        except EmailError as exc:
            state="uncertain" if exc.uncertain else "failed"
        except Exception:
            # Não fazer retry nem imprimir exceções que poderiam conter o link.
            state="uncertain"
        with self.db(True) as c:
            changed=c.execute("""UPDATE admin_password_resets SET state=?,
                                 token_digest=CASE WHEN ?='failed' THEN NULL ELSE token_digest END
                                 WHERE user_id=? AND token_digest=? AND state='sending'""",
                              (state,state,item["user_id"],item["digest"])).rowcount
            if changed:
                self.audit(c,"password_reset_delivery","success" if state=="sent" else "failure",
                           item["user_id"],item["username"])
        return state

    def lookup(self,c,token,t):
        if (not self.available() or not isinstance(token,str) or not TOKEN.fullmatch(token)
                or recovery_hold.active(c)): return None
        return c.execute("""SELECT r.*,u.username,u.active,u.session_version AS current_version
                          FROM admin_password_resets r JOIN admin_users u ON u.id=r.user_id
                          WHERE r.token_digest=? AND r.expires_at>? AND u.active=1
                          AND r.session_version=u.session_version AND r.state IN ('sending','sent','uncertain')""",
                         (self.digest(token),t)).fetchone()

    def valid(self,token):
        if not self.available(): return False
        with self.db() as c:
            return bool(self.lookup(c,token,int(self.clock())))

    def consume(self,token,password,confirmation,ip=None):
        if not self.available(): return False
        with self.db(True) as c:
            t=int(self.clock())
            if recovery_hold.active(c) or not self.bounded(c,"consume",ip,t,10,60):
                return False
            if not self.lookup(c,token,t): return False
        if not isinstance(password,str) or password!=confirmation or not 12<=len(password)<=128:
            raise MensageriaError("Informe uma senha de 12 a 128 caracteres e confirme-a.")
        hashed=self.hash_password(password)
        # Hash caro fora do lock; verificar de novo versão, estado e prazo.
        with self.db(True) as c:
            row=self.lookup(c,token,int(self.clock()))
            if not row: return False
            c.execute("UPDATE admin_users SET password_hash=?,session_version=session_version+1,updated_at=? WHERE id=?",
                      (hashed,now(),row["user_id"]))
            c.execute("DELETE FROM admin_sessions WHERE user_id=?",(row["user_id"],))
            c.execute("DELETE FROM admin_mfa_challenges WHERE user_id=?",(row["user_id"],))
            c.execute("DELETE FROM admin_login_limits WHERE username=?",(row["username"],))
            c.execute("UPDATE admin_password_resets SET state='used',token_digest=NULL,sealed_token=NULL WHERE user_id=?",
                      (row["user_id"],))
            # Não alterar fatores, códigos de recuperação, tentativas ou resets MFA.
            self.audit(c,"password_reset_complete","success",row["user_id"],row["username"],ip)
            return True
