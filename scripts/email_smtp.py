#!/usr/bin/env python3
"""Configuração e homologação SMTP, independentes do banco e do dispatcher."""
import argparse
import getpass
import json
import sys
import warnings

from conasems.mensageria.services.smtp_service import EmailError, SMTPConfig, SMTPService, store_password


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("status", help="Valida configuração local, sem rede.")
    sub.add_parser("configurar-senha", help="Cria credencial privada, sem exibi-la.")
    sub.add_parser("verificar", help="Autentica no SMTP, sem enviar mensagens.")
    send = sub.add_parser("enviar-teste", help="Envia somente um e-mail sintético.")
    send.add_argument("--destinatario", required=True)
    send.add_argument("--confirmar", action="store_true")
    args = parser.parse_args()
    try:
        if args.command == "configurar-senha":
            cfg = SMTPConfig.from_env()
            cfg.validate()
            if not sys.stdin.isatty():
                raise EmailError("credencial", "Execute em um terminal interativo.")
            try:
                with warnings.catch_warnings():
                    warnings.simplefilter("error", getpass.GetPassWarning)
                    password = getpass.getpass("Senha da caixa SMTP: ")
                    repeat = getpass.getpass("Repita a senha SMTP: ")
            except getpass.GetPassWarning:
                raise EmailError("credencial", "Não foi possível ocultar a senha no terminal.") from None
            if password != repeat:
                raise EmailError("credencial", "As senhas não conferem.")
            store_password(cfg.password_file, password)
            result = {"credencial_criada": True, "modo": "600"}
        elif args.command == "enviar-teste":
            if not args.confirmar:
                print(json.dumps({"modo": "simulacao", "mensagem_enviada": False}))
                return 0
            result = SMTPService().send(args.destinatario, "Conasems Mensageria — teste SMTP",
                                        "Teste de envio de e-mail da Conasems Mensageria.\n"
                                        "Nenhuma campanha ou dado de contato foi utilizado.")
        elif args.command == "verificar":
            result = SMTPService().verify()
        else:
            result = SMTPService().status()
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    except EmailError as exc:
        print(json.dumps({"erro": exc.code, "mensagem": str(exc), "incerto": exc.uncertain},
                         ensure_ascii=False), file=sys.stderr)
        return 2
    except (KeyboardInterrupt, EOFError):
        print("Operação interrompida.", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
