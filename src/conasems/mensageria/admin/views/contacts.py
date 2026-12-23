
from flask import (
    render_template,
    request,
    abort
)

from ...storage import get_connection
from ...services.contact_delivery import STATUS_SQL, STATUS_LABELS as CONTACT_STATUS_LABELS

from ..permissions import permission_required
from ...services.contact_corrections import history, replacement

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

        status = request.args.get("status", "")
        if status not in CONTACT_STATUS_LABELS:
            status = ""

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

        if status:
            filters.append("("+STATUS_SQL+") = ?")
            parameters.append(status)

        where = " AND ".join(filters)
        source = " FROM contacts c LEFT JOIN contact_delivery_health h ON h.contact_id=c.id "

        conn = get_connection()

        try:

            conn.execute("BEGIN")

            groups = conn.execute("SELECT "+STATUS_SQL+" AS operational_status, COUNT(*) AS total"
                                  +source+" GROUP BY operational_status").fetchall()
            counters = {key:0 for key in CONTACT_STATUS_LABELS}
            counters.update({row["operational_status"]:row["total"] for row in groups})
            counters["total"] = sum(counters.values())

            total = conn.execute("SELECT COUNT(*) "+source+" WHERE "+where,parameters).fetchone()[0]

            rows = conn.execute(
                """
                SELECT c.*, COALESCE(h.consecutive_failures,0) AS consecutive_failures,
                """
                + STATUS_SQL + " AS operational_status " + source + " WHERE "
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
                status=status,
                contact_status_labels=CONTACT_STATUS_LABELS,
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

            contact = conn.execute("SELECT c.*, "+STATUS_SQL+" AS operational_status "
                "FROM contacts c LEFT JOIN contact_delivery_health h ON h.contact_id=c.id WHERE c.id=?",
                (contact_id,)).fetchone()
            health = conn.execute("SELECT * FROM contact_delivery_health WHERE contact_id=?",
                                  (contact_id,)).fetchone()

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
                health=dict(health) if health else {},
                delivery_history=history(conn,contact_id),
                replaced=bool(replacement(conn,contact_id)),
                contact_status_labels=CONTACT_STATUS_LABELS,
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

