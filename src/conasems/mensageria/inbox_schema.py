DDL = """
CREATE TABLE IF NOT EXISTS inbox_message_reads (
    message_id INTEGER PRIMARY KEY,
    user_id INTEGER NOT NULL,
    read_at TEXT NOT NULL,
    FOREIGN KEY(message_id) REFERENCES messages(id) ON DELETE CASCADE,
    FOREIGN KEY(user_id) REFERENCES admin_users(id)
);
CREATE INDEX IF NOT EXISTS idx_inbox_inbound_contact
    ON messages(contact_id, id) WHERE direction = 'inbound';
"""
