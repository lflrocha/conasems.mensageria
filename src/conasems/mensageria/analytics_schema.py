from .storage import get_connection
DDL = """CREATE TABLE IF NOT EXISTS template_analytics_daily (
 waba_id TEXT NOT NULL, template_id TEXT NOT NULL, day TEXT NOT NULL,
 sent INTEGER, delivered INTEGER, read INTEGER, clicks INTEGER, unique_clicks INTEGER,
 buttons TEXT NOT NULL, fetched_at TEXT NOT NULL,
 PRIMARY KEY(waba_id,template_id,day));
CREATE TABLE IF NOT EXISTS template_analytics_sync (
 waba_id TEXT NOT NULL, template_id TEXT NOT NULL, checked_at TEXT NOT NULL,
 state TEXT NOT NULL, detail TEXT NOT NULL, PRIMARY KEY(waba_id,template_id));"""
def migrate():
    c=get_connection()
    try: c.executescript(DDL); c.commit()
    finally: c.close()
