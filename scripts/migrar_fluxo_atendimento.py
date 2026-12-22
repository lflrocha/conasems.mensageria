"""Cria somente a estrutura de organização da caixa de entrada."""
from conasems.mensageria.storage import get_connection
from conasems.mensageria.inbox_workflow_schema import DDL

if __name__ == "__main__":
    c=get_connection()
    try:
        c.executescript("BEGIN IMMEDIATE;\n"+DDL+"\nCOMMIT;")
        print("Migração concluída. Mensagens e leituras preservadas.")
    finally:
        c.close()
