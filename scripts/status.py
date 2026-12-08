
from conasems.mensageria.storage import get_connection


def main():

    conn = get_connection()

    queries = {
        "Eventos recebidos": """
            SELECT COUNT(*) FROM webhook_events
        """,

        "Eventos processados": """
            SELECT COUNT(*) FROM webhook_events
            WHERE processed_at IS NOT NULL
        """,

        "Eventos pendentes": """
            SELECT COUNT(*) FROM webhook_events
            WHERE processed_at IS NULL
              AND processing_error IS NULL
        """,

        "Eventos com erro": """
            SELECT COUNT(*) FROM webhook_events
            WHERE processed_at IS NULL
              AND processing_error IS NOT NULL
        """,

        "Contatos cadastrados": """
            SELECT COUNT(*) FROM contacts
        """,

        "Contatos com opt-in": """
            SELECT COUNT(*) FROM contacts
            WHERE opt_in = 1
        """,

        "Mensagens recebidas": """
            SELECT COUNT(*) FROM messages
            WHERE direction = 'inbound'
        """,

        "Mensagens de saída registradas": """
            SELECT COUNT(*) FROM messages
            WHERE direction = 'outbound'
        """,

        "Mensagens entregues": """
            SELECT COUNT(*) FROM messages
            WHERE direction = 'outbound'
              AND status IN ('delivered', 'read')
        """,

        "Mensagens lidas": """
            SELECT COUNT(*) FROM messages
            WHERE direction = 'outbound'
              AND status = 'read'
        """,

        "Mensagens com falha": """
            SELECT COUNT(*) FROM messages
            WHERE direction = 'outbound'
              AND status = 'failed'
        """,
        
        "Conflitos de identidade pendentes": """
            SELECT COUNT(*) FROM contact_conflicts
            WHERE status = 'pending'
        """,

        "Conflitos de identidade resolvidos": """
            SELECT COUNT(*) FROM contact_conflicts
            WHERE status = 'resolved'
        """

    }

    try:

        conn.execute("BEGIN")

        print()
        print("=" * 60)
        print("CONASEMS MENSAGERIA - STATUS")
        print("=" * 60)

        for label, query in queries.items():

            value = conn.execute(query).fetchone()[0]

            print(f"{label:45} {value:10}")

        print("=" * 60)
        print()

    finally:

        conn.close()


if __name__ == "__main__":
    main()

