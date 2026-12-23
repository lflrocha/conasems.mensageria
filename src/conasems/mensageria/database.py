from .storage import get_connection
from .financial_schema import FINANCIAL_SCHEMA
from .admin_schema import ADMIN_SCHEMA
from .groups_schema import GROUPS_SCHEMA
from .analytics_schema import DDL as ANALYTICS_SCHEMA
from .inbox_schema import DDL as INBOX_SCHEMA
from .inbox_workflow_schema import DDL as INBOX_WORKFLOW_SCHEMA
from .inbox_tools_schema import DDL as INBOX_TOOLS_SCHEMA
from .services.inbox_replies import DDL as INBOX_REPLIES_SCHEMA
from .campaign_collections_schema import DDL as COLLECTIONS_SCHEMA
from .contact_delivery_schema import DDL as CONTACT_DELIVERY_SCHEMA
from .contact_corrections_schema import DDL as CONTACT_CORRECTIONS_SCHEMA
from .retry_schema import DDL as RETRY_SCHEMA


SCHEMA = """

CREATE TABLE IF NOT EXISTS contacts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    wa_id TEXT NOT NULL UNIQUE,
    phone TEXT,
    name TEXT,
    opt_in INTEGER NOT NULL DEFAULT 0,
    opt_in_at TEXT,
    opt_out_at TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    wamid TEXT NOT NULL UNIQUE,
    contact_id INTEGER NOT NULL,
    direction TEXT NOT NULL
        CHECK(direction IN ('inbound', 'outbound')),
    message_type TEXT,
    template_name TEXT,
    body TEXT,
    status TEXT NOT NULL DEFAULT 'pending',
    status_at TEXT,
    event_at TEXT,
    payload TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,

    FOREIGN KEY (contact_id)
        REFERENCES contacts(id)
);

CREATE TABLE IF NOT EXISTS message_status (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    message_id INTEGER NOT NULL,
    status TEXT NOT NULL,
    event_at TEXT NOT NULL,
    error_code TEXT,
    error_message TEXT,
    payload TEXT,
    created_at TEXT NOT NULL,

    FOREIGN KEY (message_id)
        REFERENCES messages(id),

    UNIQUE (message_id, status, event_at)
);

CREATE TABLE IF NOT EXISTS templates (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    meta_id TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL,
    category TEXT,
    language TEXT,
    status TEXT,
    components TEXT,
    updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_messages_contact
    ON messages(contact_id);

CREATE INDEX IF NOT EXISTS idx_messages_status
    ON messages(status);

CREATE INDEX IF NOT EXISTS idx_messages_direction
    ON messages(direction);

CREATE INDEX IF NOT EXISTS idx_messages_created
    ON messages(created_at);

CREATE INDEX IF NOT EXISTS idx_message_status_message
    ON message_status(message_id);

CREATE INDEX IF NOT EXISTS idx_templates_name
    ON templates(name);

CREATE TABLE IF NOT EXISTS contact_consents (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    contact_id INTEGER NOT NULL,

    action TEXT NOT NULL
        CHECK(action IN ('opt_in', 'opt_out')),

    source TEXT NOT NULL,
    evidence TEXT,

    created_at TEXT NOT NULL,

    FOREIGN KEY (contact_id)
        REFERENCES contacts(id)
);

CREATE INDEX IF NOT EXISTS idx_contact_consents_contact
    ON contact_consents(contact_id);

CREATE INDEX IF NOT EXISTS idx_contacts_opt_in
    ON contacts(opt_in);

CREATE TABLE IF NOT EXISTS contact_aliases (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    contact_id INTEGER NOT NULL,
    alias TEXT NOT NULL UNIQUE,
    source TEXT NOT NULL,
    created_at TEXT NOT NULL,

    FOREIGN KEY (contact_id)
        REFERENCES contacts(id)
        ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_contact_aliases_contact
    ON contact_aliases(contact_id);

CREATE INDEX IF NOT EXISTS idx_contacts_phone
    ON contacts(phone);

CREATE TABLE IF NOT EXISTS contact_conflicts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,

    phone_contact_id INTEGER NOT NULL,
    wa_contact_id INTEGER NOT NULL,

    phone TEXT NOT NULL,
    wa_id TEXT NOT NULL,
    wamid TEXT NOT NULL UNIQUE,

    payload TEXT,

    status TEXT NOT NULL DEFAULT 'pending'
        CHECK(status IN (
            'pending',
            'resolved',
            'ignored'
        )),

    resolution TEXT,
    resolved_by TEXT,
    resolved_at TEXT,

    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_contact_conflicts_status
    ON contact_conflicts(status);

CREATE INDEX IF NOT EXISTS idx_contact_conflicts_phone
    ON contact_conflicts(phone);

CREATE INDEX IF NOT EXISTS idx_contact_conflicts_wa_id
    ON contact_conflicts(wa_id);

CREATE INDEX IF NOT EXISTS idx_contact_conflicts_phone_contact
    ON contact_conflicts(phone_contact_id);

CREATE INDEX IF NOT EXISTS idx_contact_conflicts_wa_contact
    ON contact_conflicts(wa_contact_id);


CREATE TABLE IF NOT EXISTS campaigns (
    id INTEGER PRIMARY KEY AUTOINCREMENT,

    name TEXT NOT NULL,
    description TEXT,

    template_name TEXT NOT NULL,
    language TEXT NOT NULL DEFAULT 'pt_BR',

    status TEXT NOT NULL DEFAULT 'draft'
        CHECK(status IN (
            'draft',
            'ready',
            'scheduled',
            'running',
            'paused',
            'completed',
            'cancelled',
            'failed'
        )),

    scheduled_at TEXT,
    started_at TEXT,
    finished_at TEXT,

    validated_at TEXT,
    template_fingerprint TEXT,
    validation_report TEXT,

    created_by TEXT NOT NULL,

    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_campaigns_status
    ON campaigns(status);

CREATE INDEX IF NOT EXISTS idx_campaigns_scheduled
    ON campaigns(scheduled_at);


CREATE TABLE IF NOT EXISTS campaign_recipients (
    id INTEGER PRIMARY KEY AUTOINCREMENT,

    campaign_id INTEGER NOT NULL,
    contact_id INTEGER NOT NULL,

    parameters TEXT NOT NULL DEFAULT '[]',

    status TEXT NOT NULL DEFAULT 'pending'
        CHECK(status IN (
            'pending',
            'queued',
            'processing',
            'accepted',
            'sent',
            'delivered',
            'read',
            'failed',
            'skipped',
            'cancelled',
            'uncertain'
        )),

    message_id INTEGER UNIQUE,

    attempts INTEGER NOT NULL DEFAULT 0,

    error_code TEXT,
    error_message TEXT,

    next_attempt_at TEXT,
    last_attempt_at TEXT,

    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,

    UNIQUE(campaign_id, contact_id),

    FOREIGN KEY (campaign_id)
        REFERENCES campaigns(id),

    FOREIGN KEY (contact_id)
        REFERENCES contacts(id),

    FOREIGN KEY (message_id)
        REFERENCES messages(id)
);

CREATE INDEX IF NOT EXISTS idx_campaign_recipients_campaign
    ON campaign_recipients(campaign_id);

CREATE INDEX IF NOT EXISTS idx_campaign_recipients_contact
    ON campaign_recipients(contact_id);

CREATE INDEX IF NOT EXISTS idx_campaign_recipients_status
    ON campaign_recipients(campaign_id, status);

CREATE INDEX IF NOT EXISTS idx_campaign_recipients_retry
    ON campaign_recipients(status, next_attempt_at);

CREATE TABLE IF NOT EXISTS dispatch_audit (
    id INTEGER PRIMARY KEY AUTOINCREMENT,

    campaign_id INTEGER NOT NULL,
    recipient_id INTEGER NOT NULL,

    action TEXT NOT NULL,

    previous_status TEXT,
    new_status TEXT,

    operator TEXT NOT NULL,
    reason TEXT NOT NULL,

    details TEXT,

    created_at TEXT NOT NULL,

    FOREIGN KEY (campaign_id)
        REFERENCES campaigns(id),

    FOREIGN KEY (recipient_id)
        REFERENCES campaign_recipients(id)
);

CREATE INDEX IF NOT EXISTS
    idx_dispatch_audit_campaign
ON dispatch_audit(campaign_id);

CREATE INDEX IF NOT EXISTS
    idx_dispatch_audit_recipient
ON dispatch_audit(recipient_id);

CREATE TABLE IF NOT EXISTS campaign_audit (
    id INTEGER PRIMARY KEY AUTOINCREMENT,

    campaign_id INTEGER NOT NULL,

    action TEXT NOT NULL,
    previous_status TEXT NOT NULL,
    new_status TEXT NOT NULL,

    operator TEXT NOT NULL,
    reason TEXT NOT NULL,

    details TEXT,
    created_at TEXT NOT NULL,

    FOREIGN KEY (campaign_id)
        REFERENCES campaigns(id)
);

CREATE INDEX IF NOT EXISTS
    idx_campaign_audit_campaign
ON campaign_audit(campaign_id);

"""
SCHEMA += FINANCIAL_SCHEMA
SCHEMA += ADMIN_SCHEMA
SCHEMA += GROUPS_SCHEMA
SCHEMA += ANALYTICS_SCHEMA
SCHEMA += INBOX_SCHEMA
SCHEMA += INBOX_WORKFLOW_SCHEMA
SCHEMA += INBOX_REPLIES_SCHEMA
SCHEMA += INBOX_TOOLS_SCHEMA
SCHEMA += COLLECTIONS_SCHEMA
SCHEMA += CONTACT_DELIVERY_SCHEMA
SCHEMA += CONTACT_CORRECTIONS_SCHEMA
SCHEMA += RETRY_SCHEMA


def initialize():

    conn = get_connection()

    try:

        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("PRAGMA journal_mode = WAL")

        conn.executescript(SCHEMA)
        conn.commit()

    finally:

        conn.close()
