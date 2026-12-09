
import argparse
import json
import os

from conasems.mensageria.services.campaigns import (
    CampaignService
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
        description="Gerenciamento de campanhas"
    )

    commands = parser.add_subparsers(
        dest="command",
        required=True
    )

    create = commands.add_parser("criar")

    create.add_argument("--nome", required=True)
    create.add_argument("--template", required=True)
    create.add_argument("--descricao")
    create.add_argument("--idioma", default="pt_BR")

    create.add_argument(
        "--operador",
        default=os.environ.get("SUDO_USER")
    )

    listing = commands.add_parser("listar")

    listing.add_argument("--status")
    listing.add_argument("--search")
    listing.add_argument("--limit", type=int, default=100)
    listing.add_argument("--offset", type=int, default=0)

    detail = commands.add_parser("detalhar")
    detail.add_argument("id", type=int)

    update = commands.add_parser("editar")
    update.add_argument("id", type=int)
    update.add_argument("--nome")
    update.add_argument("--descricao")

    cancel = commands.add_parser("cancelar")
    cancel.add_argument("id", type=int)
    cancel.add_argument("--confirmar", action="store_true")

    stats = commands.add_parser("estatisticas")
    stats.add_argument("id", type=int)

    args = parser.parse_args()

    service = CampaignService()

    try:

        if args.command == "criar":

            result = service.create(
                name=args.nome,
                description=args.descricao,
                template_name=args.template,
                language=args.idioma,
                created_by=args.operador
            )

            print_json(result)

        elif args.command == "listar":

            campaigns = service.list(
                status=args.status,
                search=args.search,
                limit=args.limit,
                offset=args.offset
            )

            print()
            print("=" * 120)
            print("CONASEMS MENSAGERIA - CAMPANHAS")
            print("=" * 120)

            print(
                f"{'ID':6} "
                f"{'NOME':40} "
                f"{'TEMPLATE':30} "
                f"{'STATUS':12} "
                f"{'DESTINATARIOS':15}"
            )

            print("-" * 120)

            for campaign in campaigns:

                print(
                    f"{campaign['id']:6} "
                    f"{campaign['name'][:40]:40} "
                    f"{campaign['template_name'][:30]:30} "
                    f"{campaign['status']:12} "
                    f"{campaign['total_recipients']:15}"
                )

            print("-" * 120)
            print("Total exibido:", len(campaigns))

        elif args.command == "detalhar":

            result = service.get(args.id)

            if not result:

                raise MensageriaError(
                    "Campanha nao encontrada."
                )

            print_json(result)

        elif args.command == "editar":

            result = service.update(
                campaign_id=args.id,
                name=args.nome,
                description=args.descricao
            )

            print_json(result)

        elif args.command == "cancelar":

            if not args.confirmar:

                parser.error(
                    "Utilize --confirmar para cancelar."
                )

            print_json(
                service.cancel(args.id)
            )

        elif args.command == "estatisticas":

            print_json(
                service.statistics(args.id)
            )

    except MensageriaError as exc:

        parser.exit(
            1,
            f"Erro: {exc}\n"
        )


if __name__ == "__main__":
    main()

