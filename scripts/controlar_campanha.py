
import argparse
import json

from conasems.mensageria.exceptions import (
    MensageriaError
)

from conasems.mensageria.services.campaign_control import (
    CampaignControlService
)


def main():

    parser = argparse.ArgumentParser(
        description="Controle operacional de campanhas"
    )

    commands = parser.add_subparsers(
        dest="command",
        required=True
    )

    actions = {
        "pausar": "pause",
        "retomar": "resume",
        "cancelar": "cancel",
        "finalizar": "finish"
    }

    for command in actions:

        operation = commands.add_parser(command)

        operation.add_argument(
            "campaign_id",
            type=int
        )

        operation.add_argument(
            "--operador",
            required=True
        )

        operation.add_argument(
            "--motivo",
            required=True
        )

        operation.add_argument(
            "--confirmar",
            action="store_true"
        )

        if command == "retomar":

            operation.add_argument(
                "--ignorar-inelegiveis",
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

    service = CampaignControlService()

    try:

        if args.command == "historico":

            result = service.history(
                campaign_id=args.campanha,
                limit=args.limit
            )

        else:

            if not args.confirmar:

                parser.error(
                    "Utilize --confirmar."
                )

            result = service.execute(
                campaign_id=args.campaign_id,
                action=actions[args.command],
                operator=args.operador,
                reason=args.motivo,
                allow_skip=getattr(
                    args,
                    "ignorar_inelegiveis",
                    False
                )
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

