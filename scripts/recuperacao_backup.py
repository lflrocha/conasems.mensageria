"""Consulta e liberação excepcional de uma base promovida após restauração.
Não restaura, não envia e não inicia serviços.
"""
import argparse
import json
import os

from conasems.mensageria.exceptions import MensageriaError
from conasems.mensageria.storage import get_connection, get_db_path
from conasems.mensageria.services.dispatch_lock import dispatch_lock
from conasems.mensageria.services import recovery_hold


def main():
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("status")
    a = sub.add_parser("liberar")
    a.add_argument("--operador", required=True)
    a.add_argument("--motivo", required=True)
    a.add_argument("--confirmar-conciliacao", action="store_true", required=True,
                   help="Confirma revisão de mensagens posteriores ao backup, opt-outs, contas, limites e financeiro.")
    args = p.parse_args()
    try:
        if not get_db_path().is_file():
            raise MensageriaError("Banco não localizado; nenhuma alteração efetuada.")
        if args.cmd == "status":
            conn = get_connection()
            try:
                conn.execute("PRAGMA query_only=ON")
                result = recovery_hold.status(conn)
            finally:
                conn.close()
        else:
            disabled = all(os.getenv(k, "false").strip().lower() == "false" for k in (
                "MENSAGERIA_DISPATCHER_ENABLED", "MENSAGERIA_INBOX_REPLY_ENABLED",
                "MENSAGERIA_INBOX_REPLY_STAFF_ENABLED"))
            with dispatch_lock():
                conn = get_connection()
                try:
                    conn.execute("PRAGMA foreign_keys=ON")
                    conn.execute("BEGIN IMMEDIATE")
                    result = recovery_hold.release(conn,args.operador,args.motivo,outbound_disabled=disabled)
                    conn.commit()
                except BaseException:
                    conn.rollback()
                    raise
                finally:
                    conn.close()
        print(json.dumps(result,ensure_ascii=False,indent=2))
        return 0
    except MensageriaError as exc:
        p.exit(1, f"Erro: {exc}\n")


if __name__ == "__main__":
    raise SystemExit(main())
