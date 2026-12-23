import argparse
import json
from conasems.mensageria.services.contact_delivery import migrate

if __name__=="__main__":
    p=argparse.ArgumentParser(description="Apuração retroativa da entregabilidade. Sem confirmação não grava.")
    p.add_argument("--confirmar",action="store_true")
    args=p.parse_args()
    print(json.dumps(migrate(args.confirmar),ensure_ascii=False,indent=2))
