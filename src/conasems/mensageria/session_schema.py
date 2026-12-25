"""Registro de sessões administrativas: apenas o hash do token é persistido."""
DDL = """
CREATE TABLE IF NOT EXISTS admin_sessions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL REFERENCES admin_users(id) ON DELETE CASCADE,
    token_hash TEXT NOT NULL UNIQUE,
    session_version INTEGER NOT NULL,
    mfa_verified INTEGER NOT NULL CHECK(mfa_verified IN (0,1)),
    created_at INTEGER NOT NULL,
    last_seen INTEGER NOT NULL,
    idle_seconds INTEGER NOT NULL,
    absolute_seconds INTEGER NOT NULL,
    ip_address TEXT
);
CREATE INDEX IF NOT EXISTS idx_admin_sessions_user ON admin_sessions(user_id);
CREATE INDEX IF NOT EXISTS idx_admin_sessions_created ON admin_sessions(created_at);
"""

def missing_tables(conn):
    return [] if conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='admin_sessions'"
    ).fetchone() else ["admin_sessions"]

def migrate(conn):
    missing = missing_tables(conn)
    for statement in DDL.split(";"):
        if statement.strip():
            conn.execute(statement)
    return missing
