
import argparse
import json

from conasems.mensageria.exceptions import (
    MensageriaError
)

from conasems.mensageria.services.recovery import (
    RecoveryService
)


def main():

    parser = argparse.ArgumentParser(
        description="Recuperacao segura de disparos"
    )

    commands = parser.add_subparsers(
        dest="command",
        required=True
    )

    commands.add_parser("listar")

    recover = commands.add_parser("recuperar")

    recover.add_argument(
        "--operador",
        required=True
    )

    recover.add_argument(
        "--dry-run",
        action="store_true"
    )

    recover.add_argument(
        "--confirmar",
        action="store_true"
    )

    resolve = commands.add_parser("resolver")

    resolve.add_argument(
        "recipient_id",
        type=int
    )

    actions = resolve.add_mutually_exclusive_group(
        required=True
    )

    actions.add_argument(
        "--mensagem",
        type=int
    )

    actions.add_argument(
        "--encerrar",
        action="store_true"
    )

    resolve.add_argument(
        "--operador",
        required=True
    )

    resolve.add_argument(
        "--motivo",
        required=True
    )

    resolve.add_argument(
        "--confirmar",
        action="store_true"
    )

    history = commands.add_parser("historico")

    history.add_argument(
        "--campanha",
        type=int
    )

    history.add_argument(
        "--limit",
        type=int,
        default=100
    )

    args = parser.parse_args()

    service = RecoveryService()

    try:

        if args.command == "listar":

            result = service.inspect()

        elif args.command == "recuperar":

            if not args.dry_run and not args.confirmar:

                parser.error(
                    "Utilize --dry-run ou --confirmar."
                )

            result = service.recover(
                operator=args.operador,
                dry_run=args.dry_run
            )

        elif args.command == "resolver":

            if not args.confirmar:

                parser.error(
                    "Utilize --confirmar."
                )

            result = service.resolve(
                recipient_id=args.recipient_id,
                operator=args.operador,
                reason=args.motivo,
                message_id=args.mensagem,
                close=args.encerrar
            )

        elif args.command == "historico":

            result = service.history(
                campaign_id=args.campanha,
                limit=args.limit
            )

        print(json.dumps(
            result,
            indent=4,
            ensure_ascii=False
        ))

    except MensageriaError as exc:

        parser.exit(
            1,
            f"Erro: {exc}\n"
        )


if __name__ == "__main__":
    main()

