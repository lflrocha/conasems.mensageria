
# Entrada padronizada: instala as proteções antes de importar a aplicação.
if __name__ == "__main__":
    from suporte_testes import executar_arquivo
    raise SystemExit(executar_arquivo(__file__))

import os,tempfile
from datetime import datetime,timezone,timedelta
from conasems.mensageria.storage import get_connection,get_db_path
from conasems.mensageria.services.messaging_quota import MessagingQuotaService,migrate


def main():
    class Limits:
        scope=('test','waba','phone')
        moment=datetime(2026,12,17,16,tzinfo=timezone.utc)
        nominal=1900
        valid=True
        def clock(self):return self.moment
        def status(self):return {'nominal_operational_limit':self.nominal if self.valid else None,'quality_gate_ok':self.valid,'fresh':self.valid}
    with tempfile.TemporaryDirectory() as d:
        os.environ['MENSAGERIA_DB_PATH']=d+'/test.db'
        assert str(get_db_path())==d+'/test.db'
        c=get_connection()
        c.executescript('CREATE TABLE campaign_recipients(id,contact_id,attempts,last_attempt_at,status,message_id); CREATE TABLE messages(id,contact_id,created_at,direction);')
        l=Limits(); t=(l.moment-timedelta(hours=1)).isoformat()
        c.executemany('INSERT INTO campaign_recipients VALUES(?,?,?,?,?,?)',[(1,10,1,t,'delivered',1),(2,10,1,t,'failed',None),(3,11,1,t,'uncertain',None)])
        c.executemany('INSERT INTO messages VALUES(?,?,?,?)',[(1,10,t,'outbound'),(2,12,t,'outbound'),(3,12,t,'inbound')]);c.commit();c.close()
        migrate();migrate(); s=MessagingQuotaService(l)
        assert s.status()['local_capacity_estimate'] is None
        assert s.bootstrap(100)['window_units']==104
        assert not s.status()['initialized']
        assert s.bootstrap(100,True)['window_units']==104
        assert s.status()['local_capacity_estimate']==1796
        assert s.status()['known_distinct_contacts']==3
        try:s.bootstrap(100,True)
        except ValueError:pass
        else:raise AssertionError('Reimportacao aceita')
        c=get_connection();c.execute('DELETE FROM messages');c.execute('DELETE FROM campaign_recipients');c.commit();c.close()
        assert s.status()['window_units']==104
        l.nominal=9900;assert s.status()['local_capacity_estimate']==9796
        l.valid=False;assert s.status()['local_capacity_estimate'] is None
        l.valid=True;l.moment+=timedelta(hours=23);assert s.status()['window_units']==100
        l.moment+=timedelta(hours=1);assert s.status()['window_units']==0

        assert s.status()['capacity_gate_ok'] is True
        assert s.status()['local_capacity_estimate'] == 9900

        # Bloqueio por capacidade esgotada
        l.nominal = 0
        assert s.status()['capacity_gate_ok'] is False
        assert s.status()['local_capacity_estimate'] == 0

        # Bloqueio por informacoes invalidas da Meta
        l.nominal = 9900
        l.valid = False
        assert s.status()['capacity_gate_ok'] is False
        assert s.status()['local_capacity_estimate'] is None

        # Retomada apos normalizacao das informacoes
        l.valid = True
        assert s.status()['capacity_gate_ok'] is True
        assert s.status()['local_capacity_estimate'] == 9900



    print('OK: migracao, simulacao, importacao, duplicidade, falhas, incerteza, exclusao, aumento, validade e janela de 24h.')


import unittest


class FluxoIntegradoTests(unittest.TestCase):
    def test_fluxo_integrado(self):
        main()
