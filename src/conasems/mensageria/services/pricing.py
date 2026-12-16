
import json

from ..storage import get_connection
from .identity import now


class PricingService:

    @classmethod
    def process(cls, conn, message_status_id):

        row = conn.execute("""
            SELECT
                s.*,
                m.direction

            FROM message_status s

            JOIN messages m
                ON m.id = s.message_id

            WHERE s.id = ?

        """, (message_status_id,)).fetchone()

        if not row:

            return "not_found"

        if row["direction"] != "outbound":

            return "ignored"

        try:

            payload = json.loads(
                row["payload"] or "{}"
            )

        except (ValueError, TypeError):

            return "invalid_payload"

        if not isinstance(payload, dict):

            return "invalid_payload"

        pricing = payload.get("pricing")

        if not isinstance(pricing, dict) or not pricing:

            return "without_pricing"

        billable = pricing.get("billable")

        if type(billable) is bool:

            billable = int(billable)

        else:

            billable = None

        cursor = conn.execute("""
            INSERT INTO message_pricing (
                message_id,
                message_status_id,
                billable,
                pricing_model,
                category,
                pricing_type,
                pricing_subtype,
                event_at,
                payload,
                created_at
            )

            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)

            ON CONFLICT(message_status_id)
                DO NOTHING

        """, (
            row["message_id"],
            row["id"],
            billable,
            pricing.get("pricing_model"),
            pricing.get("category"),
            pricing.get("type"),
            pricing.get("subtype"),
            row["event_at"],
            json.dumps(
                pricing,
                ensure_ascii=False
            ),
            now()
        ))

        if cursor.rowcount:

            return "inserted"

        return "unchanged"

    @classmethod
    def classification(cls, conn, message_id):

        rows = conn.execute("""
            SELECT
                p.*,
                s.status AS message_status

            FROM message_pricing p

            JOIN message_status s
                ON s.id = p.message_status_id

            WHERE p.message_id = ?

              AND s.status IN (
                  'delivered',
                  'read'
              )

            ORDER BY
                julianday(p.event_at) DESC,
                p.id DESC

        """, (message_id,)).fetchall()

        billable_values = {
            row["billable"]
            for row in rows
            if row["billable"] is not None
        }

        categories = {
            row["category"]
            for row in rows
            if row["category"]
        }

        if len(billable_values) > 1:

            classification = "conflict"

        elif len(categories) > 1:

            classification = "conflict"

        elif billable_values == {1}:

            classification = "billable"

        elif billable_values == {0}:

            classification = "free"

        else:

            classification = "unknown"

        return {
            "message_id": message_id,
            "classification": classification,
            "categories": sorted(categories),
            "pricing_events": len(rows),
            "latest_pricing": (
                dict(rows[0]) if rows else None
            )
        }

    def reconcile(self, dry_run=False):

        conn = get_connection()

        result = {
            "analyzed": 0,
            "inserted": 0,
            "unchanged": 0,
            "without_pricing": 0,
            "invalid_payload": 0,
            "ignored": 0,
            "dry_run": dry_run
        }

        try:

            conn.execute("PRAGMA foreign_keys = ON")
            conn.execute("BEGIN IMMEDIATE")

            rows = conn.execute("""
                SELECT s.id

                FROM message_status s

                JOIN messages m
                    ON m.id = s.message_id

                WHERE m.direction = 'outbound'

                ORDER BY s.id

            """).fetchall()

            for row in rows:

                result["analyzed"] += 1

                status = self.process(
                    conn,
                    row["id"]
                )

                result[status] = (
                    result.get(status, 0) + 1
                )

            if dry_run:

                conn.rollback()

            else:

                conn.commit()

            return result

        except Exception:

            conn.rollback()
            raise

        finally:

            conn.close()

    def list(self, limit=100):

        conn = get_connection()

        try:

            rows = conn.execute("""
                SELECT
                    p.*,
                    m.wamid,
                    m.template_name,
                    m.status AS message_status

                FROM message_pricing p

                JOIN messages m
                    ON m.id = p.message_id

                ORDER BY p.id DESC

                LIMIT ?

            """, (max(1, limit),)).fetchall()

            return [
                dict(row)
                for row in rows
            ]

        finally:

            conn.close()

