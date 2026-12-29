"""TOTP, recuperação e autorização de sessões administrativas.

A senha inicia apenas um desafio; somente o segundo fator confirmado permite
emitir uma identidade de sessão com MFA. SQLite serializa consumo e tentativas.
"""
import base64
import hashlib
import hmac
import json
import os
import re
import secrets
import stat
import struct
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote, urlencode

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from ..exceptions import MensageriaError
from ..storage import get_connection, get_db_path

CHALLENGE_SECONDS = 300
RESET_SECONDS = 900
WINDOW = 900
MAX_FAILURES = 5
ISSUER = "Conasems Mensageria"
TOKEN_RE = re.compile(r"[A-Za-z0-9_-]{43}")
RECOVERY_RE = re.compile(r"[A-Z2-7]{26}")
ERROR = "Código inválido, expirado ou acesso temporariamente bloqueado."


def required(role):
    # Perfis desconhecidos também não são isentos.
    return role != "viewer"


def key_path():
    return Path(os.environ.get("MENSAGERIA_ADMIN_MFA_KEY_FILE") or
                get_db_path().parent / ".admin_mfa.key")


def read_key(path=None):
    path = Path(path) if path is not None else key_path()
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as f:
            st = os.fstat(f.fileno())
            if not stat.S_ISREG(st.st_mode) or st.st_mode & 0o077 or st.st_uid != os.geteuid():
                raise ValueError("permissões")
            value = f.read(33)
        if len(value) != 32:
            raise ValueError("tamanho")
        return value
    except (OSError, ValueError) as exc:
        raise MensageriaError("Chave MFA indisponível. Contate a administração.") from exc


def prepare_key(conn, path=None):
    """Criação única, sem imprimir a chave. Nunca substituir chave existente."""
    path = Path(path) if path is not None else key_path()
    if path.exists() or path.is_symlink():
        read_key(path)
        return False
    for table in ("admin_mfa_factors", "admin_mfa_recovery", "admin_mfa_challenges", "admin_mfa_resets"):
        if conn.execute(f"SELECT 1 FROM {table} LIMIT 1").fetchone():
            raise MensageriaError("Há registros MFA, mas a chave está ausente. Restaure a chave original.")
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, "wb") as f:
            f.write(secrets.token_bytes(32))
            f.flush()
            os.fsync(f.fileno())
    except OSError as exc:
        raise MensageriaError("Não foi possível criar a chave MFA. Verifique as permissões.") from exc
    read_key(path)
    return True


def derived(key, label):
    if len(key) != 32:
        raise MensageriaError("Chave MFA inválida.")
    return hmac.digest(key, b"conasems-mfa-v1:" + label, "sha256")


def _aad(user_id):
    return f"conasems-mfa-v1:{user_id}".encode("ascii")


def seal(key, user_id, secret):
    nonce = secrets.token_bytes(12)
    ciphertext = AESGCM(derived(key, b"encryption")).encrypt(nonce, secret.encode("ascii"), _aad(user_id))
    return base64.urlsafe_b64encode(nonce + ciphertext).decode("ascii")


def unseal(key, user_id, box):
    try:
        raw = base64.urlsafe_b64decode(box)
        return AESGCM(derived(key, b"encryption")).decrypt(raw[:12], raw[12:], _aad(user_id)).decode("ascii")
    except (ValueError, TypeError, InvalidTag) as exc:
        raise MensageriaError("Credencial MFA indisponível. Contate a administração.") from exc


def new_secret():
    return base64.b32encode(secrets.token_bytes(20)).decode("ascii")


def totp(secret, step, digits=6):
    """RFC 4226/6238, SHA-1 interoperável com apps TOTP; contador de 30 s."""
    key = base64.b32decode(secret, casefold=False)
    value = hmac.digest(key, struct.pack(">Q", step), "sha1")
    offset = value[-1] & 15
    number = struct.unpack(">I", value[offset:offset+4])[0] & 0x7fffffff
    return str(number % (10 ** digits)).zfill(digits)


def valid_step(secret, code, now, last_step):
    if not isinstance(code, str) or not re.fullmatch(r"[0-9]{6}", code):
        return None
    current = now // 30
    # Aceita até 30 s de diferença de relógio, nunca reaproveitando um contador.
    matches = [step for step in (current,current-1,current+1)
               if step >= 0 and hmac.compare_digest(totp(secret,step),code)]
    # Uma rara colisão entre contadores adjacentes também não permite replay.
    return matches[0] if matches and min(matches)>last_step else None


def provisioning_uri(username, secret):
    label = quote(f"{ISSUER}:{username}", safe="")
    return f"otpauth://totp/{label}?" + urlencode({
        "secret": secret, "issuer": ISSUER, "algorithm": "SHA1", "digits": 6, "period": 30
    })


def token_digest(token):
    if not isinstance(token, str) or not TOKEN_RE.fullmatch(token):
        return None
    return hashlib.sha256(token.encode("ascii")).hexdigest()


def new_recovery():
    raw = base64.b32encode(secrets.token_bytes(16)).decode("ascii").rstrip("=")
    return "-".join(raw[i:i+5] for i in range(0, len(raw), 5))


def normalized_recovery(code):
    if not isinstance(code, str) or len(code) > 64 or not code.isascii():
        return None
    raw = code.upper().replace("-", "").replace(" ", "")
    return raw if RECOVERY_RE.fullmatch(raw) else None


def recovery_digest(key, user_id, code, *, reset=False):
    raw = normalized_recovery(code)
    if raw is None:
        return None
    label = b"reset" if reset else b"recovery"
    return hmac.digest(derived(key, label), _aad(user_id) + b":" + raw.encode("ascii"), "sha256").hex()


def _public(user):
    data = dict(user)
    data.pop("password_hash", None)
    return data


def _account(conn, user_id):
    return conn.execute("SELECT * FROM admin_users WHERE id=? AND active=1", (user_id,)).fetchone()


def _factor(conn, user_id):
    return conn.execute("SELECT * FROM admin_mfa_factors WHERE user_id=?", (user_id,)).fetchone()


def _reset(conn, user_id):
    return conn.execute("SELECT * FROM admin_mfa_resets WHERE user_id=?", (user_id,)).fetchone()


def _password_locked(conn, username, now):
    row = conn.execute("SELECT locked_until FROM admin_login_limits WHERE username=?", (username,)).fetchone()
    return bool(row and row[0] and datetime.fromisoformat(row[0]).timestamp() > now)


def _limit(conn, user_id):
    return conn.execute("SELECT * FROM admin_mfa_attempts WHERE user_id=?", (user_id,)).fetchone()


def _blocked(conn, user_id, now):
    row = _limit(conn, user_id)
    return bool(row and row["locked_until"] and row["locked_until"] > now)


def _failure(conn, user_id, now):
    row = _limit(conn, user_id)
    failures = [] if not row or row["locked_until"] else json.loads(row["failure_times"])
    failures = [stamp for stamp in failures if now - WINDOW < stamp <= now][-MAX_FAILURES:] + [now]
    lock = now + WINDOW if len(failures) >= MAX_FAILURES else None
    conn.execute("""INSERT INTO admin_mfa_attempts(user_id,failure_times,locked_until) VALUES(?,?,?)
        ON CONFLICT(user_id) DO UPDATE SET failure_times=excluded.failure_times,
        locked_until=excluded.locked_until""", (user_id,json.dumps(failures),lock))
    return lock


class MFAService:
    def __init__(self, audit, *, connect=get_connection, key=read_key, clock=time.time):
        self.audit = audit
        self.connect = connect
        self.key = key
        self.clock = clock

    @contextmanager
    def transaction(self):
        conn = self.connect()
        try:
            conn.execute("PRAGMA foreign_keys=ON")
            conn.execute("BEGIN IMMEDIATE")
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def _audit(self, conn, user, action, outcome, ip=None, details=None):
        self.audit(conn, action=action, outcome=outcome, user_id=user["id"],
                   username=user["username"], ip_address=ip, details=details)

    def _complete(self, conn, user, now, ip, verified):
        stamp = datetime.fromtimestamp(now, timezone.utc).isoformat()
        conn.execute("UPDATE admin_users SET last_login_at=? WHERE id=?", (stamp,user["id"]))
        self._audit(conn,user,"login","success",ip,{"mfa": verified})
        data = _public(user)
        data["last_login_at"] = stamp
        return data

    def session_user(self, user_id, version, verified):
        """Validação central do identificador assinado pelo Flask a cada requisição."""
        conn = self.connect()
        try:
            # Snapshot único para conta e política MFA.
            row = conn.execute("""SELECT u.*, EXISTS(SELECT 1 FROM admin_mfa_factors f WHERE f.user_id=u.id) AS enrolled,
                EXISTS(SELECT 1 FROM admin_mfa_resets r WHERE r.user_id=u.id) AS reset_pending
                FROM admin_users u WHERE u.id=? AND u.active=1 AND u.session_version=?""",
                (user_id,version)).fetchone()
            if not row or row["reset_pending"]:
                return None
            has_factor = bool(row["enrolled"])
            if required(row["role"]) or has_factor:
                if not (verified and has_factor):
                    return None
            elif verified:
                return None
            return _public(row)
        finally:
            conn.close()

    def start(self, data, ip=None, *, force_setup=False):
        """Somente após a validação da senha na mesma requisição."""
        now = int(self.clock())
        with self.transaction() as conn:
            user = _account(conn,data["id"])
            if not user or user["session_version"] != data["session_version"] or _password_locked(conn,user["username"],now):
                return None
            i = user["id"]
            factor = _factor(conn,i)
            reset = _reset(conn,i)
            if not (required(user["role"]) or factor or reset or force_setup):
                return {"user": self._complete(conn,user,now,ip,False), "verified":False}
            if _blocked(conn,i,now):
                self._audit(conn,user,"mfa","blocked",ip)
                return None
            if reset and reset["expires_at"] <= now:
                return None  # Não liberar acesso se a autorização de recadastro venceu.
            key = self.key()  # Falhar fechado se a chave não estiver disponível.
            token = secrets.token_urlsafe(32)
            purpose = "verify" if factor else "setup"
            box = None if factor else seal(key,i,new_secret())
            conn.execute("DELETE FROM admin_mfa_challenges WHERE expires_at<=?", (now,))
            conn.execute("""INSERT INTO admin_mfa_challenges(user_id,token_hash,session_version,purpose,secret_box,expires_at)
                VALUES(?,?,?,?,?,?) ON CONFLICT(user_id) DO UPDATE SET token_hash=excluded.token_hash,
                session_version=excluded.session_version,purpose=excluded.purpose,
                secret_box=excluded.secret_box,expires_at=excluded.expires_at""",
                (i,token_digest(token),user["session_version"],purpose,box,now+CHALLENGE_SECONDS))
            self._audit(conn,user,"mfa_challenge","success",ip,{"setup":purpose=="setup"})
            return {"token":token}

    def _challenge(self, conn, token, now):
        digest = token_digest(token)
        if digest is None:
            return None,None
        ch = conn.execute("SELECT * FROM admin_mfa_challenges WHERE token_hash=? AND expires_at>?",
                          (digest,now)).fetchone()
        if not ch:
            return None,None
        user = _account(conn,ch["user_id"])
        if not user or user["session_version"] != ch["session_version"]:
            return None,None
        if _password_locked(conn,user["username"],now) or _blocked(conn,user["id"],now):
            return None,None
        return ch,user

    def inspect(self, token):
        now = int(self.clock())
        conn = self.connect()
        try:
            # Leitura consistente: não revelar segredo de desafio que não está mais autorizado.
            conn.execute("BEGIN")
            ch,user = self._challenge(conn,token,now)
            if not ch:
                return None
            reset = _reset(conn,user["id"])
            factor = _factor(conn,user["id"])
            if reset and reset["expires_at"] <= now:
                return None
            if (ch["purpose"]=="setup") != (factor is None):
                return None
            data = {"setup":ch["purpose"]=="setup", "reset":bool(reset), "username":user["username"]}
            if data["setup"]:
                data["secret"] = unseal(self.key(),user["id"],ch["secret_box"])
            return data
        finally:
            conn.close()

    def cancel(self, token):
        digest = token_digest(token)
        if digest:
            with self.transaction() as conn:
                conn.execute("DELETE FROM admin_mfa_challenges WHERE token_hash=?", (digest,))

    def finish(self, token, code, reset_code="", ip=None):
        now = int(self.clock())
        with self.transaction() as conn:
            ch,user = self._challenge(conn,token,now)
            if not ch:
                return None
            i = user["id"]
            factor, reset = _factor(conn,i), _reset(conn,i)
            setup = ch["purpose"]=="setup"
            if setup != (factor is None) or (reset and (not setup or reset["expires_at"]<=now)):
                return None
            key = self.key()
            step, recovery, reset_ok = None,None,True
            if setup:
                secret = unseal(key,i,ch["secret_box"])
                step = valid_step(secret,code,now,-1)
                if reset:
                    supplied = recovery_digest(key,i,reset_code,reset=True)
                    reset_ok = bool(supplied and hmac.compare_digest(supplied,reset["digest"]))
            else:
                secret = unseal(key,i,factor["secret_box"])
                step = valid_step(secret,code,now,factor["last_step"])
                if step is None:
                    digest = recovery_digest(key,i,code)
                    if digest and conn.execute("SELECT 1 FROM admin_mfa_recovery WHERE user_id=? AND digest=?",
                                               (i,digest)).fetchone():
                        recovery = digest
            if not reset_ok or (step is None and recovery is None):
                deadline = _failure(conn,i,now)
                self._audit(conn,user,"mfa","failed",ip)
                if deadline:
                    self._audit(conn,user,"mfa_lock","blocked",ip)
                    conn.execute("DELETE FROM admin_mfa_challenges WHERE user_id=?", (i,))
                return None

            codes = []
            if setup:
                codes = [new_recovery() for _ in range(10)]
                conn.execute("INSERT INTO admin_mfa_factors(user_id,secret_box,last_step,created_at) VALUES(?,?,?,?)",
                             (i,ch["secret_box"],step,now))
                conn.executemany("INSERT INTO admin_mfa_recovery(user_id,digest) VALUES(?,?)",
                                 [(i,recovery_digest(key,i,c)) for c in codes])
                conn.execute("DELETE FROM admin_mfa_resets WHERE user_id=?", (i,))
                # Também invalida sessões antigas de um perfil de consulta que optou pelo MFA.
                conn.execute("UPDATE admin_users SET session_version=session_version+1 WHERE id=?", (i,))
                user = _account(conn,i)
                self._audit(conn,user,"mfa_enroll","success",ip)
            elif recovery:
                conn.execute("DELETE FROM admin_mfa_recovery WHERE user_id=? AND digest=?", (i,recovery))
                self._audit(conn,user,"mfa_recovery","success",ip)
            else:
                conn.execute("UPDATE admin_mfa_factors SET last_step=? WHERE user_id=?", (step,i))
            conn.execute("DELETE FROM admin_mfa_attempts WHERE user_id=?", (i,))
            conn.execute("DELETE FROM admin_mfa_challenges WHERE user_id=?", (i,))
            self._audit(conn,user,"mfa","success",ip)
            return {"user":self._complete(conn,user,now,ip,True), "verified":True,"codes":codes}

    def status(self, user_id=None):
        conn = self.connect()
        try:
            return [dict(row) for row in conn.execute("""SELECT u.id,u.username,u.role,u.active,
                EXISTS(SELECT 1 FROM admin_mfa_factors f WHERE f.user_id=u.id) AS enrolled,
                EXISTS(SELECT 1 FROM admin_mfa_resets r WHERE r.user_id=u.id) AS reset_pending,
                (SELECT COUNT(*) FROM admin_mfa_recovery c WHERE c.user_id=u.id) AS recovery_count,
                (SELECT locked_until FROM admin_mfa_attempts a WHERE a.user_id=u.id) AS locked_until
                FROM admin_users u WHERE (? IS NULL OR u.id=?) ORDER BY u.username""", (user_id,user_id))]
        finally:
            conn.close()

    def _replace_factor(self, conn, user, now, *, disable=False):
        """Chamar somente sob transação e após autorização do responsável."""
        i = user["id"]
        if disable and required(user["role"]):
            raise MensageriaError("MFA obrigatório para este perfil.")
        code = None if disable else new_recovery()
        digest = None if disable else recovery_digest(self.key(),i,code,reset=True)
        for table in ("admin_mfa_challenges","admin_mfa_recovery","admin_mfa_factors",
                      "admin_mfa_attempts","admin_mfa_resets"):
            conn.execute(f"DELETE FROM {table} WHERE user_id=?", (i,))
        if not disable:
            conn.execute("INSERT INTO admin_mfa_resets(user_id,digest,expires_at) VALUES(?,?,?)",
                         (i,digest,now+RESET_SECONDS))
        conn.execute("UPDATE admin_users SET session_version=session_version+1 WHERE id=?", (i,))
        return code

    def reset(self, username, operator, *, disable=False):
        """Operação exclusiva do terminal: não emite sessão nem altera senha ou perfil."""
        if not isinstance(operator,str) or not 1 <= len(operator.strip()) <= 100:
            raise MensageriaError("Informe o responsável.")
        now = int(self.clock())
        with self.transaction() as conn:
            user = conn.execute("SELECT * FROM admin_users WHERE username=? AND active=1",
                                (username.strip().lower(),)).fetchone()
            if not user:
                raise MensageriaError("Usuário ativo não encontrado.")
            i = user["id"]
            code = self._replace_factor(conn,user,now,disable=disable)
            self.audit(conn, action="mfa_disable" if disable else "mfa_reset",outcome="success",
                       user_id=i, username=operator.strip(),details={"target_user_id":i})
            return {"username":user["username"],"code":code,"expires_in":RESET_SECONDS if code else None}
