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


