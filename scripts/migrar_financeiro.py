
from conasems.mensageria.storage import get_connection
from conasems.mensageria.financial_schema import FINANCIAL_SCHEMA


def main():

    conn = get_connection()

    try:

        conn.execute("PRAGMA foreign_keys = ON")

        conn.executescript(
            "BEGIN IMMEDIATE;\n"
            + FINANCIAL_SCHEMA
            + "\nCOMMIT;"
        )

        print("Tabelas financeiras criadas.")
        print("Indices financeiros criados.")
        print("Migracao concluida com sucesso.")

    except Exception:

        conn.rollback()
        raise

    finally:

        conn.close()


if __name__ == "__main__":
    main()

