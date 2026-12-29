import os

from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from .number_format import br_decimal, br_currency_micros
from .views.contacts import register_contacts
from .views.templates import register_templates
from .views.messages import register_messages
from .views.inbox import register_inbox
from .views.users import register_users
from .views.audit import register_audit
from .views.alerts import register_alerts
from .views.package_updates import register_package_updates
from .views.groups import register_groups
from .views.campaigns import register_campaigns
from .views.campaign_collections import register_campaign_collections
from .views.reports import register_reports
from .views.campaign_import import register_campaign_import
from .views.campaign_recipients import register_campaign_recipients
from .views.campaign_validation import register_campaign_validation
from .views.finance import register_finance
from .views.operation import register_operation
from .views.occurrences import register_occurrences
from .views.analytics import register_analytics
from .views.campaign_actions import register_campaign_actions
from .views.campaign_monitor import register_campaign_monitor

from .views.contact_management import (
    register_contact_management
)

from datetime import timedelta

from dotenv import load_dotenv

from flask import (
    Blueprint,
    request,
    abort,
    send_file
)

from flask_wtf.csrf import CSRFProtect
from flask_login import current_user

from ..static_cache import static_url_defaults, response_cache_control
from .static_sessions import StaticAssetSessionInterface

from ..request_security import (
    DEFAULT_BODY_LIMIT, LOGIN_BODY_LIMIT, UPLOAD_BODY_LIMIT,
)

from .auth import (
    login_manager,
    register_auth
)

from .permissions import (
    has_permission,
    permission_required,
    can_export,
    ROLE_LABELS
)

from .views.dashboard import (
    register_dashboard
)


csrf = CSRFProtect()



CATEGORY_LABELS = {
    "UTILITY": "Utilidade",
    "MARKETING": "Marketing",
    "AUTHENTICATION": "Autenticação"
}


STATUS_LABELS = {
    "APPROVED": "Aprovado",
    "PENDING": "Pendente",
    "REJECTED": "Rejeitado",
    "PAUSED": "Pausado",
    "DISABLED": "Desabilitado",
    "IN_APPEAL": "Em recurso",
    "DELETED": "Excluído",

    "pending": "Pendente",
    "queued": "Na fila",
    "processing": "Processando",
    "accepted": "Aceita pela Meta",
    "sent": "Enviada",
    "delivered": "Entregue",
    "read": "Lida",
    "received": "Recebida",
    "failed": "Falha",
    "skipped": "Ignorada",
    "cancelled": "Cancelada",
    "uncertain": "Resultado incerto",

    "draft": "Rascunho",
    "ready": "Preparada",
    "scheduled": "Agendada",
    "running": "Em andamento",
    "paused": "Pausada",
    "completed": "Concluída"
}


def local_datetime(value):

    if not value:

        return "—"

    try:

        parsed = datetime.fromisoformat(
            str(value).replace("Z", "+00:00")
        )

        if parsed.tzinfo is None:

            return str(value)

        local = parsed.astimezone(
            ZoneInfo("America/Sao_Paulo")
        )

        return local.strftime(
            "%d/%m/%Y %H:%M:%S"
        )

    except (ValueError, TypeError):

        return str(value)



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

    # Preserva a preferência existente, limitada a uma hora de inatividade.
    idle_minutes = min(session_minutes, 60)
    absolute_minutes = int(os.getenv("MENSAGERIA_ADMIN_ABSOLUTE_SESSION_MINUTES", "480"))
    if not idle_minutes <= absolute_minutes <= 480:
        raise RuntimeError("Duração absoluta de sessão inválida.")

    app.config.update(

        ADMIN_IDLE_MINUTES=idle_minutes,
        ADMIN_ABSOLUTE_MINUTES=absolute_minutes,

        SECRET_KEY=secret_key,

        SESSION_COOKIE_NAME=(
            "conasems_admin_session"
        ),

        SESSION_COOKIE_SECURE=True,

        SESSION_COOKIE_HTTPONLY=True,

        SESSION_COOKIE_SAMESITE="Lax",

        SESSION_COOKIE_PATH="/admin",

        PERMANENT_SESSION_LIFETIME=timedelta(
            minutes=idle_minutes
        ),

        SESSION_REFRESH_EACH_REQUEST=True,

        WTF_CSRF_ENABLED=True,

        WTF_CSRF_CHECK_DEFAULT=False,

        WTF_CSRF_TIME_LIMIT=3600

    )

    app.session_interface = StaticAssetSessionInterface()
    login_manager.init_app(app)

    csrf.init_app(app)

    # O limite do webhook é independente da ativação da administração.
    if app.config["MAX_CONTENT_LENGTH"] is None:
        app.config["MAX_CONTENT_LENGTH"] = DEFAULT_BODY_LIMIT

    bp = Blueprint(
        "admin",
        __name__,
        url_prefix="/admin",
        template_folder="templates",
        static_folder="static",
        static_url_path="/static"
    )

    @bp.url_defaults
    def version_static_url(endpoint, values):
        static_url_defaults(bp.static_folder, endpoint, values)

    @bp.before_request
    def protect_admin():

        # Deve ocorrer antes da leitura do formulário pelo CSRF.
        # Só as duas operações de importação autorizadas precisam de 55 MiB.
        request.max_content_length = DEFAULT_BODY_LIMIT
        if request.endpoint in ("admin.login", "admin.account_security",
                                "admin.password_reset_request", "admin.password_reset_confirm",
                                "admin.user_mfa_reset"):
            request.max_content_length = LOGIN_BODY_LIMIT
        elif request.method == "POST":
            upload_permission = {
                "admin.campaign_import_upload": "campaigns.import",
                "admin.contact_quality": "contacts.manage",
            }.get(request.endpoint)
            if upload_permission and current_user.is_authenticated and has_permission(
                current_user, upload_permission
            ):
                request.max_content_length = UPLOAD_BODY_LIMIT

        if request.method in (
            "POST",
            "PUT",
            "PATCH",
            "DELETE"
        ):

            csrf.protect()

    @bp.after_request
    def security_headers(response):

        response.headers["Cache-Control"] = response_cache_control(
            bp.static_folder,
            endpoint=request.endpoint,
            filename=(request.view_args or {}).get("filename"),
            method=request.method,
            status=response.status_code,
            args=request.args,
        )

        response.headers[
            "X-Content-Type-Options"
        ] = "nosniff"

        response.headers[
            "X-Frame-Options"
        ] = "DENY"

        # A primeira resposta que contém o token usa no-referrer; a
        # página limpa preserva same-origin para o CSRF estrito do Flask-WTF.
        response.headers.setdefault("Referrer-Policy", "same-origin")
        if request.endpoint in ("admin.password_reset_request", "admin.password_reset_confirm"):
            response.headers["X-Robots-Tag"] = "noindex, nofollow, noarchive"
            if "token" in request.args:
                response.headers["Referrer-Policy"] = "no-referrer"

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
            "can_export": can_export,
            "role_labels": ROLE_LABELS,
            "category_labels": CATEGORY_LABELS,
            "status_labels": STATUS_LABELS
        }

    @bp.get("/manual")
    @permission_required("account.password")
    def user_manual():
        filename = "Manual_Conasems_Mensageria_v1.2.pdf"
        path = Path(bp.root_path) / filename
        if not path.is_file():
            abort(404)
        return send_file(path, mimetype="application/pdf",
                         as_attachment=False, download_name=filename,
                         conditional=True)

    register_auth(bp)

    register_dashboard(bp)

    register_contacts(bp)
    register_contact_management(bp)
    register_groups(bp)
    register_templates(bp)
    register_messages(bp)
    register_inbox(bp)
    register_users(bp)
    register_audit(bp)
    register_alerts(bp)
    register_package_updates(bp)
    register_campaigns(bp)
    register_campaign_collections(bp)
    register_reports(bp)
    register_campaign_import(bp)
    register_campaign_recipients(bp)
    register_campaign_validation(bp)
    register_finance(bp)
    register_operation(bp)
    register_occurrences(bp)
    register_analytics(bp)
    register_campaign_actions(bp)
    register_campaign_monitor(bp)


    bp.add_app_template_filter(
        local_datetime,
        "local_datetime"
    )

    bp.add_app_template_filter(lambda value: format(value, ",d").replace(",", "."), "br_integer")
    bp.add_app_template_filter(br_decimal, "br_decimal")
    bp.add_app_template_filter(br_currency_micros, "br_currency_micros")

    app.register_blueprint(bp)
