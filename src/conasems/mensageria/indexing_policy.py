"""Política de rastreamento para uma aplicação administrativa privada."""

ROBOTS_TXT = "User-agent: *\nDisallow: /\n"
ROBOTS_TAG = "noindex, nofollow, nosnippet, noarchive"


def robots_txt():
    return ROBOTS_TXT, 200, {
        "Content-Type": "text/plain; charset=utf-8",
        "Cache-Control": "public, max-age=300",
    }


def indexing_headers(response):
    response.headers["X-Robots-Tag"] = ROBOTS_TAG
    return response


def register_indexing(app):
    """Não modifica autenticação, controle de acesso nem conteúdo das respostas."""
    app.get("/robots.txt")(robots_txt)
    app.after_request(indexing_headers)
