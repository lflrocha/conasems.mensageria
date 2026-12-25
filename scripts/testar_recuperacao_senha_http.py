"""HTTP real: formulário, CSRF, link sem token na página e MFA mantido."""
if __name__=="__main__":
    from suporte_testes import executar_arquivo
    raise SystemExit(executar_arquivo(__file__))

from html.parser import HTMLParser
import os
from pathlib import Path
import re
import secrets
import tempfile
import unittest
from unittest.mock import patch
from flask import Flask
from werkzeug.security import check_password_hash
from conasems.mensageria.admin import init_admin, auth
from conasems.mensageria.admin_schema import ADMIN_SCHEMA
from conasems.mensageria.storage import get_connection
from conasems.mensageria.services.admin_users import AdminUserService
from conasems.mensageria.services.mfa import MFAService, totp
from conasems.mensageria.services.admin_sessions import SessionService
from conasems.mensageria.services.password_reset import ResetService, GENERIC

BASE="https://localhost"
REQUEST="/admin/recuperar-senha"
CONFIRM="/admin/redefinir-senha"
LOGIN="/admin/login"
OLD="synthetic-password-1234"
NEW="another-synthetic-password-5678"


class Fields(HTMLParser):
    def __init__(self,res):
        super().__init__()
        self.csrf=None
        self.feed(res.get_data(as_text=True))
    def handle_starttag(self, tag, attrs):
        d=dict(attrs)
        if tag=="input" and d.get("name")=="csrf_token": self.csrf=d.get("value")


class Tests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.t=1800000000
        env=patch.dict(os.environ,{"MENSAGERIA_DB_PATH":str(Path(tmp.name)/"test.db"),
                   "MENSAGERIA_ADMIN_ENABLED":"true","MENSAGERIA_ADMIN_SECRET_KEY":secrets.token_hex(48),
                   "MENSAGERIA_PASSWORD_RESET_ENABLED":"true","MENSAGERIA_SMTP_ENABLED":"true",
                   "MENSAGERIA_PUBLIC_BASE_URL":"https://mensageria.example.test"})
        env.start(); self.addCleanup(env.stop)
        c=get_connection(); c.executescript(ADMIN_SCHEMA);c.close()
        self.users=AdminUserService()
        self.user=self.users.create("admin.test","Synthetic",OLD,role="admin",email="test@example.test")
        mfa_key=secrets.token_bytes(32)
        self.mfa=MFAService(self.users.audit,key=lambda:mfa_key,clock=lambda:self.t)
        pending=self.mfa.start(self.users.get(self.user["id"]))["token"]
        self.secret=self.mfa.inspect(pending)["secret"]
        result=self.mfa.finish(pending,totp(self.secret,self.t//30))
        self.assertTrue(result["verified"])
        self.reset=ResetService(clock=lambda:self.t)
        self.sessions=SessionService(self.users.audit,clock=lambda:self.t,idle_minutes=5,absolute_minutes=10)
        for name,value in (("ResetService",self.reset),("mfa_service",self.mfa),("session_service",self.sessions)):
            p=patch.object(auth,name,return_value=value);p.start();self.addCleanup(p.stop)
        self.app=Flask(__name__);init_admin(self.app);self.app.config.update(TESTING=True,SESSION_PROTECTION=None)
        self.c=self.app.test_client()
        self.mail=[]

    def get(self,path,c=None):
        return (c or self.c).get(path,base_url=BASE)

    def post(self,path,payload,page,c=None):
        csrf=Fields(page).csrf
        self.assertTrue(csrf)
        return (c or self.c).post(path,base_url=BASE,data={**payload,"csrf_token":csrf},headers={"Referer":BASE+path})

    def send(self,to,subject,body):
        self.mail.append((to,body));return {"status":"aceito"}

    def link(self):
        page=self.get(REQUEST)
        self.assertEqual(self.post(REQUEST,{"username":"admin.test"},page).status_code,303)
        self.assertEqual(self.reset.deliver_one(self.send),"sent")
        token=re.search(r"token=([0-9a-f]{64})",self.mail[-1][1]).group(1)
        return token

    def test_generic_request_and_csrf(self):
        self.assertIn("Esqueci minha senha",self.get(LOGIN).get_data(as_text=True))
        self.assertEqual(self.c.post(REQUEST,base_url=BASE,data={"username":"admin.test"}).status_code,400)
        for username in ("missing.test","admin.test"):
            self.assertEqual(self.post(REQUEST,{"username":username},self.get(REQUEST)).status_code,303)
            self.assertIn(GENERIC,self.get(REQUEST).get_data(as_text=True))
        self.assertEqual(self.mail,[])
        self.assertEqual(self.reset.deliver_one(self.send),"sent")
        self.assertEqual(len(self.mail),1)
        self.assertEqual(self.mail[0][0],"test@example.test")

    def test_full_reset_and_mfa_login(self):
        old_user=self.users.get(self.user["id"])
        old_token=self.sessions.issue({"user":old_user,"verified":True})
        token=self.link()
        # Mail scanner can GET the link without using it.
        scanned=self.get(CONFIRM+"?token="+token,self.app.test_client())
        self.assertEqual(scanned.status_code,303)
        self.assertTrue(self.reset.valid(token))
        response=self.get(CONFIRM+"?token="+token)
        self.assertEqual(response.status_code,303)
        self.assertEqual(response.headers["Referrer-Policy"],"no-referrer")
        self.assertTrue(response.headers["Location"].endswith(CONFIRM))
        self.assertNotIn(token,response.headers["Location"])
        page=self.get(CONFIRM)
        self.assertIn("Redefinir senha",page.get_data(as_text=True))
        self.assertNotIn(token,page.get_data(as_text=True))
        self.assertEqual(page.headers["Cache-Control"],"no-store")
        self.assertEqual(self.c.post(CONFIRM,base_url=BASE,data={"password":NEW,"confirmation":NEW}).status_code,400)
        self.assertEqual(self.post(CONFIRM,{"password":NEW,"confirmation":NEW},page).status_code,303)
        self.assertFalse(self.reset.valid(token))
        self.assertIsNone(self.sessions.validate(old_token,f'{old_user["id"]}:{old_user["session_version"]}:mfa'))
        with self.c.session_transaction("/admin/login",base_url=BASE) as sess:
            self.assertNotIn("_user_id",sess)
            self.assertNotIn("password_reset_token",sess)
        c=get_connection()
        try: hashed=c.execute("SELECT password_hash FROM admin_users WHERE id=?",(self.user["id"],)).fetchone()[0]
        finally: c.close()
        self.assertTrue(check_password_hash(hashed,NEW))
        self.assertTrue(self.mfa.status(self.user["id"])[0]["enrolled"])
        self.t+=31
        self.assertEqual(self.post(LOGIN,{"username":"admin.test","password":NEW},self.get(LOGIN)).status_code,303)
        self.assertIn("Autenticação em dois fatores",self.get(LOGIN).get_data(as_text=True))
        with self.c.session_transaction(LOGIN,base_url=BASE) as sess:
            self.assertNotIn("_user_id",sess)
        self.assertEqual(self.post(LOGIN,{"code":totp(self.secret,self.t//30)},self.get(LOGIN)).status_code,303)
        self.assertEqual(self.get("/admin/minha-seguranca").status_code,200)

    def test_disabled_and_body_limit(self):
        self.assertEqual(self.c.post(REQUEST,data={"username":"x"*20000},base_url=BASE).status_code,413)
        os.environ["MENSAGERIA_PASSWORD_RESET_ENABLED"]="false"
        self.assertEqual(self.get(REQUEST).status_code,404)
        self.assertNotIn("Esqueci minha senha",self.get(LOGIN).get_data(as_text=True))
