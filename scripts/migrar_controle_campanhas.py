
from conasems.mensageria.storage import get_connection


def main():

    conn = get_connection()

    try:

        conn.execute("PRAGMA foreign_keys = ON")

        conn.executescript("""

            BEGIN IMMEDIATE;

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

            COMMIT;

        """)

        print("Migracao concluida com sucesso.")

    except Exception:

        conn.rollback()
        raise

    finally:

        conn.close()


if __name__ == "__main__":
    main()

