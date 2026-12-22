
from flask import (
    render_template,
    request,
    abort
)

from ...storage import get_connection

from ...services.pricing import PricingService

from ..permissions import permission_required

from ..pagination import (
    get_pagination,
    pagination_data
)


def register_messages(bp):

    @bp.get("/mensagens")
    @permission_required("messages.history")
    def messages():

        search = request.args.get(
            "search", ""
        ).strip()[:200]

        direction = request.args.get(
            "direction", ""
        )

        status = request.args.get(
            "status", ""
        )

        contact_id = request.args.get(
            "contact_id",
            type=int
        )

        page, per_page = get_pagination()

        filters = ["1 = 1"]
        parameters = []

        if search:

            filters.append("""
                (
                    c.name LIKE ?
                    OR c.phone LIKE ?
                    OR m.template_name LIKE ?
                )
            """)

            parameters.extend(
                [f"%{search}%"] * 3
            )

        if direction in (
            "inbound",
            "outbound"
        ):

            filters.append(
                "m.direction = ?"
            )

            parameters.append(direction)

        if status:

            filters.append(
                "m.status = ?"
            )

            parameters.append(status)

        if contact_id is not None:

            filters.append(
                "m.contact_id = ?"
            )

            parameters.append(contact_id)

        where = " AND ".join(filters)

        base_query = """
            FROM messages m

            LEFT JOIN contacts c
                ON c.id = m.contact_id

            WHERE
        """ + where

        conn = get_connection()

        try:

            conn.execute("BEGIN")

            counters = conn.execute("""
                SELECT

                    COUNT(*) AS total,

                    COALESCE(
                        SUM(
                            CASE WHEN direction = 'outbound'
                            THEN 1 ELSE 0 END
                        ), 0
                    ) AS outbound,

                    COALESCE(
                        SUM(
                            CASE WHEN direction = 'inbound'
                            THEN 1 ELSE 0 END
                        ), 0
                    ) AS inbound,

                    COALESCE(
                        SUM(
                            CASE WHEN status = 'failed'
                            AND direction = 'outbound'
                            THEN 1 ELSE 0 END
                        ), 0
                    ) AS failed

                FROM messages
            """).fetchone()

            total = conn.execute(
                "SELECT COUNT(*) " + base_query,
                parameters
            ).fetchone()[0]

            rows = conn.execute(
                """
                SELECT
                    m.*,
                    c.name AS contact_name,
                    c.phone AS contact_phone
                """
                + base_query
                + """
                ORDER BY
                    julianday(
                        COALESCE(m.event_at, m.created_at)
                    ) DESC,
                    m.id DESC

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
                FROM messages
                ORDER BY status
            """).fetchall()

            return render_template(
                "messages/index.html",
                messages=[
                    dict(row)
                    for row in rows
                ],
                counters=dict(counters),
                search=search,
                direction=direction,
                status=status,
                contact_id=contact_id,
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

    @bp.get("/mensagens/<int:message_id>")
    @permission_required("messages.history")
    def message_detail(message_id):

        conn = get_connection()

        try:

            conn.execute("BEGIN")

            row = conn.execute("""
                SELECT
                    m.*,
                    c.name AS contact_name,
                    c.phone AS contact_phone

                FROM messages m

                LEFT JOIN contacts c
                    ON c.id = m.contact_id

                WHERE m.id = ?

            """, (message_id,)).fetchone()

            if not row:

                abort(404)

            message = dict(row)

            history = conn.execute("""
                SELECT *

                FROM message_status

                WHERE message_id = ?

                ORDER BY
                    julianday(event_at),
                    id

            """, (message_id,)).fetchall()

            campaign = conn.execute("""
                SELECT
                    c.id,
                    c.name

                FROM campaign_recipients r

                JOIN campaigns c
                    ON c.id = r.campaign_id

                WHERE r.message_id = ?

            """, (message_id,)).fetchone()

            pricing = None

            if message["direction"] == "outbound":

                pricing = PricingService.classification(
                    conn,
                    message_id
                )

            return render_template(
                "messages/detail.html",
                message=message,
                history=[
                    dict(item)
                    for item in history
                ],
                campaign=(
                    dict(campaign)
                    if campaign else None
                ),
                pricing=pricing
            )

        finally:

            conn.rollback()
            conn.close()

