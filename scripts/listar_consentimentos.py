
import argparse

from conasems.mensageria.storage import get_connection


def main():

    parser = argparse.ArgumentParser()

    parser.add_argument("--phone")
    parser.add_argument("--limit", type=int, default=100)

    parser.add_argument(
        "--action",
        choices=["opt_in", "opt_out"]
    )

    args = parser.parse_args()

    conn = get_connection()

    try:

        query = """
            SELECT
                cc.id,
                c.name,
                c.phone,
                c.wa_id,
                cc.action,
                cc.source,
                cc.created_at
            FROM contact_consents cc
            JOIN contacts c
                ON c.id = cc.contact_id
            WHERE 1 = 1
        """

        parameters = []

        if args.phone:

            query += """
                AND (
                    c.phone = ?
                    OR c.wa_id = ?
                    OR c.id IN (
                        SELECT contact_id
                        FROM contact_aliases
                        WHERE alias = ?
                    )
                )
            """

            parameters.extend([
                args.phone,
                args.phone,
                args.phone
            ])

        if args.action:

            query += " AND cc.action = ?"

            parameters.append(args.action)

        query += """
            ORDER BY cc.created_at DESC, cc.id DESC
            LIMIT ?
        """

        parameters.append(max(1, args.limit))

        rows = conn.execute(
            query,
            parameters
        ).fetchall()

        print()
        print("=" * 130)
        print("CONASEMS MENSAGERIA - CONSENTIMENTOS")
        print("=" * 130)

        print(
            f"{'ID':6} "
            f"{'NOME':30} "
            f"{'TELEFONE':18} "
            f"{'ACAO':10} "
            f"{'ORIGEM':22} "
            f"{'DATA':25}"
        )

        print("-" * 130)

        for row in rows:

            print(
                f"{row['id']:6} "
                f"{(row['name'] or '')[:30]:30} "
                f"{(row['phone'] or ''):18} "
                f"{row['action']:10} "
                f"{row['source'][:22]:22} "
                f"{row['created_at'][:25]:25}"
            )

        print("-" * 130)
        print("Total exibido:", len(rows))

    finally:

        conn.close()


if __name__ == "__main__":
    main()

