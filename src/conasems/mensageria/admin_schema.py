from .session_schema import DDL as SESSION_SCHEMA
from .password_reset_schema import DDL as PASSWORD_RESET_SCHEMA
from .mfa_schema import DDL as MFA_SCHEMA
from .user_permissions_schema import DDL as REPLY_PERMISSIONS_SCHEMA

ADMIN_SCHEMA = """

CREATE TABLE IF NOT EXISTS admin_users (

    id INTEGER PRIMARY KEY AUTOINCREMENT,

    username TEXT NOT NULL COLLATE NOCASE UNIQUE,
    name TEXT NOT NULL,
    email TEXT COLLATE NOCASE UNIQUE,

    password_hash TEXT NOT NULL,

    role TEXT NOT NULL CHECK (
        role IN (
            'admin',
            'manager',
            'operator',
            'viewer'
        )
    ),

    active INTEGER NOT NULL DEFAULT 1
        CHECK (active IN (0, 1)),

    session_version INTEGER NOT NULL DEFAULT 1,

    last_login_at TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);


CREATE TABLE IF NOT EXISTS admin_audit (

    id INTEGER PRIMARY KEY AUTOINCREMENT,

    user_id INTEGER,
    username TEXT,

    action TEXT NOT NULL,
    outcome TEXT NOT NULL,

    ip_address TEXT,
    details TEXT,

    created_at TEXT NOT NULL,

    FOREIGN KEY (user_id)
        REFERENCES admin_users(id)
);


CREATE INDEX IF NOT EXISTS
    idx_admin_audit_user

ON admin_audit(user_id, created_at);


CREATE INDEX IF NOT EXISTS
    idx_admin_audit_action

ON admin_audit(action, created_at);


CREATE TABLE IF NOT EXISTS admin_login_limits (

    username TEXT PRIMARY KEY COLLATE NOCASE,

    failures INTEGER NOT NULL DEFAULT 0,
    window_started_at TEXT NOT NULL,
    locked_until TEXT,
    failure_times TEXT

);

""" + REPLY_PERMISSIONS_SCHEMA + MFA_SCHEMA + SESSION_SCHEMA + PASSWORD_RESET_SCHEMA

