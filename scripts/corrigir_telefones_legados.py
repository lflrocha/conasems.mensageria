"""Diagnóstico de telefones. Correção explícita de um único contato por vez."""
import argparse
import json
from collections import Counter
from conasems.mensageria.storage import get_connection
from conasems.mensageria.exceptions import MensageriaError
from conasems.mensageria.services.legacy_phone import inspect, promote
from conasems.mensageria.services.dispatch_lock import dispatch_lock

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--contato",type=int)
    p.add_argument("--operador")
    p.add_argument("--motivo")
    p.add_argument("--confirmar",action="store_true")
    a=p.parse_args()
    if a.confirmar and (not a.contato or not a.operador or not a.motivo):
        p.error("Confirmação exige --contato, --operador e --motivo. Não há alteração em massa.")
    if a.confirmar:
        with dispatch_lock():
            conn=get_connection()
            try:
                conn.execute("PRAGMA foreign_keys=ON")
                conn.execute("BEGIN IMMEDIATE")
                changed=promote(conn,a.contato,actor=a.operador,reason=a.motivo)
                conn.commit()
                print(json.dumps({"modo":"aplicacao","contato":a.contato,"alterado":changed},ensure_ascii=False,indent=2))
            except BaseException:
                conn.rollback()
                raise
            finally:
                conn.close()
    else:
        conn=get_connection()
        try:
            conn.execute("PRAGMA query_only=ON")
            conn.execute("BEGIN")
            rows=conn.execute("SELECT * FROM contacts WHERE id=?" if a.contato else "SELECT * FROM contacts", (a.contato,) if a.contato else ()).fetchall()
            counts=Counter()
            detail=[]
            for row in rows:
                status,target=inspect(conn,row)
                counts[status]+=1
                if a.contato:
                    detail.append({"contato":row["id"],"situacao":status,"alias_candidato":bool(target)})
            print(json.dumps({"modo":"somente_leitura","total":len(rows),"situacoes":dict(sorted(counts.items())),"detalhes":detail},ensure_ascii=False,indent=2))
        finally:
            conn.close()
if __name__=="__main__":
    try:
        main()
    except MensageriaError as exc:
        raise SystemExit(str(exc))
