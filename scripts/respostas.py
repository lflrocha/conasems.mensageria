"""Consulta administrativa de respostas pendentes; somente leitura."""
import argparse
import json
from conasems.mensageria.storage import get_connection

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("acao",choices=["pendencias"])
    p.parse_args()
    conn=get_connection()
    try:
        conn.execute("PRAGMA query_only=ON")
        rows=conn.execute("""SELECT token,contact_id,user_id,username,status,wamid,created_at,updated_at
            FROM inbox_replies WHERE status IN ('prepared','sending','uncertain') ORDER BY created_at""")
        print(json.dumps([dict(row) for row in rows],ensure_ascii=False,indent=2))
    finally:
        conn.close()

if __name__=="__main__":
    main()
