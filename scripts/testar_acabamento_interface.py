"""Testes de apresentação: não acessam banco, servidor ou API."""

# Entrada padronizada: instala as proteções antes de importar a aplicação.
if __name__ == "__main__":
    from suporte_testes import executar_arquivo
    raise SystemExit(executar_arquivo(__file__))

import struct
import unittest
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from jinja2 import Environment, FileSystemLoader, StrictUndefined, select_autoescape
from runpy import run_path


ROOT=Path(__file__).resolve().parents[1]/"src/conasems/mensageria/admin"
TEMPLATES=ROOT/"templates"
formats=run_path(str(ROOT/"number_format.py"))
br_decimal=formats["br_decimal"]
br_currency_micros=formats["br_currency_micros"]


class Tests(unittest.TestCase):
    def setUp(self):
        self.env=Environment(loader=FileSystemLoader(TEMPLATES),
                             autoescape=select_autoescape(),undefined=StrictUndefined)
        self.env.filters.update(br_integer=lambda value: format(value,",d").replace(",","."),
                                br_decimal=br_decimal,br_currency_micros=br_currency_micros,
                                local_datetime=lambda value:value or "—")
        self.context=dict(
            url_for=lambda endpoint,**kw:"/"+kw.get("filename",endpoint),
            csrf_token=lambda:"synthetic-csrf",
            get_flashed_messages=lambda **kw:[],
            current_user=SimpleNamespace(name="Teste",role="admin"),
            request=SimpleNamespace(endpoint="admin.finance_rates"),
            has_permission=lambda *args:False,role_labels={"admin":"Administrador"},
            status_labels={},category_labels={},can_export=lambda *args:False,
        )

    def test_templates_compile(self):
        for path in TEMPLATES.rglob("*.html"):
            with self.subTest(path=path.name):
                self.env.get_template(path.relative_to(TEMPLATES).as_posix())

    def test_favicon(self):
        data=(ROOT/"static/images/favicon.png").read_bytes()
        self.assertEqual(data[:8],b"\x89PNG\r\n\x1a\n")
        self.assertEqual(struct.unpack(">II",data[16:24]),(64,64))
        for path in ("base.html","auth/login.html"):
            text=(TEMPLATES/path).read_text()
            self.assertEqual(text.count('rel="icon"'),1)
            self.assertIn("images/favicon.png",text)

    def test_monetary_format(self):
        self.assertEqual(br_decimal("1234.123456",6),"1.234,123456")
        self.assertEqual(br_currency_micros(1234560000),"R$ 1.234,56")
        self.assertEqual(br_decimal(Decimal("0.035000"),6),"0,035000")
        rate=dict(category="UTILITY",amount="1234.123456",effective_from="2026-12-23",
                  source="Fonte de teste",created_by="gestor")
        html=self.env.get_template("finance/rates.html").render(
            **self.context,active_rates=[rate],rates=[rate])
        self.assertIn("R$ 1.234,123456",html)
        self.assertIn("Ir para o conteúdo",html)
        self.assertIn('id="main-content"',html)

    def test_counts_and_unchanged_machine_values(self):
        template=(TEMPLATES/"campaigns/recipients.html").read_text()
        self.assertIn('{{ value|br_integer }}',template)
        self.assertIn('max="{{ counters.total }}"',template)
        self.assertIn('value="{{ counters[key] }}"',template)
        self.assertIn('name="count" value="{{ blocked }}"',template)
        self.assertIn('{{ listing.page|br_integer }}',(TEMPLATES/"inbox/index.html").read_text())
        number=self.env.from_string("{{ n|br_integer }}").render(n=10184)
        self.assertEqual(number,"10.184")


    def test_security_unified_forms_and_order(self):
        from html.parser import HTMLParser

        class Tags(HTMLParser):
            def __init__(self, source):
                super().__init__()
                self.ids=[]
                self.actions=[]
                self.feed(source)
            def handle_starttag(self,tag,attrs):
                values=dict(attrs)
                if "id" in values:
                    self.ids.append(values["id"])
                if tag=="form" and values.get("action"):
                    self.actions.append(values["action"])

        data=dict(item={"enrolled":False,"reset_pending":False,"recovery_count":0},mandatory=False,
                  own=True,target={"id":1,"name":"Teste","username":"teste"},password_version=1,
                  password_action="/admin.account_password",idle=60,absolute=480,items=[
                      {"id":1,"current":True,"ip_address":"192.0.2.1","created_at":"agora",
                       "last_seen":"agora","expires_at":"depois","mfa_verified":False},
                      {"id":2,"current":False,"ip_address":"192.0.2.2","created_at":"agora",
                       "last_seen":"agora","expires_at":"depois","mfa_verified":False},
                  ])
        html=self.env.get_template("users/security.html").render(**self.context,**data)
        tags=Tags(html)
        self.assertEqual(len(tags.ids),len(set(tags.ids)))
        self.assertLess(tags.ids.index("senha"),tags.ids.index("mfa"))
        self.assertLess(tags.ids.index("mfa"),tags.ids.index("sessoes"))
        self.assertIn("/admin.account_password",tags.actions)
        self.assertIn("/admin.account_security",tags.actions)
        self.assertIn("/admin.account_sessions",tags.actions)
        self.assertIn("Encerrar outras sessões",html)
        data["item"]["enrolled"]=True
        data["mandatory"]=True
        html=self.env.get_template("users/security.html").render(**self.context,**data)
        self.assertIn("MFA ativo",html)
        self.assertNotIn("mfa_current_password",html)
        admin=self.env.get_template("users/sessions.html").render(**self.context,**{
            "own":False,"target":data["target"],"items":data["items"],"idle":60,"absolute":480})
        self.assertIn("Revogar todos os acessos desta conta",admin)
        self.assertNotIn("Encerrar outras sessões",admin)
