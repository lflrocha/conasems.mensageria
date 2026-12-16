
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


def register_contacts(bp):

    @bp.get("/contatos")
    @permission_required("contacts.view")
    def contacts():

        search = request.args.get(
            "search", ""
        ).strip()[:200]

        opt_in = request.args.get(
            "opt_in", ""
        )

        page, per_page = get_pagination()

        filters = ["1 = 1"]
        parameters = []

        if search:

            filters.append("""
                (
                    c.name LIKE ?
                    OR c.phone LIKE ?
                    OR c.wa_id LIKE ?
                )
            """)

            parameters.extend(
                [f"%{search}%"] * 3
            )

        if opt_in in ("0", "1"):

            filters.append(
                "c.opt_in = ?"
            )

            parameters.append(
                int(opt_in)
            )

        where = " AND ".join(filters)

        conn = get_connection()

        try:

            conn.execute("BEGIN")

            counters = conn.execute("""
                SELECT
                    COUNT(*) AS total,

                    COALESCE(
                        SUM(
                            CASE WHEN opt_in = 1
                            THEN 1 ELSE 0 END
                        ), 0
                    ) AS authorized,

                    COALESCE(
                        SUM(
                            CASE WHEN opt_in = 0
                            THEN 1 ELSE 0 END
                        ), 0
                    ) AS unauthorized

                FROM contacts
            """).fetchone()

            total = conn.execute(
                "SELECT COUNT(*) "
                "FROM contacts c WHERE "
                + where,
                parameters
            ).fetchone()[0]

            rows = conn.execute(
                """
                SELECT c.*

                FROM contacts c

                WHERE
                """
                + where
                + """
                ORDER BY c.name COLLATE NOCASE, c.id

                LIMIT ? OFFSET ?
                """,
                (
                    *parameters,
                    per_page,
                    (page - 1) * per_page
                )
            ).fetchall()

            return render_template(
                "contacts/index.html",
                contacts=[
                    dict(row)
                    for row in rows
                ],
                counters=dict(counters),
                search=search,
                opt_in=opt_in,
                pagination=pagination_data(
                    total,
                    page,
                    per_page
                )
            )

        finally:

            conn.rollback()
            conn.close()

    @bp.get("/contatos/<int:contact_id>")
    @permission_required("contacts.view")
    def contact_detail(contact_id):

        conn = get_connection()

        try:

            conn.execute("BEGIN")

            contact = conn.execute("""
                SELECT *
                FROM contacts
                WHERE id = ?
            """, (contact_id,)).fetchone()

            if not contact:

                abort(404)

            aliases = conn.execute("""
                SELECT *
                FROM contact_aliases
                WHERE contact_id = ?
                ORDER BY id
            """, (contact_id,)).fetchall()

            consents = conn.execute("""
                SELECT *
                FROM contact_consents
                WHERE contact_id = ?
                ORDER BY id DESC
                LIMIT 100
            """, (contact_id,)).fetchall()

            counters = conn.execute("""
                SELECT
                    direction,
                    COUNT(*) AS total

                FROM messages

                WHERE contact_id = ?

                GROUP BY direction

            """, (contact_id,)).fetchall()


            groups = conn.execute("""
                SELECT
                    g.id,
                    g.name,
                    m.created_at AS membership_at

                FROM contact_group_members m

                JOIN contact_groups g
                    ON g.id = m.group_id

                WHERE m.contact_id = ?

                ORDER BY g.name

            """, (contact_id,)).fetchall()

            campaigns = conn.execute("""
                SELECT

                    c.id,
                    c.name,
                    c.template_name,
                    c.created_at,

                    r.status AS recipient_status,

                    r.message_id

                FROM campaign_recipients r

                JOIN campaigns c
                    ON c.id = r.campaign_id

                WHERE r.contact_id = ?

                ORDER BY c.id DESC

                LIMIT 100

            """, (contact_id,)).fetchall()


            return render_template(
                "contacts/detail.html",
                contact=dict(contact),
                aliases=[
                    dict(row)
                    for row in aliases
                ],
                consents=[
                    dict(row)
                    for row in consents
                ],
                groups=[
                    dict(row)
                    for row in groups
                ],
                campaigns=[
                    dict(row)
                    for row in campaigns
                ],
                counters={
                    row["direction"]: row["total"]
                    for row in counters
                }
            )

        finally:

            conn.rollback()
            conn.close()

