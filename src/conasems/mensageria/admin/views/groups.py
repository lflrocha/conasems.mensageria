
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
from ...services.groups import GroupService

from ..permissions import permission_required

from ..pagination import (
    get_pagination,
    pagination_data
)


def actor():

    return {
        "id": current_user.id,
        "username": current_user.username
    }


def get_group(group_id):

    try:

        return GroupService().get(
            group_id
        )

    except MensageriaError:

        abort(404)


def register_groups(bp):

    @bp.get("/contatos/grupos")
    @permission_required("groups.view")
    def groups():

        search = request.args.get(
            "search", ""
        ).strip()[:200]

        page, per_page = get_pagination()

        result = GroupService().list(
            search=search,
            limit=per_page,
            offset=(page - 1) * per_page
        )

        return render_template(
            "groups/index.html",
            groups=result["groups"],
            search=search,
            pagination=pagination_data(
                result["total"],
                page,
                per_page
            )
        )

    @bp.route(
        "/contatos/grupos/novo",
        methods=["GET", "POST"]
    )
    @permission_required("groups.manage")
    def group_create():

        values = {
            "name": "",
            "description": ""
        }

        if request.method == "POST":

            values = {
                "name": request.form.get("name", ""),
                "description": request.form.get(
                    "description", ""
                )
            }

            try:

                group_id = GroupService().create(
                    actor=actor(),
                    **values
                )

                flash(
                    "Grupo criado com sucesso.",
                    "success"
                )

                return redirect(
                    url_for(
                        "admin.group_detail",
                        group_id=group_id
                    )
                )

            except MensageriaError as exc:

                flash(str(exc), "danger")

        return render_template(
            "groups/form.html",
            group=values,
            editing=False
        )

    @bp.get("/contatos/grupos/<int:group_id>")
    @permission_required("groups.view")
    def group_detail(group_id):

        group = get_group(group_id)

        search = request.args.get(
            "search", ""
        ).strip()[:200]

        page, per_page = get_pagination()

        result = GroupService().members(
            group_id,
            search=search,
            limit=per_page,
            offset=(page - 1) * per_page
        )

        pagination = pagination_data(
            result["total"],
            page,
            per_page,
            group_id=group_id
        )

        return render_template(
            "groups/detail.html",
            group=group,
            contacts=result["contacts"],
            search=search,
            pagination=pagination
        )

    @bp.route(
        "/contatos/grupos/<int:group_id>/editar",
        methods=["GET", "POST"]
    )
    @permission_required("groups.manage")
    def group_edit(group_id):

        group = get_group(group_id)

        if request.method == "POST":

            group["name"] = request.form.get(
                "name", ""
            )

            group["description"] = request.form.get(
                "description", ""
            )

            try:

                GroupService().update(
                    group_id=group_id,
                    name=group["name"],
                    description=group["description"],
                    actor=actor()
                )

                flash(
                    "Grupo atualizado.",
                    "success"
                )

                return redirect(
                    url_for(
                        "admin.group_detail",
                        group_id=group_id
                    )
                )

            except MensageriaError as exc:

                flash(str(exc), "danger")

        return render_template(
            "groups/form.html",
            group=group,
            editing=True
        )

    @bp.route(
        "/contatos/grupos/<int:group_id>/adicionar",
        methods=["GET", "POST"]
    )
    @permission_required("groups.manage")
    def group_add_members(group_id):

        group = get_group(group_id)

        if request.method == "POST":

            raw_ids = request.form.getlist(
                "contact_id"
            )

            try:

                if not raw_ids:

                    raise MensageriaError(
                        "Selecione pelo menos um contato."
                    )

                if len(raw_ids) > 100:

                    raise MensageriaError(
                        "Limite de 100 contatos por operacao."
                    )

                result = GroupService().add_members(
                    group_id,
                    raw_ids,
                    actor()
                )

                flash(
                    f"{result['added']} contato(s) "
                    "adicionado(s) ao grupo.",
                    "success"
                )

                return redirect(
                    url_for(
                        "admin.group_detail",
                        group_id=group_id
                    )
                )

            except (MensageriaError, ValueError):

                flash(
                    "Nao foi possivel adicionar os contatos. "
                    "Confira os registros selecionados.",
                    "danger"
                )

        search = request.args.get(
            "search", ""
        ).strip()[:200]

        page, per_page = get_pagination(
            default=25,
            maximum=100
        )

        conn = get_connection()

        try:

            base = """
                FROM contacts c

                WHERE NOT EXISTS (

                    SELECT 1

                    FROM contact_group_members m

                    WHERE m.contact_id = c.id
                      AND m.group_id = ?

                )

                AND (
                    c.name LIKE ?
                    OR c.phone LIKE ?
                    OR c.wa_id LIKE ?
                )
            """

            params = (
                group_id,
                f"%{search}%",
                f"%{search}%",
                f"%{search}%"
            )

            total = conn.execute(
                "SELECT COUNT(*) " + base,
                params
            ).fetchone()[0]

            rows = conn.execute(
                "SELECT c.* "
                + base
                + """
                ORDER BY c.name COLLATE NOCASE, c.id
                LIMIT ? OFFSET ?
                """,
                (
                    *params,
                    per_page,
                    (page - 1) * per_page
                )
            ).fetchall()

            return render_template(
                "groups/add_members.html",
                group=group,
                contacts=[
                    dict(row)
                    for row in rows
                ],
                search=search,
                pagination=pagination_data(
                    total,
                    page,
                    per_page,
                    group_id=group_id
                )
            )

        finally:

            conn.close()

    @bp.post(
        "/contatos/grupos/<int:group_id>"
        "/remover/<int:contact_id>"
    )
    @permission_required("groups.manage")
    def group_remove_member(
        group_id,
        contact_id
    ):

        get_group(group_id)

        GroupService().remove_member(
            group_id,
            contact_id,
            actor()
        )

        flash(
            "Contato desvinculado do grupo.",
            "success"
        )

        return redirect(
            url_for(
                "admin.group_detail",
                group_id=group_id
            )
        )

    @bp.route(
        "/contatos/grupos/<int:group_id>/excluir",
        methods=["GET", "POST"]
    )
    @permission_required("groups.delete")
    def group_delete(group_id):

        group = get_group(group_id)

        if request.method == "POST":

            if request.form.get("confirm") != "yes":

                flash(
                    "Confirme a exclusao.",
                    "danger"
                )

            else:

                GroupService().delete(
                    group_id,
                    actor()
                )

                flash(
                    "Grupo excluido. "
                    "Os contatos foram preservados.",
                    "success"
                )

                return redirect(
                    url_for("admin.groups")
                )

        return render_template(
            "groups/delete.html",
            group=group
        )

