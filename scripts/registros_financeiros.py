
import argparse
import json

from conasems.mensageria.storage import get_connection

from conasems.mensageria.services.money import (
    format_money,
    format_brl
)


def main():

    parser = argparse.ArgumentParser(
        description="Consulta de registros financeiros"
    )

    parser.add_argument("--campanha", type=int)

    parser.add_argument("--mes")

    parser.add_argument(
        "--status",
        choices=[
            "reserved",
            "estimated",
            "confirmed",
            "released",
            "uncertain"
        ]
    )

    parser.add_argument(
        "--limit",
        type=int,
        default=100
    )

    args = parser.parse_args()

    conn = get_connection()

    try:

        conn.execute("BEGIN")

        filters = []
        parameters = []

        if args.campanha is not None:

            filters.append("campaign_id = ?")
            parameters.append(args.campanha)

        if args.mes:

            filters.append("accounting_month = ?")
            parameters.append(args.mes)

        if args.status:

            filters.append("status = ?")
            parameters.append(args.status)

        where = (
            " WHERE " + " AND ".join(filters)
            if filters else ""
        )

        totals = conn.execute(
            """
            SELECT
                currency,
                status,
                COUNT(*) AS total,
                SUM(estimated_micros) AS estimated,
                SUM(confirmed_micros) AS confirmed
            FROM financial_ledger
            """
            + where
            + " GROUP BY currency, status",
            parameters
        ).fetchall()

        rows = conn.execute(
            "SELECT * FROM financial_ledger"
            + where
            + " ORDER BY id DESC LIMIT ?",
            (
                *parameters,
                max(1, args.limit)
            )
        ).fetchall()

        records = []

        for row in rows:

            item = dict(row)

            item["estimated_cost"] = format_money(
                item["estimated_micros"]
            )

            records.append(item)

        summary = []
        committed = 0

        for row in totals:

            item = dict(row)

            if item["currency"] != "BRL":

                raise ValueError(
                    "Moeda ainda nao suportada."
                )

            item["estimated_cost"] = format_brl(
                item["estimated"] or 0
            )

            item["confirmed_cost"] = (
                format_brl(item["confirmed"])
                if item["confirmed"] is not None
                else None
            )

            if item["status"] == "confirmed":

                committed += item["confirmed"] or 0

            elif item["status"] != "released":

                committed += item["estimated"] or 0

            summary.append(item)

        print(json.dumps({
            "committed": format_brl(committed),
            "committed_micros": committed,
            "summary": summary,
            "records": records
        }, indent=4, ensure_ascii=False))

    finally:

        conn.rollback()
        conn.close()


if __name__ == "__main__":
    main()

