"""Cria somente a tabela de fechamento mensal, sem alterar lançamentos existentes."""
import argparse
from conasems.mensageria.storage import get_connection
from conasems.mensageria.monthly_billing_schema import create_schema


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--confirmar",action="store_true")
    a=p.parse_args()
    conn=get_connection()
    try:
        conn.execute("BEGIN IMMEDIATE")
        create_schema(conn)
        if a.confirmar:
            conn.commit()
            print("Migração de conciliação mensal concluída.")
        else:
            conn.rollback()
            print("Simulação concluída. Nenhuma alteração aplicada.")
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


if __name__=="__main__":
    main()
