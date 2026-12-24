
# Entrada padronizada: instala as proteções antes de importar a aplicação.
if __name__ == "__main__":
    from suporte_testes import executar_arquivo
    raise SystemExit(executar_arquivo(__file__))

import os, tempfile
from datetime import datetime, timezone, timedelta
from conasems.mensageria.storage import get_connection
from conasems.mensageria.services.messaging_limits import MessagingLimitsService
from conasems.mensageria.services.messaging_quota import (migrate, MessagingQuotaService, quota_check, reserve_campaign, QuotaBlockError, require_send_context, quota_send_context)

def blocked(fn):
    try: fn()
    except QuotaBlockError: return
    raise AssertionError('Bloqueio esperado')

def main():
    with tempfile.TemporaryDirectory() as tmp:
        os.environ['MENSAGERIA_DB_PATH']=tmp+'/test.db'
        os.environ['MENSAGERIA_LIMITS_SAFETY_MARGIN']='1'
        os.environ['MENSAGERIA_LIMITS_MAX_AGE']='900'
        clock=[datetime(2026,12,17,12,tzinfo=timezone.utc)]
        migrate()
        c=get_connection()
        try:
            c.execute('CREATE TABLE messaging_limit_snapshots (id INTEGER PRIMARY KEY,business_id TEXT,waba_id TEXT,phone_id TEXT,checked_at TEXT,state TEXT,tier TEXT,limit_count INTEGER,quality TEXT,details TEXT)')
            c.commit()
            s=MessagingQuotaService(MessagingLimitsService(scope=('b','w','p'),clock=lambda:clock[0]))
            def snap(limit=3,quality='GREEN'):
                c.execute('INSERT INTO messaging_limit_snapshots VALUES(NULL,?,?,?,?,?,?,?,?,?)',('b','w','p',clock[0].isoformat(),'ok','TIER_2K',limit,quality,'{}'))
            c.execute('BEGIN IMMEDIATE'); snap()
            blocked(lambda:quota_check(c,s))
            c.execute('INSERT INTO messaging_quota_bootstrap VALUES(?,?,0)',('b',int(clock[0].timestamp())))
            assert quota_check(c,s)==2
            reserve_campaign(c,s,{'recipient_id':1,'contact_id':1})
            reserve_campaign(c,s,{'recipient_id':2,'contact_id':2})
            blocked(lambda:quota_check(c,s))
            assert quota_check(c,s,'recipient:1')==1
            c.rollback()
            assert c.execute('SELECT COUNT(*) FROM messaging_quota_events').fetchone()[0]==0
            c.execute('BEGIN IMMEDIATE'); snap(); c.execute('INSERT INTO messaging_quota_bootstrap VALUES(?,?,0)',('b',int(clock[0].timestamp())))
            reserve_campaign(c,s,{'recipient_id':1,'contact_id':1}); c.commit()
            c.execute('BEGIN IMMEDIATE'); snap(10000); assert quota_check(c,s)==9998; c.commit()
            clock[0]+=timedelta(minutes=16); c.execute('BEGIN IMMEDIATE'); blocked(lambda:quota_check(c,s)); snap(10000,'RED'); blocked(lambda:quota_check(c,s)); c.commit()
            clock[0]+=timedelta(hours=24); c.execute('BEGIN IMMEDIATE'); snap(); assert quota_check(c,s)==2; c.rollback()
            blocked(require_send_context)
            with quota_send_context({'recipient_id':1,'phone':'5561999999999','template_name':'x','language':'pt_BR'}):
                assert require_send_context()['recipient_id']==1
            blocked(require_send_context)
        finally: c.close()
    print('OK: bootstrap, reserva, rollback, limite, aumento, validade, qualidade, janela e contexto de envio.')


import unittest


class FluxoIntegradoTests(unittest.TestCase):
    def test_fluxo_integrado(self):
        main()
