"""Estado administrativo de atendimento, independente de leitura e entrega."""
DDL = """
CREATE TABLE IF NOT EXISTS inbox_conversation_state (
    contact_id INTEGER PRIMARY KEY REFERENCES contacts(id) ON DELETE CASCADE,
    assigned_user_id INTEGER REFERENCES admin_users(id) ON DELETE SET NULL,
    resolved_through INTEGER NOT NULL DEFAULT 0 CHECK(resolved_through >= 0),
    version INTEGER NOT NULL DEFAULT 1 CHECK(version > 0),
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_inbox_conversation_assigned
    ON inbox_conversation_state(assigned_user_id);
"""
