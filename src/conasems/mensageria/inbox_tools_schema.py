"""Respostas rápidas: textos internos, não são templates da Meta."""
DDL = """
CREATE TABLE IF NOT EXISTS inbox_quick_replies (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT NOT NULL,
    title_key TEXT NOT NULL UNIQUE,
    body TEXT NOT NULL,
    active INTEGER NOT NULL DEFAULT 1 CHECK(active IN (0,1)),
    version INTEGER NOT NULL DEFAULT 1 CHECK(version>0),
    updated_at TEXT NOT NULL,
    updated_by INTEGER REFERENCES admin_users(id) ON DELETE SET NULL
);
CREATE INDEX IF NOT EXISTS idx_inbox_replies_contact_created
    ON inbox_replies(contact_id, created_at);
"""
