import argparse,json
from conasems.mensageria.services.messaging_quota import MessagingQuotaService,migrate

def main():
    p=argparse.ArgumentParser()
    sub=p.add_subparsers(dest='action',required=True)
    sub.add_parser('migrar')
    sub.add_parser('status')
    b=sub.add_parser('importar-historico')
    b.add_argument('--reserva-historica',type=int,required=True)
    b.add_argument('--confirmar',action='store_true')
    a=p.parse_args()
    if a.action=='migrar':
        migrate(); print('Migracao de capacidade concluida.'); return
    s=MessagingQuotaService()
    result=s.status() if a.action=='status' else s.bootstrap(a.reserva_historica,a.confirmar)
    print(json.dumps(result,ensure_ascii=False,indent=2))
if __name__=='__main__':main()
