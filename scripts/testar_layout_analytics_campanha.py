"""Renderiza a página de Analytics em memória, sem banco de produção."""

# Entrada padronizada: instala as proteções antes de importar a aplicação.
if __name__ == "__main__":
    from suporte_testes import executar_arquivo
    raise SystemExit(executar_arquivo(__file__))

import unittest
from pathlib import Path
from html.parser import HTMLParser
from jinja2 import Environment, DictLoader, StrictUndefined

ROOT=Path(__file__).resolve().parents[1]/"src/conasems/mensageria/admin"

def render(data=None, base=None):
    name="analytics/collection.html"
    env=Environment(loader=DictLoader({
        "base.html":base or "{% block content %}{% endblock %}",
        name:(ROOT/"templates"/name).read_text(),
        "components/execution_timing.html":(ROOT/"templates/components/execution_timing.html").read_text()
    }),undefined=StrictUndefined,autoescape=True)
    env.filters.update(br_integer=lambda n:format(n,",d").replace(",","."),local_datetime=str,
                       br_currency_micros=lambda n:"R$ "+f"{n/1000000:,.2f}".translate(str.maketrans(",.",".,")))
    env.globals["url_for"]=lambda endpoint,**kw:"/"+endpoint
    env.globals.update(has_permission=lambda user, permission: True,
                       can_export=lambda user, kind: True)
    metrics=dict(total=5596,attempted=5596,delivered=5383,read=2869,
                 failed=133,awaiting=80,pending=0,skipped=0,cancelled=0,uncertain=0,
                 delivery_rate="96,2%",read_rate="53,3%")
    data=data if data is not None else dict(id=2,name="Insulinoterapia - Inativos",
        template_name="notificacao_pendencias_academicas",language="en",
        sets=[dict(id=i,label=label,metrics=metrics,inbound=120,respondents=100)
              for i,label in enumerate(("Manhã – lote complementar","Tarde – lote complementar",
                 "Manhã – lote inicial","Tarde – lote inicial"),1)],
        metrics=metrics,inbound=176,respondents=137,distinct_contacts=5596,
        snapshot_at="18/12/2026 15:00",meta=dict(start="2026-12-17",end="2026-12-18",templates=[]))
    return env.get_template(name).render(data=data,current_user=None,pdf_ready=False)


class TableParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.inside=False
        self.headers=[]
        self.rows=[]
        self.row=None
    def handle_starttag(self,tag,attrs):
        attrs=dict(attrs)
        if tag=="table" and "campaign-analytics-results" in attrs.get("class",""):
            self.inside=True
        if not self.inside:
            return
        if tag=="th":
            self.headers.append(attrs)
        elif tag=="tr":
            self.row=0
        elif tag=="td":
            self.row+=1
    def handle_endtag(self,tag):
        if self.inside and tag=="tr":
            self.rows.append(self.row)
        if tag=="table":
            self.inside=False


class Tests(unittest.TestCase):
    def test_layout(self):
        html=render()
        self.assertIn("campaign-analytics-metrics",html)
        self.assertIn("campaign-analytics-panels",html)
        self.assertIn("campaign-analytics-stat-list",html)
        self.assertIn("Mensagens recebidas</span>",html)
        self.assertNotIn("Mensagens recebidas após envio</span>",html)
        self.assertIn("5.596",html)
        self.assertIn("96,2%",html)

    def test_table_and_explanations(self):
        html=render()
        parser=TableParser()
        parser.feed(html)
        self.assertEqual(len(parser.headers),8)
        self.assertTrue(all(h.get("scope")=="col" and h.get("title") for h in parser.headers))
        self.assertEqual(parser.rows,[0,8,8,8,8])
        self.assertIn('span="7"',html)
        self.assertIn("O que significa cada coluna?",html)
        self.assertIn("sem comprovar resposta direta",html)

