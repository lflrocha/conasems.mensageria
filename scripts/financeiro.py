
import argparse
import json

from conasems.mensageria.exceptions import (
    MensageriaError
)

from conasems.mensageria.services.finance import (
    FinanceService
)


def main():

    parser = argparse.ArgumentParser(
        description="Controle financeiro da mensageria"
    )

    commands = parser.add_subparsers(
        dest="command",
        required=True
    )

    # Cadastro de tarifas

    rate = commands.add_parser("cadastrar-tarifa")

    rate.add_argument(
        "categoria",
        choices=[
            "UTILITY",
            "MARKETING",
            "AUTHENTICATION"
        ]
    )

    rate.add_argument("valor")

    rate.add_argument(
        "--vigencia",
        required=True
    )

    rate.add_argument(
        "--fonte",
        required=True
    )

    rate.add_argument(
        "--operador",
        required=True
    )

    rate.add_argument(
        "--confirmar",
        action="store_true"
    )

    commands.add_parser("tarifas")

    # Orcamento mensal

    monthly = commands.add_parser(
        "orcamento-mensal"
    )

    monthly.add_argument("mes")
    monthly.add_argument("valor")

    # Orcamento por campanha

    campaign = commands.add_parser(
        "orcamento-campanha"
    )

    campaign.add_argument(
        "campaign_id",
        type=int
    )

    campaign.add_argument("valor")

    for operation in (monthly, campaign):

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

    commands.add_parser("orcamentos")

    # Estimativa financeira

    estimate = commands.add_parser("estimar")

    estimate.add_argument(
        "campaign_id",
        type=int
    )

    estimate.add_argument("--data")

    # Auditoria

    history = commands.add_parser("historico")

    history.add_argument(
        "--limit",
        type=int,
        default=100
    )

    args = parser.parse_args()

    service = FinanceService()

    try:

        if args.command in (
            "cadastrar-tarifa",
            "orcamento-mensal",
            "orcamento-campanha"
        ):

            if not args.confirmar:

                parser.error(
                    "Utilize --confirmar."
                )

        if args.command == "cadastrar-tarifa":

            result = service.create_rate(
                category=args.categoria,
                amount=args.valor,
                effective_from=args.vigencia,
                source=args.fonte,
                operator=args.operador
            )

        elif args.command == "tarifas":

            result = service.list_rates()

        elif args.command == "orcamento-mensal":

            result = service.set_monthly_budget(
                month=args.mes,
                amount=args.valor,
                operator=args.operador,
                reason=args.motivo
            )

        elif args.command == "orcamento-campanha":

            result = service.set_campaign_budget(
                campaign_id=args.campaign_id,
                amount=args.valor,
                operator=args.operador,
                reason=args.motivo
            )

        elif args.command == "orcamentos":

            result = service.list_budgets()

        elif args.command == "estimar":

            result = service.estimate(
                campaign_id=args.campaign_id,
                reference_date=args.data
            )

        elif args.command == "historico":

            result = service.history(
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

