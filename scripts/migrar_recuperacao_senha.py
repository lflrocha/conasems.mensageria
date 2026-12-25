"""Migração aditiva: simulação por padrão."""
import argparse
import json
from conasems.mensageria.storage import get_connection
from conasems.mensageria.password_reset_schema import migrate, missing_tables

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--confirmar",action="store_true")
    a=p.parse_args()
    c=get_connection()
    try:
        if a.confirmar:
            c.execute("BEGIN IMMEDIATE")
            result={"modo":"confirmado","tabelas_criadas":migrate(c)}
            c.commit()
        else:
            c.execute("PRAGMA query_only=ON")
            result={"modo":"somente_leitura","tabelas_ausentes":missing_tables(c)}
        print(json.dumps(result,ensure_ascii=False,indent=2))
    finally:
        c.close()
if __name__=="__main__":
    main()
