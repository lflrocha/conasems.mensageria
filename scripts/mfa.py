"""Administração local de MFA. Execute como usuário de serviço, via SSH."""
import argparse
import json
from datetime import datetime, timezone
from conasems.mensageria.services.mfa import MFAService, prepare_key, read_key, key_path, required, unseal
from conasems.mensageria.services.admin_users import AdminUserService
from conasems.mensageria.storage import get_connection
from conasems.mensageria.exceptions import MensageriaError
from conasems.mensageria.mfa_schema import missing_tables, migrate


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="cmd",required=True)
    migration = sub.add_parser("migrar")
    migration.add_argument("--confirmar",action="store_true")
    prepare = sub.add_parser("preparar-chave")
    prepare.add_argument("--confirmar",action="store_true",required=True)
    sub.add_parser("verificar-chave")
    sub.add_parser("status")
    for name in ("redefinir","desativar-consulta"):
        command = sub.add_parser(name)
        command.add_argument("username")
        command.add_argument("--operador",required=True)
        command.add_argument("--confirmar",action="store_true",required=True)
    args = parser.parse_args()
    service = MFAService(AdminUserService.audit)
    try:
        if args.cmd in ("migrar","preparar-chave"):
            conn = get_connection()
            try:
                if args.cmd=="migrar":
                    if not args.confirmar:
                        conn.execute("PRAGMA query_only=ON")
                        result = {"modo":"somente_leitura","tabelas_ausentes":missing_tables(conn)}
                    else:
                        conn.execute("BEGIN IMMEDIATE")
                        result = {"modo":"confirmado","tabelas_criadas":migrate(conn)}
                        conn.commit()
                else:
                    conn.execute("BEGIN IMMEDIATE")
                    result = {"criada":prepare_key(conn),"arquivo":str(key_path())}
                    conn.commit()
            except Exception:
                conn.rollback()
                raise
            finally:
                conn.close()
        elif args.cmd=="verificar-chave":
            key = read_key()
            conn = get_connection()
            try:
                conn.execute("PRAGMA query_only=ON")
                count = 0
                for row in conn.execute("SELECT user_id,secret_box FROM admin_mfa_factors"):
                    unseal(key,row["user_id"],row["secret_box"])
                    count += 1
            finally:
                conn.close()
            result = {"chave":"ok","arquivo":str(key_path()),"fatores_verificados":count}
        elif args.cmd=="status":
            result = service.status()
            for entry in result:
                entry["obrigatorio"] = required(entry["role"])
                deadline = entry["locked_until"]
                entry["locked_until"] = datetime.fromtimestamp(deadline,timezone.utc).isoformat() if deadline else None
        else:
            result = service.reset(args.username,args.operador,disable=args.cmd=="desativar-consulta")
        print(json.dumps(result,ensure_ascii=False,indent=2))
    except MensageriaError as exc:
        parser.exit(1,f"Erro: {exc}\n")


if __name__=="__main__":
    main()
