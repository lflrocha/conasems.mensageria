
FINANCIAL_SCHEMA = """

CREATE TABLE IF NOT EXISTS financial_rates (
    id INTEGER PRIMARY KEY AUTOINCREMENT,

    category TEXT NOT NULL CHECK (
        category IN (
            'UTILITY',
            'MARKETING',
            'AUTHENTICATION'
        )
    ),

    country TEXT NOT NULL DEFAULT 'BR',
    currency TEXT NOT NULL DEFAULT 'BRL',

    amount_micros INTEGER NOT NULL
        CHECK (amount_micros >= 0),

    effective_from TEXT NOT NULL,

    source TEXT NOT NULL,
    created_by TEXT NOT NULL,
    created_at TEXT NOT NULL,

    UNIQUE (
        category,
        country,
        currency,
        effective_from
    )
);


CREATE TABLE IF NOT EXISTS financial_monthly_budgets (

    id INTEGER PRIMARY KEY AUTOINCREMENT,

    month TEXT NOT NULL,
    currency TEXT NOT NULL DEFAULT 'BRL',

    limit_micros INTEGER NOT NULL
        CHECK (limit_micros >= 0),

    approved_by TEXT NOT NULL,
    reason TEXT NOT NULL,

    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,

    UNIQUE (month, currency)
);


CREATE TABLE IF NOT EXISTS financial_campaign_budgets (

    id INTEGER PRIMARY KEY AUTOINCREMENT,

    campaign_id INTEGER NOT NULL UNIQUE,

    currency TEXT NOT NULL DEFAULT 'BRL',

    limit_micros INTEGER NOT NULL
        CHECK (limit_micros >= 0),

    approved_by TEXT NOT NULL,
    reason TEXT NOT NULL,

    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,

    FOREIGN KEY (campaign_id)
        REFERENCES campaigns(id)
);


CREATE TABLE IF NOT EXISTS financial_ledger (

    id INTEGER PRIMARY KEY AUTOINCREMENT,

    campaign_id INTEGER NOT NULL,
    recipient_id INTEGER NOT NULL UNIQUE,

    message_id INTEGER UNIQUE,
    rate_id INTEGER NOT NULL,

    category TEXT NOT NULL,
    country TEXT NOT NULL DEFAULT 'BR',
    currency TEXT NOT NULL DEFAULT 'BRL',

    accounting_month TEXT NOT NULL,

    estimated_micros INTEGER NOT NULL
        CHECK (estimated_micros >= 0),

    confirmed_micros INTEGER
        CHECK (confirmed_micros >= 0),

    status TEXT NOT NULL CHECK (
        status IN (
            'reserved',
            'estimated',
            'confirmed',
            'released',
            'uncertain'
        )
    ),

    billing_reference TEXT,
    notes TEXT,

    reserved_at TEXT NOT NULL,
    confirmed_at TEXT,
    updated_at TEXT NOT NULL,

    FOREIGN KEY (campaign_id)
        REFERENCES campaigns(id),

    FOREIGN KEY (recipient_id)
        REFERENCES campaign_recipients(id),

    FOREIGN KEY (message_id)
        REFERENCES messages(id),

    FOREIGN KEY (rate_id)
        REFERENCES financial_rates(id)
);


CREATE INDEX IF NOT EXISTS
    idx_financial_rates_lookup

ON financial_rates (
    category,
    country,
    currency,
    effective_from
);


CREATE INDEX IF NOT EXISTS
    idx_financial_ledger_campaign

ON financial_ledger (
    campaign_id,
    status
);


CREATE INDEX IF NOT EXISTS
    idx_financial_ledger_month

ON financial_ledger (
    accounting_month,
    currency,
    status
);


CREATE TABLE IF NOT EXISTS financial_audit (

    id INTEGER PRIMARY KEY AUTOINCREMENT,

    action TEXT NOT NULL,
    entity_type TEXT NOT NULL,
    entity_id INTEGER NOT NULL,

    previous_value TEXT,
    new_value TEXT,

    operator TEXT NOT NULL,
    reason TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS message_pricing (

    id INTEGER PRIMARY KEY AUTOINCREMENT,

    message_id INTEGER NOT NULL,
    message_status_id INTEGER NOT NULL UNIQUE,

    billable INTEGER CHECK (
        billable IN (0, 1)
    ),

    pricing_model TEXT,
    category TEXT,
    pricing_type TEXT,
    pricing_subtype TEXT,

    event_at TEXT NOT NULL,
    payload TEXT NOT NULL,
    created_at TEXT NOT NULL,

    FOREIGN KEY (message_id)
        REFERENCES messages(id),

    FOREIGN KEY (message_status_id)
        REFERENCES message_status(id)
);


CREATE INDEX IF NOT EXISTS
    idx_message_pricing_message

ON message_pricing(message_id, event_at);


CREATE INDEX IF NOT EXISTS
    idx_message_pricing_billable

ON message_pricing(billable);





"""

