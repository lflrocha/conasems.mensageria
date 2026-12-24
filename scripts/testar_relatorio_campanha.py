"""Testes de exportação usando dados sintéticos, sem banco ou chamadas externas."""

# Entrada padronizada: instala as proteções antes de importar a aplicação.
if __name__ == "__main__":
    from suporte_testes import executar_arquivo
    raise SystemExit(executar_arquivo(__file__))

import copy
import unittest
from conasems.mensageria.services.campaign_pdf import build_pdf, report_ready, money, number


def fixture():
    metrics=dict(total=4588,attempted=4588,delivered=4402,read=2281,
                 failed=161,awaiting=25,pending=0,skipped=0,cancelled=0,uncertain=0,
                 delivery_rate="95,9%",read_rate="51,8%")
    financial=dict(committed_micros=160580000,apured_micros=154070000,
                   confirmed_micros=0,billable=4402,free=0,records=4588,unresolved=186)
    sets=[]
    values=[(1794,1720,890,65,9,42,30),(1844,1761,912,75,8,45,32),
            (500,489,270,11,0,28,22),(450,432,209,10,8,25,24)]
    for i,(total,delivered,read,failed,awaiting,inbound,respondents) in enumerate(values,1):
        sets.append(dict(id=i,status="completed",label=["Manhã - lote complementar","Tarde - lote complementar","Manhã - lote inicial","Tarde - lote inicial"][i-1],
            metrics=dict(total=total,attempted=total,delivered=delivered,read=read,failed=failed),
            inbound=inbound,respondents=respondents,finance=dict(billable=delivered,free=0,
                committed_micros=total*35000,apured_micros=delivered*35000,confirmed_micros=0)))
    return dict(id=1,name="Insulinoterapia - Não iniciaram",status="completed",sets=sets,
        template_name="matricula_aulas_nao_iniciadas",language="pt_BR",
        snapshot_at="2026-12-21T20:00:00+00:00",first_day="2026-12-17",last_day="2026-12-18",
        metrics=metrics,distinct_contacts=4588,inbound=140,respondents=108,financial=financial,
        meta=dict(start="2026-12-17",end="2026-12-21",waba_configured=True,templates=[
            dict(name="matricula_aulas_nao_iniciadas",language="pt_BR",meta_id="123",rows=[{}],
                 totals=dict(clicks=495,unique_clicks=434),days=2,partial=[],
                 sync=dict(state="ok",checked_at="2026-12-21T19:00:00+00:00"))]))


class Tests(unittest.TestCase):
    def test_ready(self):
        data=fixture()
        self.assertTrue(report_ready(data))
        data["status"]="paused"
        self.assertFalse(report_ready(data))
        data["status"]="mixed"
        data["sets"][0]["status"]="cancelled"
        self.assertTrue(report_ready(data))
        data["metrics"]["pending"]=1
        self.assertFalse(report_ready(data))
        data["metrics"]["pending"]=0
        data["sets"][0]["status"]="running"
        self.assertFalse(report_ready(data))
        with self.assertRaises(ValueError):
            build_pdf(data)
        data["sets"]=[]
        self.assertFalse(report_ready(data))

    def test_report(self):
        data=fixture()
        before=copy.deepcopy(data)
        pdf=build_pdf(data)
        self.assertTrue(pdf.startswith(b"%PDF"))
        self.assertGreater(len(pdf),3000)
        self.assertEqual(data,before)

    def test_without_finance_and_meta(self):
        data=fixture()
        del data["financial"]
        for s in data["sets"]:
            del s["finance"]
        data["meta"]["templates"]=[]
        self.assertTrue(build_pdf(data).startswith(b"%PDF"))

    def test_long_rows_and_pages(self):
        data=fixture()
        data["name"]="Campanha de comunicação <teste> & revisão "*5
        data["sets"]=[dict(data["sets"][0],label=f"Conjunto {i} - "+("descrição extensa "*7)) for i in range(60)]
        self.assertTrue(build_pdf(data).startswith(b"%PDF"))

    def test_format(self):
        self.assertEqual(number(10184),"10.184")
        self.assertEqual(number(None),"—")
        self.assertEqual(money(1234567000),"R$ 1.234,57")

