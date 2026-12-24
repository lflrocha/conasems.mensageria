
# Entrada padronizada: instala as proteções antes de importar a aplicação.
if __name__ == "__main__":
    from suporte_testes import executar_arquivo
    raise SystemExit(executar_arquivo(__file__))

import os
import tempfile
from datetime import datetime, timedelta, timezone
from conasems.mensageria.limits_schema import migrate
from conasems.mensageria.storage import get_db_path
from conasems.mensageria.services.messaging_limits import MessagingLimitsService, FIELD

class Fake:
    phone='TIER_2K'
    waba='TIER_2K'
    quality='GREEN'
    fail=False
    def _request(self, method, endpoint, **kwargs):
        assert method=='GET'
        if self.fail: raise RuntimeError('fake failure')
        return {'id':endpoint, FIELD:self.phone if endpoint=='p' else self.waba,
                'quality_rating':self.quality}


def main():
    with tempfile.TemporaryDirectory() as tmp:
        path=os.path.join(tmp,'test.db')
        os.environ['MENSAGERIA_DB_PATH']=path
        os.environ['MENSAGERIA_LIMITS_MAX_AGE']='900'
        os.environ['MENSAGERIA_LIMITS_SAFETY_MARGIN']='100'
        assert str(get_db_path())==path
        migrate(); migrate()
        fake=Fake(); time=[datetime.now(timezone.utc)]
        s=MessagingLimitsService(api=fake,scope=('b','w','p'),clock=lambda:time[0])
        assert not s.status()['quality_gate_ok']
        assert s.sync()['nominal_operational_limit']==1900
        fake.phone=fake.waba='TIER_10K'
        assert s.sync()['nominal_operational_limit']==9900
        fake.waba='TIER_2K'
        assert s.sync()['snapshot']['state']=='error'
        assert not s.status()['quality_gate_ok']
        fake.waba=fake.phone; fake.fail=True
        assert not s.sync()['quality_gate_ok']
        fake.fail=False; fake.quality='RED'
        assert not s.sync()['quality_gate_ok']
        fake.quality='GREEN'
        assert s.sync()['quality_gate_ok']
        time[0]+=timedelta(seconds=901)
        assert not s.status()['fresh']
        fake.phone=fake.waba='TIER_UNLIMITED'
        r=s.sync(); assert r['unlimited_reported'] and r['nominal_operational_limit'] is None
        fake.phone=fake.waba='NEW_UNKNOWN'
        assert s.sync()['snapshot']['state']=='error'
        assert len(s.history())==8
        assert not MessagingLimitsService(api=fake,scope=('other','w','p')).status()['quality_gate_ok']
        print('OK: migracao, consulta, aumento, divergencia, erro, qualidade, validade, ilimitado, escopo e historico.')


import unittest


class FluxoIntegradoTests(unittest.TestCase):
    def test_fluxo_integrado(self):
        main()
