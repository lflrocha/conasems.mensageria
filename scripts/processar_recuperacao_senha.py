"""Fila independente de e-mails de recuperação. Nunca reenvia uma tentativa."""
import argparse
import json
import sys
from dotenv import load_dotenv
from conasems.mensageria.services.password_reset import ResetService

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--confirmar",action="store_true",required=True)
    p.parse_args()
    load_dotenv()
    try:
        service=ResetService()
        state=service.deliver_one()
        print(json.dumps({"resultado":state}))
        return 1 if state in ("uncertain","failed") else 0
    except Exception as exc:
        print("Falha na fila de recuperação: "+type(exc).__name__,file=sys.stderr)
        return 1
if __name__=="__main__":
    raise SystemExit(main())
