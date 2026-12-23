"""Vínculo auditável entre tentativa de origem e único reprocessamento."""
STATEMENTS=(
    """CREATE TABLE IF NOT EXISTS campaign_retry_sets (
        campaign_id INTEGER PRIMARY KEY REFERENCES campaigns(id) ON DELETE RESTRICT,
        collection_id INTEGER NOT NULL REFERENCES campaign_collections(id),
        reason TEXT NOT NULL, created_by TEXT NOT NULL, created_at TEXT NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS campaign_retry_links (
        recipient_id INTEGER PRIMARY KEY REFERENCES campaign_recipients(id) ON DELETE CASCADE,
        source_recipient_id INTEGER NOT NULL UNIQUE REFERENCES campaign_recipients(id) ON DELETE RESTRICT,
        source_message_id INTEGER NOT NULL REFERENCES messages(id),
        source_error_code TEXT NOT NULL,
        source_error_event_id INTEGER NOT NULL REFERENCES message_status(id),
        source_phone TEXT NOT NULL,
        source_template_fingerprint TEXT NOT NULL,
        created_at TEXT NOT NULL
    )""",
)
DDL="\n"+";\n".join(STATEMENTS)+";\n"
