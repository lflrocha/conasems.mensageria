from ...services.retry_gate import is_retry_set
from ...services.campaign_retries import draft_review
from ...services.campaign_deletion import review as deletion_review

from flask import (
    request,
    render_template,
    redirect,
    url_for,
    flash,
    abort
)

from flask_login import current_user

from ...storage import get_connection
from ...exceptions import MensageriaError
from ...services.campaigns import CampaignService
from ...services.campaign_collection_creation import collection_for_set

from ..permissions import permission_required, has_permission

from ..pagination import (
    get_pagination,
    pagination_data
)


def get_campaign(campaign_id):

    conn = get_connection()

    try:

        row = conn.execute("""
            SELECT *
            FROM campaigns
            WHERE id = ?
        """, (campaign_id,)).fetchone()

        if row is None:
            abort(404)

        return dict(row)

    finally:

        conn.close()


def approved_templates():

    conn = get_connection()

    try:

        rows = conn.execute("""
            SELECT
                id,
                name,
                language,
                category

            FROM templates

            WHERE status = 'APPROVED'

            ORDER BY name, language

        """).fetchall()

        return [dict(row) for row in rows]

    finally:

        conn.close()


def register_campaigns(bp):

    @bp.get("/campanhas")
    @permission_required("campaigns.view")
    def campaigns():

        search = request.args.get(
            "search", ""
        ).strip()[:200]

        status = request.args.get(
            "status", ""
        )

        page, per_page = get_pagination()

        filters = ["1 = 1"]
        params = []

        if search:

            filters.append("""
                (
                    c.name LIKE ?
                    OR c.description LIKE ?
                    OR c.template_name LIKE ?
                )
            """)

            params.extend(
                [f"%{search}%"] * 3
            )

        if status:

            filters.append("c.status = ?")
            params.append(status)

        where = " AND ".join(filters)

        conn = get_connection()

        try:

            conn.execute("BEGIN")

            counters = conn.execute("""
                SELECT

                    COUNT(*) AS total,

                    COALESCE(SUM(
                        CASE WHEN status = 'draft'
                        THEN 1 ELSE 0 END
                    ), 0) AS drafts,

                    COALESCE(SUM(
                        CASE WHEN status IN (
                            'scheduled', 'running'
                        )
                        THEN 1 ELSE 0 END
                    ), 0) AS active,

                    COALESCE(SUM(
                        CASE WHEN status = 'completed'
                        THEN 1 ELSE 0 END
                    ), 0) AS completed

                FROM campaigns

            """).fetchone()

            total = conn.execute(
                "SELECT COUNT(*) FROM campaigns c WHERE "
                + where,
                params
            ).fetchone()[0]

            rows = conn.execute(
                """
                SELECT

                    c.*,

                    (
                        SELECT COUNT(*)

                        FROM campaign_recipients r

                        WHERE r.campaign_id = c.id

                    ) AS recipients

                FROM campaigns c

                WHERE
                """
                + where
                + """
                ORDER BY c.id DESC

                LIMIT ? OFFSET ?
                """,
                (
                    *params,
                    per_page,
                    (page - 1) * per_page
                )
            ).fetchall()

            return render_template(
                "campaigns/index.html",
                campaigns=[
                    dict(row)
                    for row in rows
                ],
                counters=dict(counters),
                search=search,
                status=status,
                pagination=pagination_data(
                    total,
                    page,
                    per_page
                )
            )

        finally:

            conn.rollback()
            conn.close()

    @bp.route(
        "/campanhas/nova",
        methods=["GET", "POST"]
    )
    @permission_required("campaigns.create")
    def campaign_create():

        templates = approved_templates()

        values = {
            "name": "",
            "description": "",
            "template_id": ""
        }

        if request.method == "POST":

            values = {
                "name": request.form.get(
                    "name", ""
                ).strip(),

                "description": request.form.get(
                    "description", ""
                ).strip(),

                "template_id": request.form.get(
                    "template_id", ""
                )
            }

            try:

                if not values["name"]:

                    raise MensageriaError(
                        "Informe o nome da campanha."
                    )

                if len(values["name"]) > 200:

                    raise MensageriaError(
                        "Nome excede 200 caracteres."
                    )

                if len(values["description"]) > 2000:

                    raise MensageriaError(
                        "Descricao excede 2000 caracteres."
                    )

                selected = next(
                    (
                        item for item in templates
                        if str(item["id"])
                        == values["template_id"]
                    ),
                    None
                )

                if selected is None:

                    raise MensageriaError(
                        "Selecione um template aprovado."
                    )

                result = CampaignService().create(
                    name=values["name"],
                    description=values["description"],
                    template_name=selected["name"],
                    language=selected["language"],
                    created_by=current_user.username
                )

                campaign_id = (
                    result["id"]
                    if isinstance(result, dict)
                    else result
                )

                flash(
                    "Rascunho da campanha criado.",
                    "success"
                )

                return redirect(
                    url_for(
                        "admin.campaign_detail",
                        campaign_id=campaign_id
                    )
                )

            except MensageriaError as exc:

                flash(str(exc), "danger")

        return render_template(
            "campaigns/form.html",
            campaign=values,
            templates=templates,
            editing=False
        )

    @bp.get("/campanhas/<int:campaign_id>")
    @permission_required("campaigns.view")
    def campaign_detail(campaign_id):

        conn = get_connection()

        try:

            conn.execute("BEGIN")

            row = conn.execute("""
                SELECT *
                FROM campaigns
                WHERE id = ?
            """, (campaign_id,)).fetchone()

            if row is None:
                abort(404)

            campaign = dict(row)

            statistics = conn.execute("""
                SELECT
                    status,
                    COUNT(*) AS total

                FROM campaign_recipients

                WHERE campaign_id = ?

                GROUP BY status

            """, (campaign_id,)).fetchall()

            statistics = {
                item["status"]: item["total"]
                for item in statistics
            }

            template = conn.execute("""
                SELECT
                    id,
                    name,
                    language,
                    category,
                    status

                FROM templates

                WHERE name = ?
                  AND language = ?

                ORDER BY updated_at DESC

                LIMIT 1

            """, (
                campaign["template_name"],
                campaign["language"]
            )).fetchone()

            return render_template(
                "campaigns/detail.html",
                retry_set=is_retry_set(conn,campaign_id),
                retry_review=draft_review(conn,campaign_id),
                can_delete=has_permission(current_user,"campaigns.delete") and deletion_review(conn,"set",campaign_id)["allowed"],
                collection=collection_for_set(conn, campaign_id),
                campaign=campaign,
                statistics=statistics,
                total=sum(statistics.values()),
                template=(
                    dict(template)
                    if template else None
                )
            )

        finally:

            conn.rollback()
            conn.close()

