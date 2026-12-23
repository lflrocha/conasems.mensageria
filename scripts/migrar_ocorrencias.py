import argparse
from conasems.mensageria.storage import get_connection
from conasems.mensageria.services.occurrences import migrate
p=argparse.ArgumentParser(description="Migração aditiva de ocorrências")
p.add_argument("--confirmar",action="store_true")
a=p.parse_args()
c=get_connection()
try:
    c.execute("BEGIN IMMEDIATE")
    migrate(c)
    if a.confirmar:
        c.commit()
        print("Migração concluída. Dados de envio preservados.")
    else:
        c.rollback()
        print("Simulação concluída. Nenhuma alteração persistida.")
finally:
    c.close()
