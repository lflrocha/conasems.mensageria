import argparse,json
from datetime import timedelta
from conasems.mensageria.services.analytics import sync,report,utcnow
if __name__=='__main__':
    p=argparse.ArgumentParser(); p.add_argument('action',choices=['sincronizar','relatorio']); today=utcnow().date(); p.add_argument('--inicio',default=(today-timedelta(days=6)).isoformat()); p.add_argument('--fim',default=today.isoformat()); p.add_argument('--template',default=''); p.add_argument('--categoria',default=''); a=p.parse_args()
    r=sync(a.inicio,a.fim) if a.action=='sincronizar' else report(a.inicio,a.fim,a.template,a.categoria)
    print(json.dumps(r,ensure_ascii=False,indent=2)); raise SystemExit(2 if r.get('errors') else 0)
