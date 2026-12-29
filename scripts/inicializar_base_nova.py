#!/usr/bin/env python3
"""Inicializa somente um SQLite inexistente, sem comunicação com a Meta."""
import argparse
import json
import os
from pathlib import Path
import sqlite3
import stat

# Além do schema principal, as migrações aditivas abaixo fazem parte da
# base inicial. Não executar importação de histórico nem bootstrap de cota.
REQUIRED_EXTRA = {
    "messaging_limit_snapshots", "messaging_quota_events", "messaging_quota_bootstrap",
    "occurrence_reviews", "financial_monthly_reconciliations",
    "contact_delivery_health", "contact_delivery_actions",
    "admin_reply_permissions", "admin_sessions", "admin_login_limits",
    "admin_mfa_factors", "campaign_retry_sets", "financial_collection_budgets",
    "contact_aliases", "inbox_replies", "admin_password_resets", "admin_password_reset_limits", "admin_mfa_reset_notices",
}
EMPTY_TABLES = (
    "contacts", "messages", "campaigns", "campaign_recipients", "campaign_collections",
    "webhook_events", "financial_ledger", "financial_rates", "financial_monthly_budgets",
    "admin_users", "admin_sessions", "messaging_quota_events", "messaging_quota_bootstrap",
    "templates", "occurrence_reviews", "admin_mfa_factors", "admin_password_resets", "admin_password_reset_limits", "admin_mfa_reset_notices",
)


def initialize_new(db):
    os.umask(0o077)
    db = Path(db)
    if not db.is_absolute() or db.parent.resolve() != db.parent:
        raise ValueError("Informe caminho absoluto sem links simbólicos.")
    parent = db.parent.lstat()
    if (not stat.S_ISDIR(parent.st_mode) or parent.st_uid != os.geteuid()
            or parent.st_mode & 0o077):
        raise ValueError("O diretório do banco deve ser privado (700), do usuário executor.")
    key = db.parent / ".admin_mfa.key"
    for f in (db, key, *(Path(str(db)+s) for s in ("-wal", "-shm", "-journal"))):
        if f.exists() or f.is_symlink():
            raise ValueError("Existe banco, chave ou arquivo auxiliar. Não inicializar.")
    # Não permitir .env da produção, mesmo ao rodar testes no servidor.
    if any(k.startswith("META_") and v for k,v in os.environ.items()):
        raise ValueError("Remova as variáveis Meta do ambiente de inicialização.")
    os.environ["PYTHON_DOTENV_DISABLED"] = "1"
    os.environ["MENSAGERIA_DB_PATH"] = str(db)
    os.environ["MENSAGERIA_ADMIN_MFA_KEY_FILE"] = str(key)

    from conasems.mensageria.storage import init_db, get_connection, get_db_path
    from conasems.mensageria.database import initialize
    from conasems.mensageria.limits_schema import migrate as limits
    from conasems.mensageria.services.messaging_quota import migrate as quota
    from conasems.mensageria.user_permissions_schema import DDL as permissions
    from conasems.mensageria.campaign_collections_schema import create_schema as collections
    from conasems.mensageria.monthly_billing_schema import create_schema as billing
    from conasems.mensageria.services.contact_corrections import migrate as corrections
    from conasems.mensageria.services.campaign_retries import migrate as retries
    from conasems.mensageria.services.occurrences import migrate as occurrences
    from conasems.mensageria.services.login_protection import migrate_schema as login
    from conasems.mensageria.mfa_schema import migrate as mfa_schema
    from conasems.mensageria.session_schema import migrate as sessions
    from conasems.mensageria.services.mfa import prepare_key, read_key
    from backup_mensageria import REQUIRED, inspect_db
    if get_db_path() != db:
        raise ValueError("Banco selecionado diverge do caminho solicitado.")
    # Reserva exclusiva para impedir inicialização concorrente ou substituição.
    fd = os.open(db, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    os.close(fd)
    init_db()
    initialize()
    limits()
    quota()
    corrections()
    retries()
    conn = get_connection()
    try:
        conn.execute("PRAGMA foreign_keys=ON")
        conn.executescript(permissions)
        conn.execute("BEGIN IMMEDIATE")
        for step in (collections, billing, occurrences, login, mfa_schema, sessions):
            step(conn)
        tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        missing = (REQUIRED | REQUIRED_EXTRA) - tables
        if missing:
            raise ValueError("Esquema inicial incompleto: " + ", ".join(sorted(missing)))
        for table in EMPTY_TABLES:
            if conn.execute("SELECT 1 FROM " + table + " LIMIT 1").fetchone():
                raise ValueError("Inicialização não criou banco vazio.")
        if not prepare_key(conn, key) or len(read_key(key)) != 32:
            raise ValueError("Chave MFA nova não criada.")
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    finally:
        conn.close()
    counts = inspect_db(db)
    return {"integridade":"ok", "tabelas":len(tables), "contagens":counts,
            "mfa_criada":True, "capacidade_inicializada":False}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--banco", required=True, type=Path)
    p.add_argument("--confirmar", action="store_true", required=True)
    args = p.parse_args()
    try:
        print(json.dumps(initialize_new(args.banco),ensure_ascii=False,indent=2))
    except Exception as exc:
        # Falha bloqueante: não apagar um SQLite parcialmente criado.
        print("Inicialização interrompida: " + type(exc).__name__, file=__import__("sys").stderr)
        print("Não reinicialize nem inicie serviços; revise a instalação incompleta.",file=__import__("sys").stderr)
        return 1
    return 0

if __name__=="__main__":
    raise SystemExit(main())
