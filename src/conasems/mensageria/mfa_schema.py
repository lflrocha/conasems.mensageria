"""Tabelas adicionais de autenticação: sem dados secretos em texto claro."""
DDL = """
CREATE TABLE IF NOT EXISTS admin_mfa_factors (
    user_id INTEGER PRIMARY KEY REFERENCES admin_users(id) ON DELETE CASCADE,
    secret_box TEXT NOT NULL,
    last_step INTEGER NOT NULL,
    created_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS admin_mfa_recovery (
    user_id INTEGER NOT NULL REFERENCES admin_users(id) ON DELETE CASCADE,
    digest TEXT NOT NULL,
    PRIMARY KEY (user_id, digest)
);
CREATE TABLE IF NOT EXISTS admin_mfa_challenges (
    user_id INTEGER PRIMARY KEY REFERENCES admin_users(id) ON DELETE CASCADE,
    token_hash TEXT NOT NULL UNIQUE,
    session_version INTEGER NOT NULL,
    purpose TEXT NOT NULL CHECK (purpose IN ('setup','verify')),
    secret_box TEXT,
    expires_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS admin_mfa_attempts (
    user_id INTEGER PRIMARY KEY REFERENCES admin_users(id) ON DELETE CASCADE,
    failure_times TEXT NOT NULL,
    locked_until INTEGER
);
CREATE TABLE IF NOT EXISTS admin_mfa_resets (
    user_id INTEGER PRIMARY KEY REFERENCES admin_users(id) ON DELETE CASCADE,
    digest TEXT NOT NULL,
    expires_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS admin_mfa_reset_notices (
    user_id INTEGER PRIMARY KEY REFERENCES admin_users(id) ON DELETE CASCADE,
    actor_id INTEGER NOT NULL REFERENCES admin_users(id),
    recipient TEXT NOT NULL,
    requested_at INTEGER NOT NULL
);
"""
TABLES = ("admin_mfa_factors", "admin_mfa_recovery", "admin_mfa_challenges",
          "admin_mfa_attempts", "admin_mfa_resets", "admin_mfa_reset_notices")


def missing_tables(conn):
    present = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    return sorted(set(TABLES) - present)


def migrate(conn):
    """DDL transacional; executar dentro de BEGIN IMMEDIATE."""
    missing = missing_tables(conn)
    for statement in DDL.split(";"):
        if statement.strip():
            conn.execute(statement)
    return missing
