
import base64
from io import BytesIO
import sqlite3

from flask import (
    render_template,
    request,
    redirect,
    url_for,
    flash,
    session,
    abort,
    current_app,
    has_request_context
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
from ..exceptions import MensageriaError
from ..services.mfa import MFAService, ERROR, provisioning_uri, required
from ..services.login_protection import trusted_client_ip
from ..services.admin_sessions import SessionService
from ..services.password_reset import ResetService, GENERIC, INVALID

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

    def __init__(self, data, mfa_verified=False):

        self.id = data["id"]
        self.username = data["username"]
        self.name = data["name"]
        self.email = data["email"]
        self.role = data["role"]
        self.mfa_verified = mfa_verified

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
            + (":mfa" if self.mfa_verified else "")
        )


def mfa_service():
    return MFAService(AdminUserService.audit, connect=get_connection)


def session_service():
    return SessionService(AdminUserService.audit, connect=get_connection,
                          idle_minutes=current_app.config["ADMIN_IDLE_MINUTES"],
                          absolute_minutes=current_app.config["ADMIN_ABSOLUTE_MINUTES"])


@login_manager.user_loader
def load_user(identity):
    if not has_request_context():
        return None
    token = session.get("admin_session_token")
    if not token:
        session.clear()  # Cookies emitidos antes desta etapa não são aceitos.
        return None
    background = request.method in ("GET", "HEAD") and (
        request.headers.get("X-Mensageria-Background") == "1"
        or request.args.get("_auto_refresh") == "1"
        or request.endpoint == "admin.static"
    )
    try:
        data = session_service().validate(token, identity, touch=not background)
    except sqlite3.Error:
        abort(503)  # Falha fechada: banco indisponível não libera acesso.
    if not data:
        session.clear()
        return None
    return AdminUser(data, mfa_verified=bool(data["mfa_verified"]))


def client_ip():
    return trusted_client_ip(request.remote_addr, request.headers.get("X-Real-IP"))


def home(role):
    return url_for("admin.inbox" if role=="operator" else "admin.dashboard")


def complete_login(result):
    token = session_service().issue(result,client_ip())
    session.clear()
    session.permanent = True
    session["admin_session_token"] = token
    login_user(AdminUser(result["user"],mfa_verified=result["verified"]),remember=False)
    if result.get("codes"):
        # Exibidos somente nesta resposta; não fazer flash nem guardar no cookie.
        return render_template("auth/mfa_recovery.html",codes=result["codes"],destination=home(result["user"]["role"]))
    return redirect(home(result["user"]["role"]),code=303)


def qr_data(username,secret):
    import qrcode
    from qrcode.image.svg import SvgPathImage
    image = qrcode.make(provisioning_uri(username,secret),image_factory=SvgPathImage, border=4)
    stream = BytesIO()
    image.save(stream)
    return "data:image/svg+xml;base64," + base64.b64encode(stream.getvalue()).decode("ascii")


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
            return redirect(home(current_user.role))

        service = mfa_service()
        pending = session.get("mfa_pending")
        try:
            if pending:
                if request.method=="POST" and request.form.get("action")=="cancel":
                    service.cancel(pending)
                    session.clear()
                    return redirect(url_for("admin.login"),code=303)
                state = service.inspect(pending)
                if not state:
                    session.pop("mfa_pending",None)
                    flash(ERROR,"danger")
                    return redirect(url_for("admin.login"),code=303)
                if request.method=="POST":
                    result = service.finish(pending,request.form.get("code",""),
                                            request.form.get("reset_code",""),client_ip())
                    if result:
                        return complete_login(result)
                    flash(ERROR,"danger")
                    return redirect(url_for("admin.login"),code=303)
                image = qr_data(state["username"],state["secret"]) if state["setup"] else None
                return render_template("auth/mfa.html",state=state,qr=image)

            form = LoginForm()
            if form.validate_on_submit():
                data = AdminUserService().authenticate(form.username.data,form.password.data,
                                                       ip_address=client_ip(),primary_only=True)
                result = service.start(data,client_ip()) if data else None
                if result and "token" in result:
                    # Não existe identidade Flask-Login nesta etapa.
                    session.clear()
                    session["mfa_pending"] = result["token"]
                    return redirect(url_for("admin.login"),code=303)
                if result:
                    return complete_login(result)
                flash("Credenciais inválidas ou acesso temporariamente bloqueado.","danger")
            return render_template("auth/login.html",form=form,reset_available=ResetService().available())
        except MensageriaError:
            session.clear()
            flash("Autenticação indisponível. Contate a administração.","danger")
            return redirect(url_for("admin.login"),code=303)

    @bp.route("/recuperar-senha", methods=["GET", "POST"])
    def password_reset_request():
        service=ResetService()
        if not service.available(): abort(404)
        if current_user.is_authenticated:
            return redirect(url_for("admin.account_security"),code=303)
        if request.method=="POST":
            try:
                service.request(request.form.get("username",""),client_ip())
            except (sqlite3.Error, MensageriaError):
                # Mesmo retorno para usuário válido, inexistente, bloqueado
                # ou fila indisponível. Erros de infraestrutura ficam no log.
                current_app.logger.warning("Fila de recuperação de senha indisponível.")
            flash(GENERIC,"success")
            return redirect(url_for("admin.password_reset_request"),code=303)
        return render_template("auth/password_reset_request.html")

    @bp.route("/redefinir-senha", methods=["GET", "POST"])
    def password_reset_confirm():
        service=ResetService()
        if not service.available(): abort(404)
        if current_user.is_authenticated:
            response=redirect(url_for("admin.account_security"),code=303)
            response.headers["Referrer-Policy"]="no-referrer"
            return response
        if request.method=="GET" and "token" in request.args:
            # GET nunca consome o link. A sessão temporária não autentica
            # o usuário. Redirecionar para uma URL sem token antes do form.
            incoming=request.args.get("token","")
            try:
                valid=service.valid(incoming)
            except sqlite3.Error:
                valid=False
            session.clear()
            if valid:
                session["password_reset_token"]=incoming
            response=redirect(url_for("admin.password_reset_confirm"),code=303)
            response.headers["Referrer-Policy"]="no-referrer"
            return response
        token=session.get("password_reset_token")
        if request.method=="POST":
            try:
                changed=service.consume(token,request.form.get("password",""),
                                        request.form.get("confirmation",""),client_ip())
                if changed:
                    session.clear()
                    flash("Senha redefinida. Entre novamente com sua nova senha.","success")
                    return redirect(url_for("admin.login"),code=303)
            except MensageriaError:
                flash("Informe uma senha de 12 a 128 caracteres e confirme-a.","warning")
                return redirect(url_for("admin.password_reset_confirm"),code=303)
            except sqlite3.Error:
                current_app.logger.warning("Recuperação de senha indisponível.")
            session.pop("password_reset_token",None)
            flash(INVALID,"warning")
            return redirect(url_for("admin.password_reset_request"),code=303)
        try:
            valid=service.valid(token)
        except sqlite3.Error:
            valid=False
        if not valid:
            session.pop("password_reset_token",None)
        return render_template("auth/password_reset_confirm.html",valid=valid,invalid=INVALID)

    @bp.route("/minha-seguranca",methods=["GET","POST"])
    @login_required
    def account_security():
        service = mfa_service()
        status = service.status(current_user.id)
        if not status:
            abort(403)
        item = status[0]
        if request.method=="POST":
            # A opção voluntária é exclusiva do perfil de consulta sem MFA.
            if required(current_user.role) or item["enrolled"] or item["reset_pending"]:
                abort(403)
            try:
                password = request.form.get("current_password","")
                data = AdminUserService().authenticate(current_user.username,password,
                                                       ip_address=client_ip(),primary_only=True)
                result = service.start(data,client_ip(),force_setup=True) if data else None
                if not result or "token" not in result:
                    flash("Credenciais inválidas ou acesso temporariamente bloqueado.","danger")
                else:
                    session_service().logout(session.get("admin_session_token"),client_ip())
                    logout_user()
                    session.clear()
                    session["mfa_pending"] = result["token"]
                    return redirect(url_for("admin.login"),code=303)
            except MensageriaError:
                flash("Autenticação indisponível. Contate a administração.","danger")
            return redirect(url_for("admin.account_security",_anchor="mfa"),code=303)
        sessions = session_service()
        try:
            target, items = sessions.list(session.get("admin_session_token"))
        except MensageriaError:
            abort(403)
        return render_template(
            "users/security.html", item=item, mandatory=required(current_user.role),
            own=True, target=target, items=items, idle=sessions.idle//60,
            absolute=sessions.absolute//60,
            password_version=current_user.session_version,
            password_action=url_for("admin.account_password"),
        )

    @bp.post("/logout")
    @login_required
    def logout():

        session_service().logout(session.get("admin_session_token"),client_ip())
        logout_user()
        session.clear()
        return redirect(url_for("admin.login"))

    @bp.route("/minhas-sessoes",methods=["GET","POST"])
    @login_required
    def account_sessions():
        service = session_service()
        token = session.get("admin_session_token")
        if request.method=="POST":
            try:
                action = request.form.get("action")
                if action not in ("revoke","others"):
                    abort(400)
                count, own = service.revoke(
                    token, session_id=request.form.get("session_id",type=int),
                    others=action=="others",ip=client_ip())
                if own:
                    logout_user()
                    session.clear()
                    return redirect(url_for("admin.login"),code=303)
                flash(f"Sessões encerradas: {count:,}".replace(",", "."),"success")
            except MensageriaError as exc:
                flash(str(exc),"warning")
            return redirect(url_for("admin.account_security",_anchor="sessoes"),code=303)
        return redirect(url_for("admin.account_security",_anchor="sessoes"),code=302)

    @bp.route("/administracao/usuarios/<int:user_id>/sessoes",methods=["GET","POST"])
    @login_required
    def user_sessions(user_id):
        if current_user.role!="admin":
            abort(403)
        service=session_service()
        token=session.get("admin_session_token")
        if request.method=="POST":
            try:
                count,own=service.revoke(token,target=user_id,all_target=True,ip=client_ip())
                if own:
                    logout_user()
                    session.clear()
                    return redirect(url_for("admin.login"),code=303)
                flash(f"Sessões encerradas: {count:,}".replace(",", "."),"success")
            except MensageriaError as exc:
                flash(str(exc),"warning")
            return redirect(url_for("admin.user_sessions",user_id=user_id),code=303)
        try:
            user,items=service.list(token,target=user_id)
        except MensageriaError:
            abort(404)
        return render_template("users/sessions.html",target=user,items=items,own=False,
                               idle=service.idle//60,absolute=service.absolute//60)
