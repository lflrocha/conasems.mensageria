
import argparse
import json

from conasems.mensageria.exceptions import (
    MensageriaError
)

from conasems.mensageria.services.campaign_status import (
    CampaignStatusService
)


def main():

    parser = argparse.ArgumentParser(
        description=(
            "Sincronizacao dos status "
            "das mensagens com as campanhas"
        )
    )

    parser.add_argument(
        "--campanha",
        type=int,
        help="ID da campanha"
    )

    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Simula sem gravar alteracoes"
    )

    parser.add_argument(
        "--confirmar",
        action="store_true",
        help="Autoriza a gravacao"
    )

    args = parser.parse_args()

    if not args.dry_run and not args.confirmar:

        parser.error(
            "Utilize --dry-run para simular "
            "ou --confirmar para gravar."
        )

    service = CampaignStatusService()

    try:

        result = service.reconcile(
            campaign_id=args.campanha,
            dry_run=args.dry_run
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

