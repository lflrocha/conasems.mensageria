"""Telas de administração de equipe e senha pessoal."""
import os
from flask import render_template, request, redirect, url_for, flash, abort, session
from flask_login import current_user, login_required, logout_user
from ...storage import get_connection
from ...exceptions import MensageriaError
from ...services import user_management as service
from ...services import mfa_admin_reset
from ...services.admin_users import AdminUserService
from .. import auth
from ..permissions import permission_required
from ...access_policy import GROUPS,ROLE_LABELS,role_allowed
from ...services.inbox_replies import enabled as replies_enabled

def register_users(bp):
    @bp.get("/administracao/usuarios")
    @permission_required("users.manage")
    def users():
        c=get_connection()
        try:
            service.administrator(c,current_user.id)
            return render_template("users/index.html",users=service.users(c),
                reply_config={"enabled":replies_enabled(),
                    "staff":os.getenv("MENSAGERIA_INBOX_REPLY_STAFF_ENABLED","false").strip().lower()=="true",
                    "test":bool(os.getenv("MENSAGERIA_INBOX_REPLY_TEST_CONTACT_ID","").strip())})
        finally:
            c.close()

    @bp.get("/administracao/perfis")
    @permission_required("users.manage")
    def user_roles():
        return render_template("users/roles.html",groups=GROUPS,roles=ROLE_LABELS,role_allowed=role_allowed)

    @bp.route("/administracao/usuarios/novo",methods=["GET","POST"])
    @permission_required("users.manage")
    def user_create():
        if request.method=="POST":
            role=request.form.get("role","viewer")
            values={k:request.form.get(k,"") for k in ("username","name","email")}
            values.update(role=role,reply_enabled=request.form.get("reply_enabled")=="1",active=True)
            try:
                user_id=service.create(current_user.id,**{k:values[k] for k in ("username","name","email","role")},
                    reply=values["reply_enabled"],password=request.form.get("password",""),
                    confirmation=request.form.get("confirmation",""),ip=request.remote_addr)
                flash("Usuário cadastrado.","success")
                return redirect(url_for("admin.users"),code=303)
            except MensageriaError as exc:
                flash(str(exc),"warning")
                return render_template("users/form.html",item=values,creating=True)
        return render_template("users/form.html",creating=True,
                               item={"username":"","name":"","email":"","role":"operator","reply_enabled":False,"active":True})

    @bp.route("/administracao/usuarios/<int:user_id>",methods=["GET","POST"])
    @permission_required("users.manage")
    def user_edit(user_id):
        c=get_connection()
        try:
            service.administrator(c,current_user.id)
            item=next((u for u in service.users(c) if u["id"]==user_id),None)
        finally:
            c.close()
        if not item:
            abort(404)
        if request.method=="POST":
            try:
                service.edit(current_user.id,user_id,request.form.get("version",type=int),
                    request.form.get("name",""),request.form.get("email",""),request.form.get("role",""),
                    request.form.get("active")=="1",request.form.get("reply_enabled")=="1",request.remote_addr)
                flash("Cadastro atualizado.","success")
                return redirect(url_for("admin.users"),code=303)
            except MensageriaError as exc:
                flash(str(exc),"warning")
                return redirect(url_for("admin.user_edit",user_id=user_id),code=303)
        return render_template("users/form.html",item=item,creating=False)

    @bp.route("/administracao/usuarios/<int:user_id>/mfa",methods=["GET","POST"])
    @permission_required("users.manage")
    def user_mfa_reset(user_id):
        if user_id == current_user.id:
            abort(403)
        c = get_connection()
        try:
            service.administrator(c,current_user.id)
            item = next((u for u in service.users(c) if u["id"]==user_id),None)
        finally:
            c.close()
        if not item:
            abort(404)
        if not item["active"] or not (item["mfa_enrolled"] or item["mfa_reset_pending"]):
            abort(409)
        if request.method == "POST":
            if request.form.get("confirm") != "1":
                flash("Confirme a redefinição do MFA.","warning")
                return redirect(url_for("admin.user_mfa_reset",user_id=user_id),code=303)
            try:
                result = mfa_admin_reset.reset(
                    auth.mfa_service(),auth.session_service(),AdminUserService(),
                    token=session.get("admin_session_token"),identity=current_user.get_id(),
                    target_id=user_id,version=request.form.get("version",type=int),
                    password=request.form.get("current_password",""),
                    code=request.form.get("code",""),ip=auth.client_ip())
            except MensageriaError as exc:
                flash(str(exc),"warning")
                return redirect(url_for("admin.user_mfa_reset",user_id=user_id),code=303)
            # Never put reset codes in cookies, flash, query strings or logs.
            return render_template("users/mfa_reset_result.html",item=item,result=result)
        return render_template("users/mfa_reset.html",item=item)

    @bp.route("/administracao/usuarios/<int:user_id>/senha",methods=["GET","POST"])
    @permission_required("users.manage")
    def user_password(user_id):
        return password_page(user_id)

    @bp.route("/minha-senha",methods=["GET","POST"])
    @login_required
    def account_password():
        return password_page(current_user.id)

    def password_page(user_id):
        c=get_connection()
        try:
            if user_id!=current_user.id:
                service.administrator(c,current_user.id)
            item=c.execute("SELECT id,name,session_version FROM admin_users WHERE id=?",(user_id,)).fetchone()
        finally:
            c.close()
        if not item:
            abort(404)
        own=user_id==current_user.id
        if own and request.method=="GET":
            return redirect(url_for("admin.account_security",_anchor="senha"),code=302)
        if request.method=="POST":
            try:
                service.password(current_user.id,user_id,request.form.get("version",type=int),
                                 request.form.get("password",""),request.form.get("confirmation",""),
                                 request.form.get("current_password",""),request.remote_addr)
                if own:
                    logout_user()
                    session.clear()
                    flash("Senha alterada. Entre novamente.","success")
                    return redirect(url_for("admin.login"),code=303)
                flash("Senha redefinida. Sessões anteriores invalidadas.","success")
                return redirect(url_for("admin.users"),code=303)
            except MensageriaError as exc:
                flash(str(exc),"warning")
                if own:
                    return redirect(url_for("admin.account_security",_anchor="senha"),code=303)
        return render_template("users/password.html",item=item,own=own)
