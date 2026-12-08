
from conasems.mensageria.storage import get_connection
from conasems.mensageria.services.events import now


def main():

    conn = get_connection()

    try:

        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("BEGIN IMMEDIATE")

        columns = [
            row["name"]
            for row in conn.execute(
                "PRAGMA table_info(contacts)"
            ).fetchall()
        ]

        if "phone" not in columns:

            conn.execute("""
                ALTER TABLE contacts
                ADD COLUMN phone TEXT
            """)

            print("Coluna phone criada.")

        conn.execute("""
            CREATE TABLE IF NOT EXISTS contact_aliases (
                id INTEGER PRIMARY KEY AUTOINCREMENT,

                contact_id INTEGER NOT NULL,

                alias TEXT NOT NULL UNIQUE,

                source TEXT NOT NULL,

                created_at TEXT NOT NULL,

                FOREIGN KEY (contact_id)
                    REFERENCES contacts(id)
                    ON DELETE CASCADE
            )
        """)

        conn.execute("""
            CREATE INDEX IF NOT EXISTS
                idx_contact_aliases_contact
            ON contact_aliases(contact_id)
        """)

        conn.execute("""
            CREATE INDEX IF NOT EXISTS
                idx_contacts_phone
            ON contacts(phone)
        """)

        conn.execute("""
            UPDATE contacts
            SET phone = wa_id
            WHERE phone IS NULL
        """)

        conn.execute("""
            INSERT INTO contact_aliases (
                contact_id,
                alias,
                source,
                created_at
            )
            SELECT
                id,
                wa_id,
                'migration',
                ?
            FROM contacts
            WHERE 1 = 1

            ON CONFLICT(alias) DO NOTHING

        """, (now(),))

        conn.commit()

        print("Migracao concluida com sucesso.")

    except Exception:

        conn.rollback()
        raise

    finally:

        conn.close()


if __name__ == "__main__":
    main()

