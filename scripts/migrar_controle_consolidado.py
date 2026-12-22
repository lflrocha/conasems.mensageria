import argparse
from conasems.mensageria.storage import get_connection
from conasems.mensageria.campaign_collections_schema import create_schema

def main():
    p=argparse.ArgumentParser()
    p.add_argument("--confirmar",action="store_true")
    a=p.parse_args()
    c=get_connection()
    try:
        c.execute("PRAGMA foreign_keys=ON")
        c.execute("BEGIN IMMEDIATE")
        create_schema(c)
        if a.confirmar:
            c.commit()
            print("Migração concluída. Campanhas e mensagens preservadas.")
        else:
            c.rollback()
            print("Simulação concluída. Nenhum registro alterado.")
    finally:
        c.close()

if __name__=="__main__":
    main()
