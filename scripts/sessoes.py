"""Manutenção local de sessões administrativas."""
import argparse
import json
import os

from conasems.mensageria.services.admin_users import AdminUserService
from conasems.mensageria.services.admin_sessions import SessionService
from conasems.mensageria.exceptions import MensageriaError


def main():
    p=argparse.ArgumentParser(description=__doc__)
    sub=p.add_subparsers(dest="cmd",required=True)
    revoke=sub.add_parser("revogar")
    revoke.add_argument("username")
    revoke.add_argument("--operador",required=True)
    revoke.add_argument("--confirmar",action="store_true",required=True)
    cleanup=sub.add_parser("limpar")
    cleanup.add_argument("--confirmar",action="store_true",required=True)
    a=p.parse_args()
    try:
        idle=min(int(os.getenv("MENSAGERIA_ADMIN_SESSION_MINUTES","60")),60)
        absolute=int(os.getenv("MENSAGERIA_ADMIN_ABSOLUTE_SESSION_MINUTES","480"))
        service=SessionService(AdminUserService.audit,idle_minutes=idle,absolute_minutes=absolute)
        if a.cmd=="revogar":
            result={"sessoes_revogadas":service.terminal_revoke(a.username,a.operador)}
        else:
            result={"registros_expirados_ou_invalidos_removidos":service.cleanup()}
        print(json.dumps(result,ensure_ascii=False))
    except (ValueError,MensageriaError) as exc:
        p.exit(1,f"Erro: {exc}\n")


if __name__=="__main__":
    main()
