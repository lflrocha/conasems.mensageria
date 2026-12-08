
import json
import argparse

from conasems.mensageria.storage import get_connection


def main():

    parser = argparse.ArgumentParser()

    parser.add_argument(
        "--limit",
        type=int,
        default=10
    )

    parser.add_argument(
        "--json",
        action="store_true"
    )

    args = parser.parse_args()

    conn = get_connection()

    try:

        rows = conn.execute("""
            SELECT
                id,
                object_type,
                received_at,
                processed_at,
                payload
            FROM webhook_events
            ORDER BY id DESC
            LIMIT ?
        """, (args.limit,)).fetchall()

        print("\nCONASEMS MENSAGERIA - EVENTOS\n")

        for row in rows:

            payload = json.loads(row["payload"])

            print("=" * 80)
            print("ID:", row["id"])
            print("Recebido:", row["received_at"])
            print("Processado:", row["processed_at"])

            for entry in payload.get("entry", []):

                print("Conta:", entry.get("id"))

                for change in entry.get("changes", []):

                    field = change.get("field")
                    value = change.get("value", {})

                    print("Evento:", field)

                    for message in value.get("messages", []):

                        print("Tipo: Mensagem recebida")
                        print("Remetente:", message.get("from"))
                        print("Message ID:", message.get("id"))
                        print("Formato:", message.get("type"))

                        if message.get("type") == "text":
                            print(
                                "Texto:",
                                message.get("text", {}).get("body")
                            )

                    for status in value.get("statuses", []):

                        print("Tipo: Atualização de status")
                        print("Message ID:", status.get("id"))
                        print("Status:", status.get("status"))
                        print("Destinatário:", status.get("recipient_id"))

                        if status.get("errors"):
                            print("Erros:", status["errors"])

            if args.json:

                print(json.dumps(
                    payload,
                    indent=4,
                    ensure_ascii=False
                ))

        print("=" * 80)
        print(f"Total de eventos exibidos: {len(rows)}")

    finally:

        conn.close()


if __name__ == "__main__":
    main()

