
import argparse
import json

from conasems.mensageria.exceptions import (
    MensageriaError
)

from conasems.mensageria.services.campaign_validation import (
    CampaignValidationService
)


def main():

    parser = argparse.ArgumentParser(
        description="Validacao de campanhas"
    )

    commands = parser.add_subparsers(
        dest="command",
        required=True
    )

    validate = commands.add_parser("validar")

    validate.add_argument(
        "campaign_id",
        type=int
    )

    prepare = commands.add_parser("preparar")

    prepare.add_argument(
        "campaign_id",
        type=int
    )

    prepare.add_argument(
        "--confirmar",
        action="store_true"
    )

    prepare.add_argument(
        "--permitir-parcial",
        action="store_true"
    )

    reopen = commands.add_parser("reabrir")

    reopen.add_argument(
        "campaign_id",
        type=int
    )

    reopen.add_argument(
        "--confirmar",
        action="store_true"
    )

    args = parser.parse_args()

    service = CampaignValidationService()

    try:

        if args.command == "validar":

            result = service.validate(
                args.campaign_id
            )

        elif args.command == "preparar":

            if not args.confirmar:

                parser.error(
                    "Utilize --confirmar."
                )

            result = service.prepare(
                campaign_id=args.campaign_id,
                allow_partial=args.permitir_parcial
            )

        elif args.command == "reabrir":

            if not args.confirmar:

                parser.error(
                    "Utilize --confirmar."
                )

            result = service.reopen(
                args.campaign_id
            )

        print(json.dumps(
            result,
            indent=4,
            ensure_ascii=False
        ))

        if (
            args.command == "validar"
            and not result["valid"]
        ):

            raise SystemExit(1)

    except MensageriaError as exc:

        parser.exit(
            1,
            f"Erro: {exc}\n"
        )


if __name__ == "__main__":
    main()

