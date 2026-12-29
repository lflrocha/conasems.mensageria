"""Fluxo HTTP com a aplicação real, CSRF e fila isolada."""
if __name__=="__main__":
    from suporte_testes import executar_arquivo
    raise SystemExit(executar_arquivo(__file__))

import unittest
from pathlib import Path
from unittest.mock import patch
import testar_mfa_http as fixture
from conasems.mensageria.services import updates_requests, package_updates

class Tests(unittest.TestCase):
    setUp=fixture.HttpTests.setUp
    get=fixture.HttpTests.get
    post=fixture.HttpTests.post
    password=fixture.HttpTests.password
    setup_admin=fixture.HttpTests.setup_admin

    def test_admin_post_csrf_and_queue(self):
        self.setup_admin()
        root=Path(self.tmp.name)/"updates"
        root.mkdir(mode=0o700)
        page="/admin/administracao/atualizacoes"
        action=page+"/consultar"
        with patch.object(updates_requests,"ROOT",root), \
             patch.object(package_updates,"snapshot",return_value={"state":"uninitialized"}):
            response=self.get(page)
            self.assertEqual(response.status_code,200)
            self.assertIn("Consultar agora",response.get_data(as_text=True))
            self.assertEqual(self.c.post(action,base_url=fixture.BASE).status_code,400)
            self.assertFalse((root/"request.pending").exists())
            self.assertEqual(self.post(action,{},response).status_code,303)
            self.assertTrue((root/"request.pending").exists())
            self.assertIn("aguardando execução",self.get(page).get_data(as_text=True))
            self.assertEqual(self.post(action,{},self.get(page)).status_code,303)
            self.c=self.app.test_client()
            self.assertEqual(self.password("viewer").status_code,303)
            self.assertEqual(self.get(page).status_code,403)
            self.assertEqual(self.post(action,{},self.get("/admin/minha-seguranca")).status_code,403)
