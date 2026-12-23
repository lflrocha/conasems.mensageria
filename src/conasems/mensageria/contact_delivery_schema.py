"""Esquema aditivo de qualidade de entrega; o consentimento permanece independente."""
STATEMENTS = (
    """CREATE TABLE IF NOT EXISTS contact_delivery_health (
        contact_id INTEGER PRIMARY KEY REFERENCES contacts(id) ON DELETE RESTRICT,
        outbound INTEGER NOT NULL DEFAULT 0,
        delivered INTEGER NOT NULL DEFAULT 0,
        read_count INTEGER NOT NULL DEFAULT 0,
        failed INTEGER NOT NULL DEFAULT 0,
        delivery_failures INTEGER NOT NULL DEFAULT 0,
        consecutive_failures INTEGER NOT NULL DEFAULT 0,
        last_delivery_at TEXT,
        last_failure_at TEXT,
        block_kind TEXT CHECK(block_kind IN ('error','manual')),
        blocked_at TEXT,
        block_reason TEXT,
        updated_at TEXT NOT NULL
    )""",
    """CREATE INDEX IF NOT EXISTS idx_contact_delivery_block ON contact_delivery_health(block_kind)""",
)
DDL = "\n"+";\n".join(STATEMENTS)+";\n"
