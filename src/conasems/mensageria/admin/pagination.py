
import math

from flask import request, url_for


def get_pagination(default=25, maximum=100):

    page = request.args.get(
        "page", 1, type=int
    )

    per_page = request.args.get(
        "per_page", default, type=int
    )

    page = max(1, min(page, 100000))

    per_page = max(
        1,
        min(per_page, maximum)
    )

    return page, per_page


def pagination_data(total, page, per_page, **route_params):

    pages = max(
        1,
        math.ceil(total / per_page)
    )

    arguments = request.args.to_dict()

    def page_url(number):

        params = dict(arguments)

        params.update(route_params)

        params["page"] = number

        return url_for(
            request.endpoint,
            **params
        )

    return {
        "total": total,
        "page": page,
        "pages": pages,
        "per_page": per_page,
        "first": (
            (page - 1) * per_page + 1
            if total and page <= pages else 0
        ),
        "last": (
            min(page * per_page, total)
            if page <= pages else 0
        ),
        "previous_url": (
            page_url(page - 1)
            if page > 1 else None
        ),
        "next_url": (
            page_url(page + 1)
            if page < pages else None
        )
    }

