"""Tabelas adicionais de recuperação de senha; migração aditiva."""
DDL = """
CREATE TABLE IF NOT EXISTS admin_password_resets (
    user_id INTEGER PRIMARY KEY REFERENCES admin_users(id) ON DELETE CASCADE,
    session_version INTEGER NOT NULL,
    token_digest TEXT UNIQUE,
    sealed_token TEXT,
    requested_at INTEGER NOT NULL,
    expires_at INTEGER NOT NULL,
    state TEXT NOT NULL CHECK(state IN ('queued','sending','sent','uncertain','failed','used','cancelled'))
);
CREATE INDEX IF NOT EXISTS idx_admin_password_resets_queue
    ON admin_password_resets(state, requested_at);
CREATE TABLE IF NOT EXISTS admin_password_reset_limits (
    scope TEXT NOT NULL,
    window INTEGER NOT NULL,
    count INTEGER NOT NULL CHECK(count>0),
    PRIMARY KEY(scope,window)
);
"""
TABLES = ("admin_password_resets", "admin_password_reset_limits")


def missing_tables(conn):
    present = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    return sorted(set(TABLES) - present)


def migrate(conn):
    missing = missing_tables(conn)
    for statement in DDL.split(";"):
        if statement.strip():
            conn.execute(statement)
    return missing
