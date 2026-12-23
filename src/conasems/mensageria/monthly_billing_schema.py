"""Fechamento documentado mensal, separado do razão por mensagem."""
DDL = """
CREATE TABLE IF NOT EXISTS financial_monthly_reconciliations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    month TEXT NOT NULL UNIQUE,
    currency TEXT NOT NULL DEFAULT 'BRL' CHECK(currency='BRL'),
    billed_micros INTEGER NOT NULL CHECK(billed_micros>=0 AND billed_micros%10000=0),
    reference TEXT NOT NULL,
    reason TEXT NOT NULL,
    snapshot TEXT NOT NULL,
    revision INTEGER NOT NULL CHECK(revision>=1),
    operator TEXT NOT NULL,
    recorded_at TEXT NOT NULL
)
"""


def create_schema(conn):
    conn.execute(DDL)
