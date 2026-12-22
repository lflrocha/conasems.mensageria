"""Camada de agrupamento; não substitui campaigns nem campaign_recipients."""
STATEMENTS = (
    """CREATE TABLE IF NOT EXISTS campaign_collections (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        collection_key TEXT NOT NULL UNIQUE,
        name TEXT NOT NULL,
        template_name TEXT NOT NULL,
        language TEXT NOT NULL,
        created_by TEXT NOT NULL,
        created_at TEXT NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS campaign_collection_sets (
        campaign_id INTEGER PRIMARY KEY REFERENCES campaigns(id) ON DELETE RESTRICT,
        collection_id INTEGER NOT NULL REFERENCES campaign_collections(id) ON DELETE RESTRICT,
        label TEXT NOT NULL,
        linked_by TEXT NOT NULL,
        linked_at TEXT NOT NULL
    )""",
    """CREATE INDEX IF NOT EXISTS idx_collection_sets_collection
       ON campaign_collection_sets(collection_id, campaign_id)""",
    """CREATE TABLE IF NOT EXISTS financial_collection_budgets (
        collection_id INTEGER PRIMARY KEY REFERENCES campaign_collections(id) ON DELETE RESTRICT,
        currency TEXT NOT NULL DEFAULT 'BRL' CHECK(currency='BRL'),
        limit_micros INTEGER NOT NULL CHECK(limit_micros>=0),
        approved_by TEXT NOT NULL,
        reason TEXT NOT NULL,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS campaign_collection_control (
        collection_id INTEGER PRIMARY KEY REFERENCES campaign_collections(id) ON DELETE RESTRICT,
        state TEXT NOT NULL CHECK(state IN ('open','paused','cancelled','completed')),
        updated_at TEXT NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS campaign_collection_paused_sets (
        collection_id INTEGER NOT NULL REFERENCES campaign_collections(id) ON DELETE RESTRICT,
        campaign_id INTEGER PRIMARY KEY REFERENCES campaign_collection_sets(campaign_id) ON DELETE RESTRICT
    )""",
    """CREATE TABLE IF NOT EXISTS campaign_collection_audit (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        collection_id INTEGER NOT NULL REFERENCES campaign_collections(id) ON DELETE RESTRICT,
        action TEXT NOT NULL,
        previous_state TEXT NOT NULL,
        new_state TEXT NOT NULL,
        operator TEXT NOT NULL,
        reason TEXT NOT NULL,
        details TEXT NOT NULL,
        created_at TEXT NOT NULL
    )""",
    """CREATE INDEX IF NOT EXISTS idx_collection_audit
       ON campaign_collection_audit(collection_id,id)""",
)
DDL = "\n" + ";\n".join(STATEMENTS) + ";\n"


def create_schema(conn):
    # DDL transacional; não usar executescript, que faz commit implícito.
    for statement in STATEMENTS:
        conn.execute(statement)
