
from ..storage import get_connection
from ..exceptions import MensageriaError

from .identity import now
from .finance import FinanceService
from .pricing import PricingService

from .money import (
    to_micros,
    format_money,
    format_brl
)


class FinancialReconciliationService:

    def confirm(
        self,
        ledger_id,
        amount,
        reference,
        operator,
        reason,
        require_finalized=False
    ):

        FinanceService.validate_operator(
            operator,
            reason
        )

        if not reference or not reference.strip():

            raise MensageriaError(
                "Referencia de cobranca obrigatoria."
            )

        confirmed_micros = to_micros(amount)

        conn = get_connection()

        try:

            conn.execute("PRAGMA foreign_keys = ON")
            conn.execute("BEGIN IMMEDIATE")

            row = conn.execute("""
                SELECT
                    l.*,
                    r.status AS recipient_status

                FROM financial_ledger l

                JOIN campaign_recipients r
                    ON r.id = l.recipient_id

                WHERE l.id = ?

            """, (ledger_id,)).fetchone()

            if not row:

                raise MensageriaError(
                    "Registro financeiro nao encontrado."
                )

            previous = dict(row)

            if row["status"] not in (
                "estimated",
                "uncertain"
            ):

                raise MensageriaError(
                    "Registro nao pode ser reconciliado."
                )

            if row["recipient_status"] == "processing":

                raise MensageriaError(
                    "Disparo ainda em processamento."
                )

            if row["recipient_status"] == "uncertain":

                raise MensageriaError(
                    "Resolva primeiro a ocorrencia "
                    "operacional do destinatario."
                )

            if require_finalized:
                # Recheck delivery and campaign status under the same write lock.
                delivery = conn.execute("""
                    SELECT c.status AS campaign_status, m.wamid
                    FROM campaigns c
                    LEFT JOIN messages m ON m.id = ?
                    WHERE c.id = ?
                """, (row["message_id"], row["campaign_id"])).fetchone()
                if (
                    row["currency"] != "BRL"
                    or not delivery
                    or delivery["campaign_status"] not in ("completed", "cancelled")
                    or row["recipient_status"] not in ("delivered", "read", "failed")
                    or not delivery["wamid"]
                ):
                    raise MensageriaError(
                        "Lançamento sem condição final para confirmação individual."
                    )

            timestamp = now()

            conn.execute("""
                UPDATE financial_ledger

                SET
                    status = 'confirmed',
                    confirmed_micros = ?,
                    billing_reference = ?,
                    confirmed_at = ?,
                    updated_at = ?

                WHERE id = ?

            """, (
                confirmed_micros,
                reference,
                timestamp,
                timestamp,
                ledger_id
            ))

            updated = dict(
                conn.execute("""
                    SELECT *
                    FROM financial_ledger
                    WHERE id = ?

                """, (ledger_id,)).fetchone()
            )

            FinanceService.audit(
                conn,
                "confirm_cost",
                "ledger",
                ledger_id,
                previous,
                updated,
                operator,
                reason
            )

            conn.commit()

            return {
                "ledger_id": ledger_id,
                "status": "confirmed",
                "estimated": format_money(
                    row["estimated_micros"]
                ),
                "confirmed": format_money(
                    confirmed_micros
                ),
                "difference": format_money(
                    confirmed_micros
                    - row["estimated_micros"]
                ),
                "billing_reference": reference
            }

        except Exception:

            conn.rollback()
            raise

        finally:

            conn.close()

    def pending(
        self,
        campaign_id=None,
        limit=100
    ):

        conn = get_connection()

        try:

            query = """
                SELECT *
                FROM financial_ledger

                WHERE status IN (
                    'estimated',
                    'uncertain'
                )
            """

            parameters = []

            if campaign_id is not None:

                query += " AND campaign_id = ?"

                parameters.append(campaign_id)

            query += " ORDER BY id LIMIT ?"

            parameters.append(max(1, limit))

            rows = conn.execute(
                query,
                parameters
            ).fetchall()

            result = []

            for row in rows:

                item = dict(row)

                item["estimated_cost"] = format_money(
                    item["estimated_micros"]
                )

                if item["message_id"] is not None:

                    pricing = (
                        PricingService.classification(
                            conn,
                            item["message_id"]
                        )
                    )

                    item["billing_classification"] = (
                        pricing["classification"]
                    )

                    item["billing_categories"] = (
                        pricing["categories"]
                    )

                else:

                    item["billing_classification"] = (
                        "unknown"
                    )

                    item["billing_categories"] = []

                result.append(item)

            return result

        finally:

            conn.close()

    def report(
        self,
        month=None,
        campaign_id=None
    ):

        conn = get_connection()

        try:

            query = """
                SELECT
                    campaign_id,
                    accounting_month,
                    category,
                    status,
                    COUNT(*) AS messages,

                    COALESCE(
                        SUM(estimated_micros),
                        0
                    ) AS estimated,

                    COALESCE(
                        SUM(confirmed_micros),
                        0
                    ) AS confirmed

                FROM financial_ledger

                WHERE currency = 'BRL'
            """

            parameters = []

            if month is not None:

                month = FinanceService.validate_month(
                    month
                )

                query += " AND accounting_month = ?"

                parameters.append(month)

            if campaign_id is not None:

                query += " AND campaign_id = ?"

                parameters.append(campaign_id)

            query += """
                GROUP BY
                    campaign_id,
                    accounting_month,
                    category,
                    status

                ORDER BY
                    accounting_month DESC,
                    campaign_id,
                    category,
                    status
            """

            rows = conn.execute(
                query,
                parameters
            ).fetchall()

            totals = {
                "reserved": 0,
                "estimated": 0,
                "uncertain": 0,
                "confirmed": 0,
                "released": 0
            }

            result = []

            for row in rows:

                item = dict(row)

                if item["status"] == "confirmed":

                    amount = item["confirmed"]

                else:

                    amount = item["estimated"]

                totals[item["status"]] += amount

                item["estimated_cost"] = format_brl(
                    item["estimated"]
                )

                item["confirmed_cost"] = format_brl(
                    item["confirmed"]
                )

                result.append(item)

            committed = (
                totals["reserved"]
                + totals["estimated"]
                + totals["uncertain"]
                + totals["confirmed"]
            )

            return {
                "month": month,
                "campaign_id": campaign_id,
                "currency": "BRL",
                "committed": format_brl(committed),
                "committed_micros": committed,
                "totals": {
                    key: format_brl(value)
                    for key, value in totals.items()
                },
                "details": result
            }

        finally:

            conn.close()

