"""Proteção persistente de autenticação, sem manter lock durante o scrypt."""
import ipaddress
import json
from datetime import datetime, timedelta, timezone

from ..exceptions import MensageriaError

MAX_FAILURES = 5
LOCK_MINUTES = 15
WINDOW = timedelta(minutes=LOCK_MINUTES)


def utc_now():
    return datetime.now(timezone.utc)


def trusted_client_ip(remote, header):
    """Confia em X-Real-IP somente no proxy local que sobrescreve o cabeçalho."""
    try:
        peer = ipaddress.ip_address(remote)
    except ValueError:
        return None
    if str(peer) in ("127.0.0.1", "::1") and header:
        try:
            if "%" not in header:
                return str(ipaddress.ip_address(header))
        except ValueError:
            pass
    return str(peer)


def migration_needed(conn):
    columns = {row[1] for row in conn.execute("PRAGMA table_info(admin_login_limits)")}
    if not columns:
        raise MensageriaError("Tabela admin_login_limits não encontrada.")
    return "failure_times" not in columns


def migrate_schema(conn):
    """Chamar dentro de transação de escrita; preserva linhas e locks existentes."""
    if migration_needed(conn):
        conn.execute("ALTER TABLE admin_login_limits ADD COLUMN failure_times TEXT")
        return True
    return False


def _user(conn, username):
    return conn.execute("SELECT * FROM admin_users WHERE username = ?", (username,)).fetchone()


def _limits(conn, username):
    return conn.execute("SELECT * FROM admin_login_limits WHERE username = ?", (username,)).fetchone()


def _locked(limits, now):
    return bool(limits and limits["locked_until"] and
                datetime.fromisoformat(limits["locked_until"]) > now)


def _recent(limits, now):
    if not limits or limits["locked_until"]:
        return []
    if limits["failure_times"] is None:
        # A versão anterior não armazenava os horários individuais.
        values = [limits["window_started_at"]] * min(MAX_FAILURES, max(0, limits["failures"]))
    else:
        values = json.loads(limits["failure_times"])
    timestamps = sorted(datetime.fromisoformat(value) for value in values)
    return [t for t in timestamps if now - WINDOW < t <= now][-MAX_FAILURES:]


def _identity(row):
    if row is None:
        return None
    return tuple(row[key] for key in ("id", "username", "password_hash", "active", "session_version"))


def authenticate(username, password, ip_address, *, connect, verify, dummy_hash, audit, clock=utc_now, primary_only=False):
    # Leia o estado e libere a conexão antes de executar a função cara.
    conn = connect()
    try:
        snapshot = _user(conn, username)
        was_locked = _locked(_limits(conn, username), clock())
    finally:
        conn.close()

    eligible = bool(snapshot and snapshot["active"] and not was_locked)
    valid = verify(snapshot["password_hash"] if eligible else dummy_hash, password)

    # Revalide sob lock curto: tentativas paralelas não podem ultrapassar
    # o bloqueio, nem autenticar uma senha que acabou de ser substituída.
    conn = connect()
    try:
        conn.execute("BEGIN IMMEDIATE")
        now = clock()
        user = _user(conn, username)
        limits = _limits(conn, username)
        fields = dict(user_id=user["id"] if user else None,
                      username=user["username"] if user else None,
                      ip_address=ip_address)
        if _locked(limits, now) or was_locked:
            audit(conn, action="login", outcome="blocked", **fields)
        elif not eligible or _identity(snapshot) != _identity(user):
            # Não gravar nomes desconhecidos nem penalizar outra versão da conta.
            audit(conn, action="login", outcome="failed", **fields)
        elif valid:
            conn.execute("DELETE FROM admin_login_limits WHERE username = ?", (username,))
            if not primary_only:
                conn.execute("UPDATE admin_users SET last_login_at = ? WHERE id = ?",
                             (now.isoformat(), user["id"]))
            audit(conn, action="login_password" if primary_only else "login", outcome="success", **fields)
            result = dict(user)
            if not primary_only:
                result["last_login_at"] = now.isoformat()
            result.pop("password_hash", None)
            conn.commit()
            return result
        else:
            recent = _recent(limits, now) + [now]
            deadline = (now + WINDOW).isoformat() if len(recent) >= MAX_FAILURES else None
            conn.execute("""
                INSERT INTO admin_login_limits
                    (username, failures, window_started_at, locked_until, failure_times)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(username) DO UPDATE SET
                    failures = excluded.failures,
                    window_started_at = excluded.window_started_at,
                    locked_until = excluded.locked_until,
                    failure_times = excluded.failure_times
            """, (username, len(recent), recent[0].isoformat(), deadline,
                  json.dumps([t.isoformat() for t in recent])))
            audit(conn, action="login", outcome="failed", **fields)
            if deadline:
                audit(conn, action="login_lock", outcome="blocked",
                      details={"quantity": len(recent), "locked_until": deadline}, **fields)
        conn.commit()
        return None
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def active_locks(conn, now):
    rows = conn.execute("""
        SELECT u.id AS user_id, u.username, l.failures, l.locked_until
        FROM admin_login_limits l JOIN admin_users u ON u.username = l.username
        WHERE u.active = 1 AND l.locked_until IS NOT NULL
        ORDER BY l.locked_until, u.username
    """)
    return [dict(row) for row in rows if _locked(row, now)]


def unlock_login(username, operator, *, connect, audit):
    if not isinstance(operator, str) or not 1 <= len(operator.strip()) <= 100:
        raise MensageriaError("Informe o responsável pela operação.")
    conn = connect()
    try:
        conn.execute("BEGIN IMMEDIATE")
        user = _user(conn, username)
        if not user:
            raise MensageriaError("Usuário não encontrado.")
        deleted = conn.execute("DELETE FROM admin_login_limits WHERE username = ?", (username,)).rowcount
        audit(conn, action="unlock_login", outcome="success",
              user_id=user["id"], username=operator.strip(),
              details={"target_user_id": user["id"], "quantity": deleted})
        conn.commit()
        return {"user_id": user["id"], "username": user["username"], "cleared": bool(deleted)}
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
