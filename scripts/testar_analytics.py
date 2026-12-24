
# Entrada padronizada: instala as proteções antes de importar a aplicação.
if __name__ == "__main__":
    from suporte_testes import executar_arquivo
    raise SystemExit(executar_arquivo(__file__))

import os,tempfile
from datetime import datetime,timezone,timedelta
from conasems.mensageria.storage import get_connection,get_db_path
from conasems.mensageria.analytics_schema import migrate
from conasems.mensageria.services.analytics import sync,report,parse


def main():
    with tempfile.TemporaryDirectory() as d:
        os.environ['MENSAGERIA_DB_PATH']=d+'/test.db'; assert str(get_db_path())==d+'/test.db'
        c=get_connection(); c.executescript("CREATE TABLE templates(meta_id TEXT,name TEXT,language TEXT,category TEXT,status TEXT); INSERT INTO templates VALUES('1','teste','pt_BR','UTILITY','APPROVED');"); c.commit(); c.close(); migrate(); migrate()
        day=(datetime.now(timezone.utc).date()-timedelta(days=1)).isoformat(); stamp=int(datetime.fromisoformat(day+'T00:00:00+00:00').timestamp())
        class Fake:
            n=10; fail=False; empty=False
            def _request(self,method,endpoint,**kwargs):
                assert method=='GET' and endpoint=='w/template_analytics'
                if self.fail: raise RuntimeError('fake')
                return {'data':[] if self.empty else [{'data_points':[{'template_id':'1','start':stamp,'end':stamp+86400,'sent':self.n,'delivered':8,'read':4,'clicked':[{'type':'url_button','button_content':'AVA','count':3},{'type':'unique_url_button','button_content':'AVA','count':2}]}]}]}
        fake=Fake(); assert sync(day,day,fake,'w')['updated_days']==1
        assert report(day,day,waba='w')['totals']['click_rate']==25
        fake.n=12; sync(day,day,fake,'w'); assert report(day,day,waba='w')['totals']['sent']==12
        fake.fail=True; assert sync(day,day,fake,'w')['errors']==1; assert report(day,day,waba='w')['totals']['sent']==12
        fake.fail=False; fake.empty=True; assert sync(day,day,fake,'w')['empty']==1; assert report(day,day,waba='w')['totals']['sent']==12
        assert report(day,day,waba='other')['totals']['sent'] is None
        assert report(day,day,category='MARKETING',waba='w')['rows']==[]
        try: parse({'data':[],'paging':{'next':'x'}},'1',day,day)
        except ValueError: pass
        else: raise AssertionError('Paginacao aceita')
        print('OK: migracao, coleta, substituicao, erro, vazio, escopo, filtros, taxas e paginacao.')


import unittest


class FluxoIntegradoTests(unittest.TestCase):
    def test_fluxo_integrado(self):
        main()
