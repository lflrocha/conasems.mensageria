"""Migração aditiva; histórico somente com autorização explícita."""
import argparse
import json
from conasems.mensageria.storage import get_connection
from conasems.mensageria.campaign_collections_schema import create_schema
from conasems.mensageria.services.campaign_collections import HISTORY
from conasems.mensageria.services.collection_finance import overview,set_budget_in_transaction


def migrate(conn,confirm,seed,operator):
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("BEGIN IMMEDIATE")
    try:
        create_schema(conn)
        results=[]
        if seed:
            for key,name,template,language,audience,sets in HISTORY:
                row=conn.execute("SELECT * FROM campaign_collections WHERE collection_key=?",(key,)).fetchone()
                if not row:
                    raise ValueError("Campanha histórica não encontrada: "+name)
                cid=row["id"]
                state=overview(conn,cid)
                if state["budget"] is not None:
                    results.append({"id":cid,"campanha":name,"acao":"preservado","limite":state["limit"]})
                    continue
                children=conn.execute("""
                    SELECT c.id,c.status,c.template_name,c.language FROM campaigns c
                    JOIN campaign_collection_sets s ON s.campaign_id=c.id WHERE s.collection_id=?
                """,(cid,)).fetchall()
                if ({c["id"] for c in children}!={item[0] for item in sets}
                    or any((c["status"],c["template_name"],c["language"])!=("completed",template,language) for c in children)
                    or any(s["limit_micros"] is None for s in state["sets"])
                    or state["effective_micros"]!=state["allocated_micros"]):
                    raise ValueError("Histórico divergente; autorize manualmente: "+name)
                result=set_budget_in_transaction(conn,cid,state["allocated_micros"],operator,
                      "Consolidação dos limites previamente autorizados dos conjuntos históricos.")
                results.append({"id":cid,"campanha":name,"acao":"consolidado","limite":result["limit"]})
        if confirm:
            conn.commit()
        else:
            conn.rollback()
        return {"modo":"aplicado" if confirm else "simulacao","historico":results}
    except BaseException:
        conn.rollback()
        raise


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--autorizar-historico",action="store_true")
    parser.add_argument("--operador")
    parser.add_argument("--confirmar",action="store_true")
    args=parser.parse_args()
    if args.autorizar_historico and not (args.operador or "").strip():
        parser.error("Informe --operador para autorizar o histórico.")
    conn=get_connection()
    try:
        print(json.dumps(migrate(conn,args.confirmar,args.autorizar_historico,args.operador),
                         ensure_ascii=False,indent=2))
    except Exception as exc:
        parser.exit(1,f"Migração não aplicada: {exc}\n")
    finally:
        conn.close()


if __name__=="__main__":
    main()
