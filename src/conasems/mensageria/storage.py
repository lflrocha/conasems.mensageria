
import os
import json
import sqlite3
import hashlib

from pathlib import Path
from datetime import datetime, timezone

from dotenv import load_dotenv

load_dotenv()



def get_db_path():

    return Path(
        os.getenv(
            "MENSAGERIA_DB_PATH",
            "./data/mensageria.db"
        )
    ).resolve()


def get_connection():

    db_path = get_db_path()

    db_path.parent.mkdir(
        parents=True,
        exist_ok=True
    )

    connection = sqlite3.connect(
        str(db_path),
        timeout=30
    )

    connection.row_factory = sqlite3.Row

    return connection



def init_db():

    connection = get_connection()

    try:

        connection.execute(
            "PRAGMA journal_mode=WAL"
        )

        connection.execute("""
            CREATE TABLE IF NOT EXISTS webhook_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                event_hash TEXT NOT NULL UNIQUE,
                object_type TEXT,
                payload TEXT NOT NULL,
                received_at TEXT NOT NULL,
                processed_at TEXT,
                processing_error TEXT
            )
        """)

        connection.execute("""
            CREATE INDEX IF NOT EXISTS
                idx_webhook_events_processed
            ON webhook_events(processed_at)
        """)

        connection.commit()

    finally:

        connection.close()


def save_event(payload):

    serialized = json.dumps(
        payload,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":")
    )

    event_hash = hashlib.sha256(
        serialized.encode("utf-8")
    ).hexdigest()

    received_at = datetime.now(
        timezone.utc
    ).isoformat()

    connection = get_connection()

    try:

        cursor = connection.execute("""
            INSERT INTO webhook_events (
                event_hash,
                object_type,
                payload,
                received_at
            )
            VALUES (?, ?, ?, ?)
            ON CONFLICT(event_hash) DO NOTHING
        """, (
            event_hash,
            payload.get("object"),
            serialized,
            received_at
        ))

        connection.commit()

        return cursor.rowcount == 1

    finally:

        connection.close()

