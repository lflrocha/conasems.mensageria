"""Testes sem rede, sem leitura ou gravação da base de produção."""

# Entrada padronizada: instala as proteções antes de importar a aplicação.
if __name__ == "__main__":
    from suporte_testes import executar_arquivo
    raise SystemExit(executar_arquivo(__file__))

import sqlite3
import unittest
from pathlib import Path
import runpy
from jinja2 import Environment, DictLoader, StrictUndefined
from conasems.mensageria.campaign_collections_schema import create_schema
from conasems.mensageria.services.admin_overview import dashboard_campaigns, consolidate_apuration

ROOT = Path(__file__).resolve().parents[1]/"src/conasems/mensageria/admin"


class Tests(unittest.TestCase):
    def setUp(self):
        self.conn = sqlite3.connect(":memory:")
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript("""
        CREATE TABLE campaigns(id INTEGER PRIMARY KEY,name TEXT,status TEXT,template_name TEXT,language TEXT);
        CREATE TABLE campaign_recipients(id INTEGER PRIMARY KEY,campaign_id INTEGER,contact_id INTEGER,status TEXT);
        INSERT INTO campaigns VALUES(3,'Lote A','running','aula','pt_BR'),
        (4,'Lote B','scheduled','aula','pt_BR'),(5,'Lote C','completed','aula','pt_BR'),
        (6,'Avulso','completed','aula','pt_BR');
        INSERT INTO campaign_recipients VALUES(1,3,1,'read'),(2,4,2,'queued'),(3,5,3,'delivered');
        """)
        create_schema(self.conn)
        self.conn.executescript("""
        INSERT INTO campaign_collections VALUES(1,'a','Campanha A','aula','pt_BR','teste','2026-12-17'),
        (2,'b','Campanha B','aula','pt_BR','teste','2026-12-17');
        INSERT INTO campaign_collection_sets VALUES(3,1,'A','teste','2026-12-17'),
        (4,1,'B','teste','2026-12-17'),(5,2,'C','teste','2026-12-17');
        """)
        self.conn.execute("PRAGMA query_only=ON")

    def tearDown(self):
        self.conn.close()

    def test_dashboard(self):
        result = dashboard_campaigns(self.conn)
        self.assertEqual(result["active"], 1)
        self.assertEqual(len(result["recent"]), 2)
        self.assertEqual(result["recent"][1]["name"], "Campanha A")
        self.assertEqual(result["recent"][1]["total"], 2)
        self.assertEqual(len(result["recent"][1]["sets"]), 2)

    def test_financial_grouping(self):
        def row(cid, category="UTILITY"):
            return dict(campaign_id=cid,campaign_name="Lote "+str(cid), category=category,
                records=1200,billable=1100,free=10,unresolved=90,
                committed_micros=1234567890,confirmed_micros=1000000000,apured_micros=1200000000)
        original=[row(3),row(4),row(5),row(6),row(3,"MARKETING")]
        actual=consolidate_apuration(self.conn, original)
        self.assertEqual(len(actual),4)
        a=next(r for r in actual if r["collection_id"]==1 and r["category"]=="UTILITY")
        self.assertEqual(a["sets_count"],2)
        self.assertEqual(a["billable"],2200)
        self.assertEqual(a["committed_micros"],2469135780)
        self.assertEqual(a["committed"],"R$ 2.469,14")
        self.assertEqual(sum(x["records"] for x in actual),sum(x["records"] for x in original))
        for f in ("committed_micros","confirmed_micros","apured_micros"):
            self.assertEqual(sum(x[f] for x in actual),sum(x[f] for x in original))
        self.assertTrue(any(r["collection_id"] is None for r in actual))

    def render(self,name,**context):
        helpers=runpy.run_path(str(ROOT/"number_format.py"))
        env=Environment(loader=DictLoader({
            "base.html":"{% block content %}{% endblock %}",
            "components/finance_tabs.html":"",
            "components/pagination.html":"",
            name:(ROOT/"templates"/name).read_text(),
        }),undefined=StrictUndefined,autoescape=True)
        env.filters.update(br_integer=lambda n:format(n,",d").replace(",","."),local_datetime=str,
            br_decimal=helpers["br_decimal"],br_currency_micros=helpers["br_currency_micros"])
        env.globals.update(url_for=lambda endpoint,**kw:"/"+endpoint,
            has_permission=lambda user,perm:True,current_user=True,category_labels={},status_labels={})
        return env.get_template(name).render(**context)

    def test_finance_render(self):
        html=self.render("finance/index.html",month="2026-12",rates=[dict(category="UTILITY",amount="0.035000")],
            summary=dict(budget="R$ 5.000,00",limit_micros=5000000000,committed_micros=2500000000,
                confirmed_micros=1000000000,over_budget=False,
                apuration=dict(apured_micros=1234567890,classifications=[dict(label="Tarifável",quantity=1234)]),
                campaign_groups=[dict(collection_id=1,campaign_name="Campanha A",sets_count=2,category="UTILITY",
                    billable=1234,free=0,unresolved=1,committed_micros=1234567890,apured_micros=1200000000,confirmed_micros=0)],
                distribution=[dict(category="UTILITY",status="estimated",quantity=1234,amount=1234567890)]))
        for expected in ("1.234","R$ 1.234,57","50,00%","0,035000","Campanha A","2 conjuntos",
                         'max="5000000000"'):
            self.assertIn(expected,html)

    def test_dashboard_and_messages_render(self):
        result=dashboard_campaigns(self.conn)
        html=self.render("dashboard/index.html",counters=dict(sent=10184,delivered=9800,active_campaigns=result["active"],
            read_count=5000,failed=274,contacts=10191,event_errors=0),campaigns=result["recent"],
            committed="R$ 356,44",dispatcher_runtime=dict(tone="positive",label="Disponível",last_signal=None),
            dispatch_queue=None)
        for expected in ("10.184","Campanha A","Campanha B","admin.campaign_collection_detail"):
            self.assertIn(expected,html)
        self.assertNotIn("Lote A",html)
        html=self.render("messages/index.html",counters=dict(total=10500,outbound=10184,inbound=316,failed=274),
            contact_id=None,search="",direction="",status="",statuses=[],messages=[])
        self.assertIn("10.500",html)
        self.assertIn("10.184",html)


