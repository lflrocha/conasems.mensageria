
import os

from datetime import timedelta

from dotenv import load_dotenv

from flask import (
    Blueprint,
    request,
    abort
)

from flask_wtf.csrf import CSRFProtect

from .auth import (
    login_manager,
    register_auth
)

from .permissions import (
    has_permission,
    ROLE_LABELS
)

from .views.dashboard import (
    register_dashboard
)


csrf = CSRFProtect()


def init_admin(app):

    load_dotenv()

    enabled = (
        os.getenv(
            "MENSAGERIA_ADMIN_ENABLED",
            "false"
        ).strip().lower() == "true"
    )

    if not enabled:

        return

    secret_key = os.getenv(
        "MENSAGERIA_ADMIN_SECRET_KEY"
    )

    if (
        not secret_key
        or len(secret_key) < 64
    ):

        raise RuntimeError(
            "Chave de sessao administrativa "
            "invalida."
        )

    session_minutes = int(
        os.getenv(
            "MENSAGERIA_ADMIN_SESSION_MINUTES",
            "60"
        )
    )

    if not 5 <= session_minutes <= 480:

        raise RuntimeError(
            "Duracao de sessao invalida."
        )

    app.config.update(

        SECRET_KEY=secret_key,

        SESSION_COOKIE_NAME=(
            "conasems_admin_session"
        ),

        SESSION_COOKIE_SECURE=True,

        SESSION_COOKIE_HTTPONLY=True,

        SESSION_COOKIE_SAMESITE="Lax",

        SESSION_COOKIE_PATH="/admin",

        PERMANENT_SESSION_LIFETIME=timedelta(
            minutes=session_minutes
        ),

        SESSION_REFRESH_EACH_REQUEST=True,

        WTF_CSRF_ENABLED=True,

        WTF_CSRF_CHECK_DEFAULT=False,

        WTF_CSRF_TIME_LIMIT=3600

    )

    login_manager.init_app(app)

    csrf.init_app(app)

    bp = Blueprint(
        "admin",
        __name__,
        url_prefix="/admin",
        template_folder="templates",
        static_folder="static",
        static_url_path="/static"
    )

    @bp.before_request
    def protect_admin():

        if request.method in (
            "POST",
            "PUT",
            "PATCH",
            "DELETE"
        ):

            csrf.protect()

    @bp.after_request
    def security_headers(response):

        response.headers[
            "Cache-Control"
        ] = "no-store"

        response.headers[
            "X-Content-Type-Options"
        ] = "nosniff"

        response.headers[
            "X-Frame-Options"
        ] = "DENY"

        response.headers[
            "Referrer-Policy"
        ] = "same-origin"

        response.headers[
            "Content-Security-Policy"
        ] = (
            "default-src 'self'; "
            "script-src 'self'; "
            "style-src 'self'; "
            "img-src 'self' data:; "
            "font-src 'self'; "
            "connect-src 'self'; "
            "form-action 'self'; "
            "frame-ancestors 'none'; "
            "base-uri 'self'; "
            "object-src 'none'"
        )

        return response

    @bp.context_processor
    def template_context():

        return {
            "has_permission": has_permission,
            "role_labels": ROLE_LABELS
        }

    register_auth(bp)

    register_dashboard(bp)

    app.register_blueprint(bp)

