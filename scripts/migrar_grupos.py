
from conasems.mensageria.storage import (
    get_connection
)

from conasems.mensageria.groups_schema import (
    GROUPS_SCHEMA
)


def main():

    conn = get_connection()

    try:

        conn.execute("PRAGMA foreign_keys = ON")

        conn.executescript(
            "BEGIN IMMEDIATE;\n"
            + GROUPS_SCHEMA
            + "\nCOMMIT;"
        )

        print("Tabela contact_groups: OK")
        print("Tabela contact_group_members: OK")
        print("Migracao concluida com sucesso.")

    except Exception:

        conn.rollback()
        raise

    finally:

        conn.close()


if __name__ == "__main__":
    main()

