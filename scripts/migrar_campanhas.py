
from conasems.mensageria.storage import get_connection


def main():

    conn = get_connection()

    try:

        conn.execute("BEGIN IMMEDIATE")

        columns = {
            row["name"]
            for row in conn.execute(
                "PRAGMA table_info(campaigns)"
            )
        }

        migrations = {
            "validated_at": """
                ALTER TABLE campaigns
                ADD COLUMN validated_at TEXT
            """,
            "template_fingerprint": """
                ALTER TABLE campaigns
                ADD COLUMN template_fingerprint TEXT
            """,
            "validation_report": """
                ALTER TABLE campaigns
                ADD COLUMN validation_report TEXT
            """
        }

        for name, sql in migrations.items():

            if name not in columns:

                conn.execute(sql)

                print("Coluna criada:", name)

            else:

                print("Coluna existente:", name)

        conn.commit()

        print("Migracao concluida com sucesso.")

    except Exception:

        conn.rollback()
        raise

    finally:

        conn.close()


if __name__ == "__main__":
    main()

