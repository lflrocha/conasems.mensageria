"""Schema independente; migração aditiva e repetível."""
from .storage import get_connection

DDL = '''CREATE TABLE IF NOT EXISTS messaging_limit_snapshots (
 id INTEGER PRIMARY KEY AUTOINCREMENT,
 business_id TEXT NOT NULL, waba_id TEXT NOT NULL, phone_id TEXT NOT NULL,
 checked_at TEXT NOT NULL, state TEXT NOT NULL CHECK(state IN ('ok','error')),
 tier TEXT, limit_count INTEGER CHECK(limit_count > 0),
 quality TEXT, details TEXT NOT NULL
)'''

def migrate():
    conn = get_connection()
    try:
        conn.execute('BEGIN IMMEDIATE')
        conn.execute(DDL)
        conn.execute('''CREATE INDEX IF NOT EXISTS idx_messaging_limits_scope
            ON messaging_limit_snapshots(business_id,waba_id,phone_id,id)''')
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
