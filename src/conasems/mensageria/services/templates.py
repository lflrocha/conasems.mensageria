
import json

from ..templates import Templates
from ..storage import get_connection

from .events import now


class TemplateService:

    def __init__(self, manager=None):

        self.manager = manager

    def synchronize(self):

        manager = self.manager or Templates()
        templates = manager.list()

        conn = get_connection()

        inserted = 0
        updated = 0
        timestamp = now()

        try:

            conn.execute("BEGIN IMMEDIATE")

            for template in templates:

                meta_id = template["id"]

                existing = conn.execute("""
                    SELECT id
                    FROM templates
                    WHERE meta_id = ?
                """, (meta_id,)).fetchone()

                conn.execute("""
                    INSERT INTO templates (
                        meta_id,
                        name,
                        category,
                        language,
                        status,
                        components,
                        updated_at
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?)

                    ON CONFLICT(meta_id) DO UPDATE SET
                        name = excluded.name,
                        category = excluded.category,
                        language = excluded.language,
                        status = excluded.status,
                        components = excluded.components,
                        updated_at = excluded.updated_at

                """, (
                    meta_id,
                    template.get("name"),
                    template.get("category"),
                    template.get("language"),
                    template.get("status"),
                    json.dumps(
                        template.get("components", []),
                        ensure_ascii=False
                    ),
                    timestamp
                ))

                if existing:
                    updated += 1
                else:
                    inserted += 1

            conn.commit()

        except Exception:

            conn.rollback()
            raise

        finally:

            conn.close()

        return {
            "total": len(templates),
            "inserted": inserted,
            "updated": updated
        }

    def list(self, status=None, category=None):

        conn = get_connection()

        try:

            query = """
                SELECT *
                FROM templates
                WHERE 1 = 1
            """

            parameters = []

            if status:

                query += " AND status = ?"
                parameters.append(status.upper())

            if category:

                query += " AND category = ?"
                parameters.append(category.upper())

            query += " ORDER BY name, language"

            rows = conn.execute(
                query,
                parameters
            ).fetchall()

            return [
                self._format(row)
                for row in rows
            ]

        finally:

            conn.close()

    def get(self, name, language="pt_BR"):

        conn = get_connection()

        try:

            row = conn.execute("""
                SELECT *
                FROM templates
                WHERE name = ?
                  AND language = ?
                ORDER BY updated_at DESC
                LIMIT 1
            """, (name, language)).fetchone()

            return self._format(row) if row else None

        finally:

            conn.close()

    def approved(self):

        return self.list(status="APPROVED")

    def pending(self):

        return self.list(status="PENDING")

    def utility(self):

        return self.list(
            status="APPROVED",
            category="UTILITY"
        )

    def is_approved(self, name, language="pt_BR"):

        template = self.get(name, language)

        return bool(
            template
            and template["status"] == "APPROVED"
        )

    @staticmethod
    def _format(row):

        data = dict(row)

        data["components"] = json.loads(
            data.get("components") or "[]"
        )

        return data

