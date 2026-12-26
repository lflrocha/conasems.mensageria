"""Recursos estáticos não renovam a sessão administrativa.

O cache permanece privado e é restrito ao endpoint estático nativo do Flask.
Se houver alteração da sessão ou Vary: Cookie explícito, não armazena a resposta.
"""
from flask import request
from flask.sessions import SecureCookieSessionInterface

from ..static_cache import STATIC_FILES, VERSIONED, REVALIDATE, NO_STORE


class StaticAssetSessionInterface(SecureCookieSessionInterface):
    def save_session(self, app, session, response):
        if (request.endpoint == "admin.static"
                and request.method in ("GET", "HEAD")
                and (request.view_args or {}).get("filename") in STATIC_FILES
                and response.status_code in (200, 304)
                and response.headers.get("Cache-Control") in (VERSIONED, REVALIDATE)):
            if not session.modified and "Cookie" not in response.vary:
                # Não emitir Set-Cookie ou Vary: Cookie para um arquivo fixo.
                return
            response.headers["Cache-Control"] = NO_STORE
        return super().save_session(app, session, response)
