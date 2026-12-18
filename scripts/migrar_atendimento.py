from conasems.mensageria.storage import get_connection
from conasems.mensageria.inbox_schema import DDL

if __name__ == "__main__":
    conn=get_connection()
    try:
        conn.executescript("BEGIN IMMEDIATE;\n"+DDL+"\nCOMMIT;")
        print("Migração de atendimento concluída. Mensagens originais preservadas.")
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
