"""Regressão HTTP do reset administrativo, sem enviar e-mail real."""
if __name__ == "__main__":
    from suporte_testes import executar_arquivo
    raise SystemExit(executar_arquivo(__file__))

import re
import unittest
import testar_mfa_http as fixture
from conasems.mensageria.storage import get_connection
from conasems.mensageria.services.mfa import totp


class Tests(unittest.TestCase):
    setUp=fixture.HttpTests.setUp
    get=fixture.HttpTests.get
    post=fixture.HttpTests.post
    password=fixture.HttpTests.password
    setup_admin=fixture.HttpTests.setup_admin

    def prepare(self):
        self.secret,_=self.setup_admin()
        c=get_connection()
        try:
            user=dict(c.execute("SELECT * FROM admin_users WHERE id=?",(self.ids["manager"],)).fetchone())
        finally:
            c.close()
        challenge=self.mfa.start(user)["token"]
        secret=self.mfa.inspect(challenge)["secret"]
        result=self.mfa.finish(challenge,totp(secret,self.now//30))
        self.target_token=self.sessions.issue(result)
        self.now+=30
        self.path=f'/admin/administracao/usuarios/{self.ids["manager"]}/mfa'
        self.form=dict(version=result["user"]["session_version"],current_password=fixture.PASSWORD,
                       code=totp(self.secret,self.now//30),confirm="1")

    def test_success_no_store_and_code_not_in_session(self):
        self.prepare()
        edit=self.get(self.path.removesuffix("/mfa"))
        self.assertEqual(edit.status_code,200)
        self.assertIn(self.path,edit.get_data(as_text=True))
        page=self.get(self.path)
        self.assertEqual(page.status_code,200)
        self.assertEqual(page.headers["Cache-Control"],"no-store")
        result=self.post(self.path,self.form,page)
        self.assertEqual(result.status_code,200)
        self.assertEqual(result.headers["Cache-Control"],"no-store")
        match=re.search(r"<code>([A-Z2-7-]{31})</code>",result.get_data(as_text=True))
        self.assertIsNotNone(match)
        with self.c.session_transaction("/admin/login",base_url=fixture.BASE) as s:
            self.assertNotIn(match[1],str(dict(s)))
        self.assertIsNone(self.sessions.validate(self.target_token,f'{self.ids["manager"]}:2:mfa'))
        self.assertNotIn(match[1],self.get(self.path).get_data(as_text=True))

    def test_csrf_confirmation_and_credentials(self):
        self.prepare()
        self.assertEqual(self.c.post(self.path,base_url=fixture.BASE,data=self.form).status_code,400)
        page=self.get(self.path)
        self.assertEqual(self.post(self.path,{**self.form,"confirm":""},page).status_code,303)
        self.assertEqual(self.post(self.path,{**self.form,"current_password":"wrong"},self.get(self.path)).status_code,303)
        self.assertIsNotNone(self.sessions.validate(self.target_token,f'{self.ids["manager"]}:2:mfa'))

    def test_access_restricted(self):
        self.prepare()
        own=f'/admin/administracao/usuarios/{self.ids["admin"]}/mfa'
        self.assertEqual(self.get(own).status_code,403)
        self.assertEqual(self.get("/admin/administracao/usuarios/999999/mfa").status_code,404)
        self.assertEqual(self.get(f'/admin/administracao/usuarios/{self.ids["viewer"]}/mfa').status_code,409)
        self.c=self.app.test_client()
        self.assertEqual(self.get(self.path).status_code,302)
        self.assertEqual(self.password("viewer").status_code,303)
        self.assertEqual(self.get(self.path).status_code,403)
