"""Migração aditiva de sessões. Sem confirmação, apenas consulta."""
import argparse
import json

from conasems.mensageria.storage import get_connection
from conasems.mensageria.session_schema import migrate, missing_tables


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--confirmar",action="store_true")
    args=parser.parse_args()
    c=get_connection()
    try:
        if args.confirmar:
            c.execute("BEGIN IMMEDIATE")
            result={"modo":"confirmado","tabelas_criadas":migrate(c)}
            c.commit()
        else:
            c.execute("PRAGMA query_only=ON")
            result={"modo":"somente_leitura","tabelas_ausentes":missing_tables(c)}
        print(json.dumps(result,ensure_ascii=False,indent=2))
    except Exception:
        c.rollback()
        raise
    finally:
        c.close()


if __name__=="__main__":
    main()
