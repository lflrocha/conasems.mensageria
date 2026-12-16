
import argparse
import json

from conasems.mensageria.exceptions import (
    MensageriaError
)

from conasems.mensageria.services.pricing import (
    PricingService
)

from conasems.mensageria.services.financial_reconciliation import (
    FinancialReconciliationService
)


def main():

    parser = argparse.ArgumentParser(
        description="Reconciliacao financeira"
    )

    commands = parser.add_subparsers(
        dest="command",
        required=True
    )

    sync = commands.add_parser(
        "sincronizar-pricing"
    )

    sync.add_argument(
        "--dry-run",
        action="store_true"
    )

    sync.add_argument(
        "--confirmar",
        action="store_true"
    )

    pricing = commands.add_parser("pricing")

    pricing.add_argument(
        "--limit",
        type=int,
        default=100
    )

    pending = commands.add_parser("pendencias")

    pending.add_argument(
        "--campanha",
        type=int
    )

    pending.add_argument(
        "--limit",
        type=int,
        default=100
    )

    confirm = commands.add_parser(
        "confirmar-custo"
    )

    confirm.add_argument(
        "ledger_id",
        type=int
    )

    confirm.add_argument("valor")

    confirm.add_argument(
        "--referencia",
        required=True
    )

    confirm.add_argument(
        "--operador",
        required=True
    )

    confirm.add_argument(
        "--motivo",
        required=True
    )

    confirm.add_argument(
        "--confirmar",
        action="store_true"
    )

    report = commands.add_parser("relatorio")

    report.add_argument("--mes")

    report.add_argument(
        "--campanha",
        type=int
    )

    args = parser.parse_args()

    pricing_service = PricingService()

    financial_service = (
        FinancialReconciliationService()
    )

    try:

        if args.command == "sincronizar-pricing":

            if not args.confirmar and not args.dry_run:

                parser.error(
                    "Utilize --confirmar ou --dry-run."
                )

            result = pricing_service.reconcile(
                dry_run=args.dry_run
            )

        elif args.command == "pricing":

            result = pricing_service.list(
                limit=args.limit
            )

        elif args.command == "pendencias":

            result = financial_service.pending(
                campaign_id=args.campanha,
                limit=args.limit
            )

        elif args.command == "confirmar-custo":

            if not args.confirmar:

                parser.error(
                    "Utilize --confirmar."
                )

            result = financial_service.confirm(
                ledger_id=args.ledger_id,
                amount=args.valor,
                reference=args.referencia,
                operator=args.operador,
                reason=args.motivo
            )

        elif args.command == "relatorio":

            result = financial_service.report(
                month=args.mes,
                campaign_id=args.campanha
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

