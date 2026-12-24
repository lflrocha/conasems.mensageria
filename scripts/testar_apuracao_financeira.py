
# Entrada padronizada: instala as proteções antes de importar a aplicação.
if __name__ == "__main__":
    from suporte_testes import executar_arquivo
    raise SystemExit(executar_arquivo(__file__))

import sqlite3
from conasems.mensageria.financial_schema import FINANCIAL_SCHEMA
from conasems.mensageria.services.financial_apuration import summarize


def main():
    c=sqlite3.connect(':memory:')
    c.row_factory=sqlite3.Row
    c.executescript("""CREATE TABLE campaigns(id INTEGER PRIMARY KEY,name TEXT);
    CREATE TABLE campaign_recipients(id INTEGER PRIMARY KEY,status TEXT);
    CREATE TABLE messages(id INTEGER PRIMARY KEY,status TEXT);
    CREATE TABLE message_status(id INTEGER PRIMARY KEY,message_id INTEGER,status TEXT);
    INSERT INTO campaigns VALUES(1,'Teste');"""+FINANCIAL_SCHEMA)
    t='2026-12-17T15:00:00+00:00'
    c.execute("INSERT INTO financial_rates VALUES(1,'UTILITY','BR','BRL',35000,'2026-12-01','teste','teste',?)",(t,))
    for i,status in enumerate(['delivered','read','failed','sent','delivered','delivered','read','uncertain','skipped','delivered'],1):
        c.execute('INSERT INTO campaign_recipients VALUES(?,?)',(i,status))
        c.execute('INSERT INTO messages VALUES(?,?)',(i,status))
        ledger_status={8:'uncertain',9:'released',10:'confirmed'}.get(i,'estimated')
        c.execute("""INSERT INTO financial_ledger(id,campaign_id,recipient_id,message_id,rate_id,category,accounting_month,estimated_micros,status,reserved_at,updated_at,confirmed_micros) VALUES(?,1,?,?,1,'UTILITY','2026-12',35000,?,?,?,?)""",(i,i,i,ledger_status,t,t,30000 if i==10 else None))
    def event(mid,billable,cat='utility',status='delivered',model='PMP'):
        sid=c.execute('INSERT INTO message_status(message_id,status) VALUES(?,?)',(mid,status)).lastrowid
        c.execute("INSERT INTO message_pricing(message_id,message_status_id,billable,pricing_model,category,event_at,payload,created_at) VALUES(?,?,?,?,?,?,'{}',?)",(mid,sid,billable,model,cat,t,t))
    event(1,1);event(1,1,status='read');event(2,0);event(5,1,'marketing');event(6,1);event(6,0,status='read');event(7,1,model='CBP');event(10,1)
    c.commit()
    before=c.total_changes
    r=summarize(c,'2026-12')
    assert r['counts']=={'billable':2,'free':1,'failed':1,'pending':1,'category_mismatch':1,'conflict':1,'unsupported':1,'uncertain':1,'released':1},r
    assert r['apured_micros']==70000
    assert r['groups'][0]['committed_micros']==310000
    assert r['groups'][0]['confirmed_micros']==30000
    assert summarize(c,'2026-12',1)['groups']==r['groups']
    assert summarize(c,'2026-11')['records']==0
    assert c.total_changes==before
    # late delivery: failed is not zero cost; new evidence updates automatically
    c.execute("UPDATE messages SET status='delivered' WHERE id=3");event(3,1)
    assert summarize(c,'2026-12')['apured_micros']==105000
    # conflicting evidence revokes provisional calculation
    event(3,0,status='read')
    assert summarize(c,'2026-12')['apured_micros']==70000
    print('OK: apuracao, duplicidade, gratuidade, falha, divergencia, pendencia, eventos tardios, filtros e preservacao do orcamento.')


import unittest


class FluxoIntegradoTests(unittest.TestCase):
    def test_fluxo_integrado(self):
        main()
