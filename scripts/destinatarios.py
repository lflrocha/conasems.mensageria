
import argparse
import json

from conasems.mensageria.services.recipients import (
    RecipientService
)

from conasems.mensageria.exceptions import (
    MensageriaError
)


def print_json(data):

    print(json.dumps(
        data,
        indent=4,
        ensure_ascii=False
    ))


def main():

    parser = argparse.ArgumentParser(
        description="Gerenciamento de destinatarios"
    )

    commands = parser.add_subparsers(
        dest="command",
        required=True
    )

    # Informacoes do template

    template = commands.add_parser("template")
    template.add_argument("campaign_id", type=int)

    # Importacao

    importing = commands.add_parser("importar")

    importing.add_argument("campaign_id", type=int)
    importing.add_argument("filename")

    importing.add_argument(
        "--var",
        action="append",
        default=[],
        help="Valor fixo ou @coluna do CSV"
    )

    importing.add_argument(
        "--dry-run",
        action="store_true"
    )

    # Listagem

    listing = commands.add_parser("listar")

    listing.add_argument("campaign_id", type=int)
    listing.add_argument("--limit", type=int, default=100)
    listing.add_argument("--offset", type=int, default=0)

    listing.add_argument(
        "--elegiveis",
        action="store_true"
    )

    # Pre-visualizacao

    preview = commands.add_parser("preview")

    preview.add_argument("campaign_id", type=int)
    preview.add_argument("recipient_id", type=int)

    # Estatisticas

    stats = commands.add_parser("estatisticas")

    stats.add_argument("campaign_id", type=int)

    # Remocao

    remove = commands.add_parser("remover")

    remove.add_argument("campaign_id", type=int)
    remove.add_argument("recipient_id", type=int)

    remove.add_argument(
        "--confirmar",
        action="store_true"
    )

    args = parser.parse_args()

    service = RecipientService()

    try:

        if args.command == "template":

            print_json(
                service.template_info(
                    args.campaign_id
                )
            )

        elif args.command == "importar":

            result = service.import_csv(
                campaign_id=args.campaign_id,
                filename=args.filename,
                mappings=args.var,
                dry_run=args.dry_run
            )

            print_json(result)

        elif args.command == "listar":

            recipients = service.list(
                campaign_id=args.campaign_id,
                limit=args.limit,
                offset=args.offset,
                only_eligible=args.elegiveis
            )

            print()
            print("=" * 120)
            print("CONASEMS MENSAGERIA - DESTINATARIOS")
            print("=" * 120)

            print(
                f"{'ID':6} "
                f"{'NOME':30} "
                f"{'TELEFONE':18} "
                f"{'STATUS':12} "
                f"{'ELEGIVEL':10} "
                f"{'MOTIVO':25}"
            )

            print("-" * 120)

            for item in recipients:

                eligible = (
                    "SIM" if item["eligible"]
                    else "NAO"
                )

                print(
                    f"{item['id']:6} "
                    f"{(item['name'] or '')[:30]:30} "
                    f"{(item['phone'] or ''):18} "
                    f"{item['status']:12} "
                    f"{eligible:10} "
                    f"{(item['eligibility_reason'] or ''):25}"
                )

            print("-" * 120)
            print("Total exibido:", len(recipients))

        elif args.command == "preview":

            result = service.preview(
                args.campaign_id,
                args.recipient_id
            )

            print()
            print("=" * 65)
            print("CONASEMS MENSAGERIA - PRE-VISUALIZACAO")
            print("=" * 65)

            print("Destinatario:", result["name"])
            print("Telefone:", result["phone"])
            print("Template:", result["template_status"])

            print("-" * 65)
            print()
            print(result["message"])
            print()
            print("=" * 65)

        elif args.command == "estatisticas":

            print_json(
                service.statistics(
                    args.campaign_id
                )
            )

        elif args.command == "remover":

            if not args.confirmar:

                parser.error(
                    "Utilize --confirmar para remover."
                )

            service.remove(
                args.campaign_id,
                args.recipient_id
            )

            print(
                "Destinatario removido da campanha."
            )

    except (MensageriaError, OSError) as exc:

        parser.exit(
            1,
            f"Erro: {exc}\n"
        )


if __name__ == "__main__":
    main()

