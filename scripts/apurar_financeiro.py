import argparse,json
from conasems.mensageria.services.financial_apuration import report
from conasems.mensageria.services.finance import FinanceService

if __name__ == '__main__':
    p=argparse.ArgumentParser(description='Apuracao financeira provisoria, somente leitura')
    p.add_argument('--mes',default=FinanceService.today()[:7])
    p.add_argument('--campanha',type=int)
    a=p.parse_args()
    print(json.dumps(report(a.mes,a.campanha),ensure_ascii=False,indent=2))
