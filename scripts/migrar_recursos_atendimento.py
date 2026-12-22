from conasems.mensageria.storage import get_connection
from conasems.mensageria.inbox_tools_schema import DDL

if __name__=="__main__":
    c=get_connection()
    try:
        c.executescript("BEGIN IMMEDIATE;\n"+DDL+"\nCOMMIT;")
        print("Estrutura de respostas rápidas criada. Nenhum texto ou mensagem pré-cadastrado.")
    finally:
        c.close()
