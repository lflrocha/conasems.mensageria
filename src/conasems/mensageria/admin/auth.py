
from flask import (
    render_template,
    request,
    redirect,
    url_for,
    flash,
    session
)

from flask_login import (
    UserMixin,
    LoginManager,
    current_user,
    login_user,
    logout_user,
    login_required
)

from flask_wtf import FlaskForm

from wtforms import (
    StringField,
    PasswordField,
    SubmitField
)

from wtforms.validators import (
    DataRequired,
    Length
)

from ..storage import get_connection
from ..services.login_protection import trusted_client_ip

from ..services.admin_users import (
    AdminUserService
)


login_manager = LoginManager()

login_manager.login_view = "admin.login"

login_manager.login_message = (
    "Entre na plataforma para continuar."
)

login_manager.login_message_category = "warning"

login_manager.session_protection = "strong"


class AdminUser(UserMixin):

    def __init__(self, data):

        self.id = data["id"]
        self.username = data["username"]
        self.name = data["name"]
        self.email = data["email"]
        self.role = data["role"]

        self.active = bool(
            data["active"]
        )

        self.session_version = (
            data["session_version"]
        )

    @property
    def is_active(self):

        return self.active

    def get_id(self):

        return (
            f"{self.id}:"
            f"{self.session_version}"
        )


@login_manager.user_loader
def load_user(identity):

    try:

        user_id, version = identity.split(":")

        user_id = int(user_id)
        version = int(version)

    except (ValueError, AttributeError):

        return None

    data = AdminUserService().get(user_id)

    if not data or not data["active"]:

        return None

    if data["session_version"] != version:

        return None

    return AdminUser(data)


class LoginForm(FlaskForm):

    username = StringField(
        "Usuario",
        validators=[
            DataRequired(),
            Length(min=3, max=64)
        ]
    )

    password = PasswordField(
        "Senha",
        validators=[
            DataRequired(),
            Length(max=128)
        ]
    )

    submit = SubmitField(
        "Entrar na plataforma"
    )


def register_auth(bp):

    @bp.route(
        "/login",
        methods=["GET", "POST"]
    )
    def login():

        if current_user.is_authenticated:

            return redirect(
                url_for("admin.inbox" if current_user.role=="operator" else "admin.dashboard")
            )

        form = LoginForm()

        if form.validate_on_submit():

            service = AdminUserService()

            data = service.authenticate(
                username=form.username.data,
                password=form.password.data,
                ip_address=trusted_client_ip(request.remote_addr, request.headers.get("X-Real-IP"))
            )

            if data:

                session.clear()
                session.permanent = True

                login_user(
                    AdminUser(data),
                    remember=False
                )

                return redirect(
                    url_for("admin.inbox" if current_user.role=="operator" else "admin.dashboard")
                )

            flash(
                "Credenciais invalidas ou acesso "
                "temporariamente bloqueado.",
                "danger"
            )

        return render_template(
            "auth/login.html",
            form=form
        )

    @bp.post("/logout")
    @login_required
    def logout():

        conn = get_connection()

        try:

            AdminUserService.audit(
                conn,
                action="logout",
                outcome="success",
                user_id=current_user.id,
                username=current_user.username,
                ip_address=trusted_client_ip(request.remote_addr, request.headers.get("X-Real-IP"))
            )

            conn.commit()

        finally:

            conn.close()

        logout_user()

        session.clear()

        return redirect(
            url_for("admin.login")
        )

