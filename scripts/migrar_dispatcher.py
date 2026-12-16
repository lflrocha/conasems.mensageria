
from conasems.mensageria.storage import get_connection


def main():

    conn = get_connection()

    try:

        conn.execute("PRAGMA foreign_keys = ON")

        conn.executescript("""

            BEGIN IMMEDIATE;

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

            COMMIT;

        """)

        print("Estrutura de auditoria criada.")

        print("Migracao concluida com sucesso.")

    except Exception:

        conn.rollback()
        raise

    finally:

        conn.close()


if __name__ == "__main__":
    main()

