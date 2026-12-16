
from conasems.mensageria.storage import get_connection
from conasems.mensageria.admin_schema import ADMIN_SCHEMA


def main():

    conn = get_connection()

    try:

        conn.execute("PRAGMA foreign_keys = ON")

        conn.executescript(
            "BEGIN IMMEDIATE;\n"
            + ADMIN_SCHEMA
            + "\nCOMMIT;"
        )

        print("Tabelas administrativas criadas.")
        print("Migracao concluida com sucesso.")

    except Exception:

        conn.rollback()
        raise

    finally:

        conn.close()


if __name__ == "__main__":

    main()

