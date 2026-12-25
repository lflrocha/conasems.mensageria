"""Ciclo de incidentes e notificações, em banco independente da mensageria."""
from dataclasses import dataclass
from datetime import datetime, timezone
import fcntl
import os
from pathlib import Path
import sqlite3
import stat

from .smtp_service import EmailError, SMTPService


@dataclass(frozen=True)
class Observation:
    key: str
    label: str
    severity: str
    state: str
    detail: str


SCHEMA = """
CREATE TABLE IF NOT EXISTS checks (
    key TEXT PRIMARY KEY, label TEXT NOT NULL, severity TEXT NOT NULL,
    observed TEXT NOT NULL, detail TEXT NOT NULL, checked_at INTEGER NOT NULL,
    active INTEGER NOT NULL DEFAULT 0, bad_streak INTEGER NOT NULL DEFAULT 0,
    good_streak INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY, key TEXT NOT NULL, label TEXT NOT NULL,
    severity TEXT NOT NULL, transition TEXT NOT NULL, detail TEXT NOT NULL,
    occurred_at INTEGER NOT NULL, notification TEXT NOT NULL DEFAULT 'pending',
    attempts INTEGER NOT NULL DEFAULT 0, next_attempt INTEGER NOT NULL,
    message_id TEXT, notification_error TEXT
);
CREATE INDEX IF NOT EXISTS idx_events_pending ON events(notification,next_attempt,id);
"""


def private_dir(path):
    p = Path(path)
    s = p.lstat()
    if not stat.S_ISDIR(s.st_mode) or s.st_uid != os.geteuid() or s.st_mode & 0o077:
        raise ValueError("Diretório privado do monitor inválido.")
    return p


def state_connection(path, *, readonly=False):
    path = Path(path)
    private_dir(path.parent)
    if not path.exists() and not path.is_symlink() and not readonly:
        fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o600)
        os.close(fd)
    s = path.lstat()
    if (not stat.S_ISREG(s.st_mode) or s.st_uid != os.geteuid() or s.st_mode & 0o077
            or s.st_nlink != 1):
        raise ValueError("Banco privado do monitor inválido.")
    # O arquivo já foi criado exclusivamente no diretório privado. O escritor
    # usa caminho comum; a leitura exige URI mode=ro e query_only.
    conn = sqlite3.connect(path.resolve().as_uri()+"?mode=ro", uri=True, timeout=5) if readonly else sqlite3.connect(str(path.resolve()),timeout=5)
    conn.row_factory = sqlite3.Row
    if readonly:
        conn.execute("PRAGMA query_only=ON")
    else:
        conn.executescript(SCHEMA)
    return conn


def observe(conn, observations, now):
    """Incidentes críticos abrem na primeira evidência; demais após duas.
    Restabelecimento somente após duas observações normais consecutivas.
    Indisponibilidade da consulta não encerra incidente nem presume falha.
    """
    seen = set()
    for o in observations:
        if o.key in seen or o.state not in ("ok","problem","unknown","ignored"):
            raise ValueError("Observação inválida ou duplicada.")
        seen.add(o.key)
        existing = conn.execute("SELECT * FROM checks WHERE key=?", (o.key,)).fetchone()
        active = existing["active"] if existing else 0
        bad = (existing["bad_streak"] if existing else 0) + 1 if o.state == "problem" else 0
        good = (existing["good_streak"] if existing else 0) + 1 if o.state == "ok" else 0
        transition = None
        if not active and bad >= (1 if o.severity == "critica" else 2):
            active, transition = 1, "aberto"
        elif active and good >= 2:
            active, transition = 0, "restabelecido"
        conn.execute("""INSERT INTO checks(key,label,severity,observed,detail,checked_at,active,bad_streak,good_streak)
                        VALUES (?,?,?,?,?,?,?,?,?)
                        ON CONFLICT(key) DO UPDATE SET label=excluded.label,severity=excluded.severity,
                        observed=excluded.observed,detail=excluded.detail,checked_at=excluded.checked_at,
                        active=excluded.active,bad_streak=excluded.bad_streak,good_streak=excluded.good_streak""",
                     (o.key,o.label,o.severity,o.state,o.detail,now,active,min(bad,2),min(good,2)))
        if transition:
            conn.execute("""INSERT INTO events(key,label,severity,transition,detail,occurred_at,next_attempt)
                            VALUES(?,?,?,?,?,?,?)""",
                         (o.key,o.label,o.severity,transition,o.detail,now,now))


def format_email(rows):
    lines = ["Conasems Mensageria — monitoramento operacional", ""]
    for r in rows:
        stamp = datetime.fromtimestamp(r["occurred_at"], timezone.utc).isoformat(timespec="seconds")
        lines.extend([f"[{r['severity'].upper()}] {r['transition'].upper()} — {r['label']}",
                      r["detail"], f"Registro: {stamp}", ""])
    lines += ["Acesse https://mensageria.beat-ti.com.br para revisão.",
              "Este alerta contém apenas informações operacionais agregadas."]
    return "\n".join(lines)


def cycle(path, observations, *, recipient, now, send=None, blocked=False):
    """Um único processo por ciclo. Envia no máximo um resumo por execução.
    O estado 'sending' é persistido antes da rede; interrupções são incertas.
    """
    if blocked:
        return {"estado":"recuperacao_bloqueada","enviados":0}
    path = Path(path)
    private_dir(path.parent)
    lock = os.open(path.parent / ".monitor.lock", os.O_CREAT|os.O_RDWR|os.O_NOFOLLOW|os.O_NONBLOCK, 0o600)
    try:
        s = os.fstat(lock)
        if not stat.S_ISREG(s.st_mode) or s.st_uid != os.geteuid() or s.st_mode & 0o077 or s.st_nlink != 1:
            raise ValueError("Lock privado do monitor inválido.")
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return {"estado":"ocupado"}
        conn = state_connection(path)
        try:
            # Um processo anterior pode ter sido interrompido depois do aceite.
            with conn:
                conn.execute("""UPDATE events SET notification='uncertain',notification_error='interrompido'
                                WHERE notification='sending'""")
                observe(conn, observations, now)
            rows = conn.execute("""SELECT * FROM events WHERE notification='pending'
                                  AND next_attempt<=? ORDER BY id LIMIT 40""", (now,)).fetchall()
            if not rows:
                return {"estado":"ok","enviados":0}
            ids = [r["id"] for r in rows]
            marks = ",".join("?" for _ in ids)
            with conn:
                conn.execute(f"UPDATE events SET notification='sending',attempts=attempts+1 WHERE id IN ({marks})", ids)
            try:
                sender = send if send is not None else SMTPService().send
                receipt = sender(recipient, "Conasems Mensageria — alerta operacional", format_email(rows))
                if not isinstance(receipt, dict) or receipt.get("status") != "aceito":
                    raise EmailError("incerto","Resultado não confirmado.",uncertain=True)
                notification, error = "accepted", None
                identifier = receipt.get("message_id")
                if not isinstance(identifier,str) or len(identifier)>300:
                    identifier = None
            except EmailError as exc:
                # Os códigos são gerados internamente; nada do SMTP remoto é registrado.
                known = ("configuracao","credencial","desabilitado","tls","autenticacao","conexao","recusado")
                if exc.uncertain or exc.code not in known:
                    notification, error = "uncertain", "incerto"
                else:
                    notification, error = "pending", exc.code
                identifier = None
            except Exception:
                notification, error, identifier = "uncertain", "inesperado", None
            with conn:
                conn.execute(f"""UPDATE events SET notification=?,notification_error=?,message_id=?,
                                next_attempt=? WHERE id IN ({marks})""",
                             (notification,error,identifier,now+1800,*ids))
            return {"estado":"ok" if notification=="accepted" else notification,
                    "enviados":len(ids) if notification=="accepted" else 0,
                    "eventos_email":len(ids)}
        finally:
            conn.close()
    finally:
        os.close(lock)


def report(path, limit=50):
    path=Path(path)
    if not path.exists() and not path.is_symlink():
        return {"inicializado":False,"verificacoes":[],"historico":[]}
    conn=state_connection(path,readonly=True)
    try:
        checks=[dict(r) for r in conn.execute("SELECT * FROM checks ORDER BY active DESC,key")]
        events=[dict(r) for r in conn.execute("SELECT * FROM events ORDER BY id DESC LIMIT ?",(limit,))]
        counts={r[0]:r[1] for r in conn.execute("SELECT notification,COUNT(*) FROM events GROUP BY notification")}
        return {"inicializado":True,"verificacoes":checks,"notificacoes":counts,"historico":events}
    finally:
        conn.close()
