"""Valida formatação e renderização Jinja sem consultar produção."""

# Entrada padronizada: instala as proteções antes de importar a aplicação.
if __name__ == "__main__":
    from suporte_testes import executar_arquivo
    raise SystemExit(executar_arquivo(__file__))

import importlib.util
from pathlib import Path
import unittest
from jinja2 import Environment, DictLoader, StrictUndefined

ROOT=Path(__file__).resolve().parents[1]/"src/conasems/mensageria/admin"
spec=importlib.util.spec_from_file_location("number_format",ROOT/"number_format.py")
fmt=importlib.util.module_from_spec(spec)
spec.loader.exec_module(fmt)

class Tests(unittest.TestCase):
    def render(self, analytics=True, authorized=True):
        name="campaign_collections/detail.html"
        env=Environment(loader=DictLoader({
            "base.html":"{% block content %}{% endblock %}",
            name:(ROOT/"templates"/name).read_text(),
            "components/execution_timing.html":(ROOT/"templates/components/execution_timing.html").read_text()
        }),undefined=StrictUndefined,autoescape=True)
        env.filters.update(br_integer=lambda n:format(n,",d").replace(",","."),
                           br_currency_micros=fmt.br_currency_micros,local_datetime=str)
        env.globals["url_for"]=lambda endpoint,**kw:"/"+endpoint
        env.globals["has_permission"]=lambda user,permission: analytics if permission=="analytics.view" else True
        c=dict(id=1,name="Campanha",template_name="aula",language="pt_BR",status="completed",
            control_state="completed",total=12345,distinct_contacts=12345,template_consistent=True,
            delivered=12000,read=10000,failed=345,retry_sets=0,sets=[],finance={},
            global_budget=dict(limit="R$ 12.345,67" if authorized else None,
                limit_micros=12345670000 if authorized else None,
                allocated_micros=10000000000,committed_micros=1234000000,
                undistributed_micros=2345670000 if authorized else None,
                available_micros=11111670000 if authorized else None,
                overallocated=False,sets=[dict(label="Lote",campaign_id=5,
                limit_micros=10000000000,committed=1234000000)]))
        return env.get_template(name).render(collection=c,current_user=None,
            status_labels={"completed":"Concluída"},control_actions={},control_history=[],can_delete=False)

    def test_numbers(self):
        self.assertEqual(fmt.br_decimal(1234.56),"1.234,56")
        self.assertEqual(fmt.br_currency_micros(12345670000),"R$ 12.345,67")
        self.assertEqual(fmt.br_currency_micros(0),"R$ 0,00")
        self.assertEqual(fmt.br_currency_micros(-12345670000),"R$ -12.345,67")
        self.assertEqual(fmt.br_currency_micros(None),"—")

    def test_single_link(self):
        html=self.render()
        self.assertEqual(html.count('href="/admin.campaign_collection_analytics"'),1)
        self.assertNotIn("Ver Analytics da campanha",html)
        self.assertNotIn('href="/admin.campaign_collection_analytics"',self.render(analytics=False))

    def test_budget(self):
        html=self.render()
        self.assertIn('class="collection-budget-summary"',html)
        self.assertIn("R$ 12.345,67",html)
        self.assertIn("R$ 10.000,00",html)
        self.assertIn("12.345",html)
        self.assertIn("Não autorizado",self.render(authorized=False))

