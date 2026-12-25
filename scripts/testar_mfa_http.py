"""Fluxo HTTP real de MFA: Flask, Flask-Login, CSRF e QR Code."""
if __name__ == "__main__":
    from suporte_testes import executar_arquivo
    raise SystemExit(executar_arquivo(__file__))

import html
import os
import re
import secrets
import tempfile
import unittest
from html.parser import HTMLParser
from pathlib import Path
from unittest.mock import patch

from flask import Flask
from conasems.mensageria.storage import get_connection
from conasems.mensageria.admin_schema import ADMIN_SCHEMA
from conasems.mensageria.services.admin_users import AdminUserService
from conasems.mensageria.services.mfa import MFAService, totp
from conasems.mensageria.services.admin_sessions import SessionService
from conasems.mensageria.admin import init_admin, auth

BASE = "https://localhost"
PASSWORD = "synthetic-password-1234"


class Fields(HTMLParser):
    def __init__(self, source):
        super().__init__()
        self.csrf = None
        self.feed(source)

    def handle_starttag(self, tag, attrs):
        values = dict(attrs)
        if tag=="input" and values.get("name")=="csrf_token":
            self.csrf=values.get("value")


class HttpTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        os.environ.update(MENSAGERIA_DB_PATH=str(Path(self.tmp.name)/"test.db"),
                          MENSAGERIA_ADMIN_ENABLED="true",MENSAGERIA_ADMIN_SECRET_KEY=secrets.token_hex(48))
        with get_connection() as c:
            c.executescript(ADMIN_SCHEMA)
        c.close()
        self.users=AdminUserService()
        self.ids={}
        for role in ("admin","viewer","manager","operator"):
            self.ids[role]=self.users.create(username=f"{role}.test",name=role,password=PASSWORD,role=role)["id"]
        self.now=1800000000
        key=secrets.token_bytes(32)
        self.mfa=MFAService(self.users.audit, key=lambda:key,clock=lambda:self.now)
        passed=patch.object(auth,"mfa_service",return_value=self.mfa)
        passed.start()
        self.addCleanup(passed.stop)
        self.sessions=SessionService(self.users.audit,idle_minutes=5,absolute_minutes=10,
                                     clock=lambda:self.now)
        ss=patch.object(auth,"session_service",return_value=self.sessions)
        ss.start()
        self.addCleanup(ss.stop)
        self.app=Flask(__name__)
        init_admin(self.app)
        self.app.config.update(TESTING=True,SESSION_PROTECTION=None)
        self.c=self.app.test_client()

    def get(self,path="/admin/login"):
        return self.c.get(path,base_url=BASE)

    def post(self,path,data,form_response):
        csrf=Fields(form_response.get_data(as_text=True)).csrf
        self.assertIsNotNone(csrf)
        return self.c.post(path,data={**data,"csrf_token":csrf},base_url=BASE,
                           headers={"Referer":BASE+path})

    def password(self,role="admin"):
        return self.post("/admin/login",{"username":role+".test","password":PASSWORD},self.get())

    def setup_admin(self):
        response=self.password()
        self.assertEqual(response.status_code,303)
        with self.c.session_transaction("/admin/login",base_url=BASE) as s:
            token=s["mfa_pending"]
            self.assertNotIn("_user_id",s)
        page=self.get()
        source=page.get_data(as_text=True)
        self.assertIn("Configure seu autenticador",source)
        self.assertIn("data:image/svg+xml;base64,",source)
        secret=self.mfa.inspect(token)["secret"]
        code=totp(secret,self.now//30)
        final=self.post("/admin/login",{"code":code},page)
        self.assertEqual(final.status_code,200)
        self.assertIn("Guarde seus códigos",final.get_data(as_text=True))
        matches=re.findall(r"<li><code>([A-Z2-7-]{31})</code></li>",html.unescape(final.get_data(as_text=True)))
        # 26 caracteres base32, com cinco hífens.
        self.assertEqual(len(matches),10)
        self.assertEqual(final.headers["Cache-Control"],"no-store")
        with self.c.session_transaction("/admin/login",base_url=BASE) as s:
            self.assertTrue(s["_user_id"].endswith(":mfa"))
            self.assertEqual(len(s["admin_session_token"]),43)
            self.assertNotIn("mfa_pending",s)
            self.assertNotIn(matches[0],str(dict(s)))
            self.assertNotIn(secret,str(dict(s)))
        return secret,matches

    def test_password_is_not_session_and_csrf(self):
        self.assertEqual(self.password().status_code,303)
        with self.c.session_transaction("/admin/login",base_url=BASE) as s:
            self.assertNotIn("_user_id",s)
            self.assertIn("mfa_pending",s)
        self.assertEqual(self.get("/admin/minha-seguranca").status_code,302)
        conn=get_connection()
        try:
            self.assertIsNone(conn.execute("SELECT last_login_at FROM admin_users WHERE id=?",(self.ids["admin"],)).fetchone()[0])
            actions=[r[0] for r in conn.execute("SELECT action FROM admin_audit WHERE user_id=?",(self.ids["admin"],))]
            self.assertIn("login_password",actions)
            self.assertNotIn("login",actions)
        finally:
            conn.close()
        self.assertEqual(self.c.post("/admin/login",data={"code":"123456"},base_url=BASE).status_code,400)
        response=self.post("/admin/login",{"action":"cancel"},self.get())
        self.assertEqual(response.status_code,303)
        self.assertEqual(self.get("/admin/minha-seguranca").status_code,302)

    def test_enrollment_login_and_replay(self):
        secret,codes=self.setup_admin()
        page=self.get("/admin/minha-seguranca")
        self.assertEqual(page.status_code,200)
        self.assertIn("MFA ativo",page.get_data(as_text=True))
        self.assertEqual(self.post("/admin/logout",{},page).status_code,302)
        self.assertEqual(self.password().status_code,303)
        page=self.get()
        self.assertNotIn(secret,page.get_data(as_text=True))
        self.assertNotIn("data:image/svg+xml",page.get_data(as_text=True))
        # Código de cadastro não pode ser reutilizado.
        self.assertEqual(self.post("/admin/login",{"code":totp(secret,self.now//30)},page).status_code,303)
        self.assertEqual(self.get("/admin/minha-seguranca").status_code,302)
        self.assertEqual(self.post("/admin/login",{"code":codes[0]},self.get()).status_code,303)
        self.assertEqual(self.get("/admin/minha-seguranca").status_code,200)
        self.assertEqual(self.mfa.status(self.ids["admin"])[0]["recovery_count"],9)

    def test_legacy_session_cannot_bypass(self):
        with self.c.session_transaction("/admin/login",base_url=BASE) as s:
            s["_user_id"]=f'{self.ids["admin"]}:1'
            s["_fresh"]=True
        self.assertEqual(self.get("/admin/minha-seguranca").status_code,302)
        with self.c.session_transaction("/admin/login",base_url=BASE) as s:
            s["_user_id"]=f'{self.ids["admin"]}:1:mfa'
            s["_fresh"]=True
        # Nem mesmo uma identidade de MFA fixture sem fator cadastrado é suficiente.
        self.assertEqual(self.get("/admin/minha-seguranca").status_code,302)

    def test_viewer_exemption_and_voluntary_setup(self):
        self.assertEqual(self.password("viewer").status_code,303)
        page=self.get("/admin/minha-seguranca")
        self.assertEqual(page.status_code,200)
        self.assertIn("Facultativo",page.get_data(as_text=True))
        with self.c.session_transaction("/admin/login",base_url=BASE) as s:
            self.assertFalse(s["_user_id"].endswith(":mfa"))
        self.assertEqual(self.post("/admin/minha-seguranca",{"current_password":PASSWORD},page).status_code,303)
        self.assertEqual(self.get("/admin/minha-seguranca").status_code,302)
        with self.c.session_transaction("/admin/login",base_url=BASE) as s:
            secret=self.mfa.inspect(s["mfa_pending"])["secret"]
            self.assertNotIn("_user_id",s)
        self.assertEqual(self.post("/admin/login",{"code":totp(secret,self.now//30)},self.get()).status_code,200)
        self.assertEqual(self.get("/admin/minha-seguranca").status_code,200)

    def test_terminal_reset_invalidates_authenticated_session(self):
        self.setup_admin()
        result=self.mfa.reset("admin.test","maintenance")
        self.assertIsNotNone(result["code"])
        self.assertEqual(self.get("/admin/minha-seguranca").status_code,302)
        self.assertEqual(self.password().status_code,303)
        page=self.get()
        self.assertIn("Código temporário de recadastro",page.get_data(as_text=True))
        with self.c.session_transaction("/admin/login",base_url=BASE) as s:
            secret=self.mfa.inspect(s["mfa_pending"])["secret"]
        self.assertEqual(self.post("/admin/login",{"code":totp(secret,self.now//30),"reset_code":result["code"]},page).status_code,200)
        self.assertEqual(self.get("/admin/minha-seguranca").status_code,200)

    def test_session_logout_invalidates_copied_cookie(self):
        self.setup_admin()
        cookie=self.c.get_cookie("conasems_admin_session",domain="localhost",path="/admin")
        self.assertIsNotNone(cookie)
        other=self.app.test_client()
        other.set_cookie("conasems_admin_session",cookie.value,domain="localhost",path="/admin",secure=True)
        self.assertEqual(other.get("/admin/minha-seguranca",base_url=BASE).status_code,200)
        self.assertEqual(self.post("/admin/logout",{},self.get("/admin/minha-seguranca")).status_code,302)
        self.assertEqual(other.get("/admin/minha-seguranca",base_url=BASE).status_code,302)

    def test_background_does_not_extend_idle(self):
        self.assertEqual(self.password("viewer").status_code,303)
        self.now+=299
        res=self.c.get("/admin/minha-seguranca",base_url=BASE,headers={"X-Mensageria-Background":"1"})
        self.assertEqual(res.status_code,200)
        self.now+=1
        self.assertEqual(self.get("/admin/minha-seguranca").status_code,302)

    def test_auto_refresh_flag_does_not_extend_idle(self):
        self.assertEqual(self.password("viewer").status_code,303)
        self.now+=299
        self.assertEqual(self.get("/admin/minha-seguranca?_auto_refresh=1").status_code,200)
        self.now+=1
        self.assertEqual(self.get("/admin/minha-seguranca").status_code,302)

    def test_user_cannot_revoke_other_users(self):
        self.assertEqual(self.password("viewer").status_code,303)
        path=f'/admin/administracao/usuarios/{self.ids["admin"]}/sessoes'
        self.assertEqual(self.get(path).status_code,403)
        # Sem acesso mesmo com CSRF válido da própria conta.
        self.assertEqual(self.post(path,{},self.get("/admin/minha-seguranca")).status_code,403)

    def test_admin_revoke_session_http(self):
        self.setup_admin()
        current=self.c
        other=self.app.test_client()
        self.c=other
        self.assertEqual(self.password("viewer").status_code,303)
        self.assertEqual(self.get("/admin/minha-seguranca").status_code,200)
        self.c=current
        path=f'/admin/administracao/usuarios/{self.ids["viewer"]}/sessoes'
        page=self.get(path)
        self.assertEqual(page.status_code,200)
        self.assertIn("Revogar todos",page.get_data(as_text=True))
        self.assertEqual(self.c.post(path,base_url=BASE).status_code,400)
        self.assertEqual(self.post(path,{},page).status_code,303)
        self.assertEqual(other.get("/admin/minha-seguranca",base_url=BASE).status_code,302)
        self.assertEqual(self.get("/admin/minha-seguranca").status_code,200)

    def test_old_viewer_identity_without_token_is_rejected(self):
        with self.c.session_transaction("/admin/login",base_url=BASE) as s:
            s["_user_id"]=f'{self.ids["viewer"]}:1'
            s["_fresh"]=True
        self.assertEqual(self.get("/admin/minha-seguranca").status_code,302)


    def test_unified_security_and_legacy_links(self):
        self.setup_admin()
        page=self.get("/admin/minha-seguranca")
        self.assertEqual(page.status_code,200)
        source=page.get_data(as_text=True)
        self.assertLess(source.index("Alteração de senha"),source.index("Autenticação em dois fatores (MFA)"))
        self.assertLess(source.index("Autenticação em dois fatores (MFA)"),source.index("Minhas sessões"))
        for path,anchor in (("/admin/minha-senha","senha"),("/admin/minhas-sessoes","sessoes")):
            response=self.get(path)
            self.assertEqual(response.status_code,302)
            self.assertTrue(response.headers["Location"].endswith("/admin/minha-seguranca#"+anchor))
        self.assertIn('action="/admin/minha-senha"',source)
        self.assertIn('action="/admin/minhas-sessoes"',source)
        self.assertIn("MFA ativo",source)
        self.assertNotIn(">Minha senha</a>",source)

    def test_password_from_security_page_preserves_mfa_and_revokes_sessions(self):
        secret,codes=self.setup_admin()
        page=self.get("/admin/minha-seguranca")
        version=self.users.get(self.ids["admin"])["session_version"]
        new="synthetic-new-password-1234"
        payload={"version":version,"password":new,"confirmation":new}
        copied=self.c.get_cookie("conasems_admin_session",domain="localhost",path="/admin")
        other=self.app.test_client()
        other.set_cookie("conasems_admin_session",copied.value,domain="localhost",path="/admin",secure=True)
        path="/admin/minha-senha"
        self.assertEqual(self.c.post(path,data=payload,base_url=BASE).status_code,400)
        wrong=self.post(path,{**payload,"current_password":"wrong"},page)
        self.assertEqual(wrong.status_code,303)
        self.assertTrue(wrong.headers["Location"].endswith("/admin/minha-seguranca#senha"))
        page=self.get("/admin/minha-seguranca")
        self.assertEqual(page.status_code,200)
        self.assertEqual(self.users.get(self.ids["admin"])["session_version"],version)
        self.assertEqual(self.post(path,{**payload,"current_password":PASSWORD},page).status_code,303)
        self.assertEqual(other.get("/admin/minha-seguranca",base_url=BASE).status_code,302)
        self.assertEqual(self.get("/admin/minha-seguranca").status_code,302)
        self.assertTrue(self.mfa.status(self.ids["admin"])[0]["enrolled"])
        self.assertEqual(self.mfa.status(self.ids["admin"])[0]["recovery_count"],10)
        self.assertEqual(self.post("/admin/login",{"username":"admin.test","password":new},self.get()).status_code,303)
        self.assertIn("Autenticação em dois fatores",self.get().get_data(as_text=True))
        self.assertEqual(self.post("/admin/login",{"code":codes[0]},self.get()).status_code,303)
        self.assertEqual(self.get("/admin/minha-seguranca").status_code,200)

    def test_revoke_other_sessions_from_security_page(self):
        self.assertEqual(self.password("viewer").status_code,303)
        original=self.c
        self.c=self.app.test_client()
        self.assertEqual(self.password("viewer").status_code,303)
        other=self.c
        self.c=original
        page=self.get("/admin/minha-seguranca")
        self.assertIn("Encerrar outras sessões",page.get_data(as_text=True))
        response=self.post("/admin/minhas-sessoes",{"action":"others"},page)
        self.assertEqual(response.status_code,303)
        self.assertTrue(response.headers["Location"].endswith("/admin/minha-seguranca#sessoes"))
        page=self.get("/admin/minha-seguranca")
        self.assertEqual(page.status_code,200)
        self.assertNotIn("Encerrar outras sessões",page.get_data(as_text=True))
        self.assertEqual(other.get("/admin/minha-seguranca",base_url=BASE).status_code,302)
