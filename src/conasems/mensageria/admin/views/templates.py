import json

from flask import (
    render_template,
    request,
    abort
)

from ...storage import get_connection

from ..permissions import permission_required

from ..pagination import (
    get_pagination,
    pagination_data
)


def register_templates(bp):

    @bp.get("/templates")
    @permission_required("templates.view")
    def templates():

        search = request.args.get(
            "search", ""
        ).strip()[:200]

        category = request.args.get(
            "category", ""
        )

        status = request.args.get(
            "status", ""
        )

        page, per_page = get_pagination()

        filters = ["1 = 1"]
        parameters = []

        if search:

            filters.append("name LIKE ?")

            parameters.append(
                f"%{search}%"
            )

        if category in (
            "UTILITY",
            "MARKETING",
            "AUTHENTICATION"
        ):

            filters.append("category = ?")

            parameters.append(category)

        if status:

            filters.append("status = ?")

            parameters.append(status)
        else:
            filters.append("COALESCE(status, '') != 'DELETED'")

        where = " AND ".join(filters)

        conn = get_connection()

        try:

            conn.execute("BEGIN")

            counters = conn.execute("""
                SELECT
                    COALESCE(SUM(CASE WHEN COALESCE(status, '') != 'DELETED' THEN 1 ELSE 0 END),0) AS total,
                    COALESCE(SUM(CASE WHEN status = 'DELETED' THEN 1 ELSE 0 END),0) AS deleted,

                    COALESCE(
                        SUM(
                            CASE WHEN status = 'APPROVED'
                            THEN 1 ELSE 0 END
                        ), 0
                    ) AS approved,

                    COALESCE(
                        SUM(
                            CASE WHEN status = 'PENDING'
                            THEN 1 ELSE 0 END
                        ), 0
                    ) AS pending,

                    COALESCE(
                        SUM(
                            CASE WHEN status = 'REJECTED'
                            THEN 1 ELSE 0 END
                        ), 0
                    ) AS rejected

                FROM templates
            """).fetchone()

            total = conn.execute(
                "SELECT COUNT(*) FROM templates WHERE "
                + where,
                parameters
            ).fetchone()[0]

            rows = conn.execute(
                """
                SELECT *

                FROM templates

                WHERE
                """
                + where
                + """
                ORDER BY name, language

                LIMIT ? OFFSET ?
                """,
                (
                    *parameters,
                    per_page,
                    (page - 1) * per_page
                )
            ).fetchall()

            statuses = conn.execute("""
                SELECT DISTINCT status
                FROM templates
                ORDER BY status
            """).fetchall()

            return render_template(
                "templates/index.html",
                templates=[
                    dict(row)
                    for row in rows
                ],
                counters=dict(counters),
                search=search,
                category=category,
                status=status,
                statuses=[
                    row["status"]
                    for row in statuses
                ],
                pagination=pagination_data(
                    total,
                    page,
                    per_page
                )
            )

        finally:

            conn.rollback()
            conn.close()

    @bp.get("/templates/<int:template_id>")
    @permission_required("templates.view")
    def template_detail(template_id):

        conn = get_connection()

        try:

            row = conn.execute("""
                SELECT *
                FROM templates
                WHERE id = ?
            """, (template_id,)).fetchone()

            if not row:

                abort(404)

            template = dict(row)

            components = json.loads(
                template["components"] or "[]"
            )

            if not isinstance(components, list):

                components = []

            return render_template(
                "templates/detail.html",
                template=template,
                components=components
            )

        finally:

            conn.close()
