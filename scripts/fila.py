
import argparse
import json

from conasems.mensageria.exceptions import (
    MensageriaError
)

from conasems.mensageria.services.queue import (
    QueueService
)


def print_json(data):

    print(json.dumps(
        data,
        indent=4,
        ensure_ascii=False
    ))


def main():

    parser = argparse.ArgumentParser(
        description="Gerenciamento da fila de disparos"
    )

    commands = parser.add_subparsers(
        dest="command",
        required=True
    )

    enqueue = commands.add_parser("enfileirar")

    enqueue.add_argument(
        "campaign_id",
        type=int
    )

    enqueue.add_argument(
        "--agendar",
        help="Data ISO 8601 com fuso horario"
    )

    enqueue.add_argument(
        "--max-destinatarios",
        type=int,
        required=True
    )

    enqueue.add_argument(
        "--confirmar",
        action="store_true"
    )

    listing = commands.add_parser("listar")

    listing.add_argument(
        "--campanha",
        type=int
    )

    listing.add_argument("--status")

    listing.add_argument(
        "--limit",
        type=int,
        default=100
    )

    commands.add_parser("estatisticas")

    dequeue = commands.add_parser("retirar")

    dequeue.add_argument(
        "campaign_id",
        type=int
    )

    dequeue.add_argument(
        "--confirmar",
        action="store_true"
    )

    args = parser.parse_args()

    service = QueueService()

    try:

        if args.command == "enfileirar":

            if not args.confirmar:

                parser.error(
                    "Utilize --confirmar."
                )

            if args.max_destinatarios < 1:

                parser.error(
                    "Limite de destinatarios invalido."
                )

            print_json(
                service.enqueue(
                    campaign_id=args.campaign_id,
                    scheduled_at=args.agendar,
                    max_recipients=args.max_destinatarios
                )
            )

        elif args.command == "listar":

            items = service.list(
                campaign_id=args.campanha,
                status=args.status,
                limit=args.limit
            )

            print()
            print("=" * 110)
            print("CONASEMS MENSAGERIA - FILA DE DISPAROS")
            print("=" * 110)

            print(
                f"{'ID':6} "
                f"{'CAMPANHA':10} "
                f"{'TELEFONE':18} "
                f"{'STATUS':12} "
                f"{'TENTATIVAS':10} "
                f"{'AGENDAMENTO':26}"
            )

            print("-" * 110)

            for item in items:

                print(
                    f"{item['id']:6} "
                    f"{item['campaign_id']:10} "
                    f"{(item['phone'] or ''):18} "
                    f"{item['status']:12} "
                    f"{item['attempts']:10} "
                    f"{(item['next_attempt_at'] or '')[:26]:26}"
                )

            print("-" * 110)
            print("Total exibido:", len(items))

        elif args.command == "estatisticas":

            print_json(
                service.statistics()
            )

        elif args.command == "retirar":

            if not args.confirmar:

                parser.error(
                    "Utilize --confirmar."
                )

            print_json(
                service.dequeue(
                    args.campaign_id
                )
            )

    except MensageriaError as exc:

        parser.exit(
            1,
            f"Erro: {exc}\n"
        )


if __name__ == "__main__":
    main()

