"""Histórico de intervenções de entregabilidade e substituições de telefone."""
STATEMENTS = (
    """CREATE TABLE IF NOT EXISTS contact_delivery_actions (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        contact_id INTEGER NOT NULL REFERENCES contacts(id),
        action TEXT NOT NULL CHECK(action IN ('block','reactivate','replace_phone')),
        reason_code TEXT NOT NULL,
        reason TEXT NOT NULL,
        previous_block TEXT,
        previous_reason TEXT,
        previous_blocked_at TEXT,
        previous_streak INTEGER NOT NULL,
        reset_message_id INTEGER,
        replacement_id INTEGER REFERENCES contacts(id),
        old_phone TEXT,
        new_phone TEXT,
        operator TEXT NOT NULL,
        operator_id INTEGER NOT NULL,
        created_at TEXT NOT NULL
    )""",
    """CREATE INDEX IF NOT EXISTS idx_delivery_actions_contact
        ON contact_delivery_actions(contact_id, id)""",
    """CREATE UNIQUE INDEX IF NOT EXISTS idx_delivery_actions_replacement
        ON contact_delivery_actions(contact_id) WHERE action='replace_phone'""",
    """CREATE UNIQUE INDEX IF NOT EXISTS idx_delivery_actions_replacement_id
        ON contact_delivery_actions(replacement_id) WHERE replacement_id IS NOT NULL""",
)
DDL = "\n"+";\n".join(STATEMENTS)+";\n"
