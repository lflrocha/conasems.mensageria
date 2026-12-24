
# Entrada padronizada: instala as proteções antes de importar a aplicação.
if __name__ == "__main__":
    from suporte_testes import executar_arquivo
    raise SystemExit(executar_arquivo(__file__))

import os, tempfile
from datetime import datetime, timezone
from conasems.mensageria.storage import get_connection, get_db_path
from conasems.mensageria.services.templates import TemplateService
from conasems.mensageria.whatsapp import WhatsApp
from conasems.mensageria.admin.views.operation import release_time
from conasems.mensageria.admin.permissions import ROLE_PERMISSIONS
from conasems.mensageria.exceptions import MensageriaError, ConfigurationError

def item(id, name='modelo', status='APPROVED'):
    return dict(id=id,name=name,category='UTILITY',language='pt_BR',status=status,components=[])

class Manager:
    rows = []
    def list(self): return self.rows

class API:
    waba_id = 'test'
    list_templates = WhatsApp.list_templates
    def __init__(self, pages): self.pages=iter(pages)
    def _request(self,*a,**kw): return next(self.pages)

def rejects(fn, exc):
    try: fn()
    except exc: return
    raise AssertionError('Falha esperada nao ocorreu')

def main():
    with tempfile.TemporaryDirectory() as d:
        os.environ['MENSAGERIA_DB_PATH']=d+'/test.db'
        assert str(get_db_path())==d+'/test.db'
        c=get_connection()
        c.execute('CREATE TABLE templates(id INTEGER PRIMARY KEY,meta_id TEXT UNIQUE,name TEXT,category TEXT,language TEXT,status TEXT,components TEXT,updated_at TEXT)')
        c.commit();c.close()
        m=Manager();s=TemplateService(m)
        m.rows=[item('1'),item('2','outro')];assert s.synchronize()['inserted']==2
        old=s.get('modelo'); m.rows=[item('2','outro')]
        assert s.synchronize()['deleted']==1
        assert len(s.list())==1 and not s.is_approved('modelo')
        deleted=s.list(status='DELETED')[0];assert deleted['id']==old['id'] and deleted['components']==old['components']
        assert s.synchronize()['deleted']==0
        m.rows=[];rejects(s.synchronize,MensageriaError);assert len(s.list())==1
        m.rows=[item('2','outro'),item('2','outro')];rejects(s.synchronize,MensageriaError)
        m.rows=[{'id':'2'}];rejects(s.synchronize,MensageriaError)
        m.rows=[item('2','outro'),item('3')];s.synchronize();assert s.get('modelo')['meta_id']=='3'
        m.rows=[item('1'),item('2','outro')];s.synchronize();assert s.get('modelo')['meta_id']=='1'
        assert len(API([{'data':[item('1')],'paging':{'next':'x','cursors':{'after':'a'}}},{'data':[item('2')]}]).list_templates())==2
        rejects(API([{'data':[item('1')],'paging':{'next':'x'}}]).list_templates,ConfigurationError)
        rejects(API([{'data':[item('1')],'paging':{'next':'x','cursors':{'after':'a'}}},{'data':[item('2')],'paging':{'next':'x','cursors':{'after':'a'}}}]).list_templates,ConfigurationError)
        rejects(API([{}]).list_templates,ConfigurationError)
        events=[{'occurred_at':100,'units':100},{'occurred_at':200,'units':1}]
        assert release_time(events,2000,1900)==datetime.fromtimestamp(86600,timezone.utc).isoformat()
        assert release_time(events,100,1900) is None
        assert 'operation.view' in ROLE_PERMISSIONS['manager'] and 'operation.view' not in ROLE_PERMISSIONS['operator'] and 'operation.view' not in ROLE_PERMISSIONS['viewer']
    print('OK: exclusao logica, preservacao, reativacao, paginacao, protecao contra lista vazia e incompleta, previsao e permissoes.')


import unittest


class FluxoIntegradoTests(unittest.TestCase):
    def test_fluxo_integrado(self):
        main()
