
import argparse

from conasems.mensageria.storage import get_connection


def main():

    parser = argparse.ArgumentParser()

    parser.add_argument(
        "--limit",
        type=int,
        default=20
    )

    args = parser.parse_args()

    conn = get_connection()

    try:

        rows = conn.execute("""
            SELECT
                m.id,
                m.direction,
                m.message_type,
                m.status,
                m.body,
                m.created_at,
                c.wa_id,
                c.name
            FROM messages m
            JOIN contacts c
                ON c.id = m.contact_id
            ORDER BY m.id DESC
            LIMIT ?
        """, (args.limit,)).fetchall()

        print("\nCONASEMS MENSAGERIA - MENSAGENS")

        for row in rows:

            print("=" * 80)
            print("ID:", row["id"])
            print("Contato:", row["name"])
            print("Telefone:", row["wa_id"])
            print("Direção:", row["direction"])
            print("Tipo:", row["message_type"])
            print("Status:", row["status"])
            print("Data:", row["created_at"])
            print("Mensagem:", row["body"])

        print("=" * 80)
        print("Total exibido:", len(rows))

    finally:

        conn.close()


if __name__ == "__main__":
    main()

