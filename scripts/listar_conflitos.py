
import argparse

from conasems.mensageria.services.conflicts import (
    ConflictService
)


def main():

    parser = argparse.ArgumentParser()

    parser.add_argument(
        "--status",
        choices=[
            "pending",
            "resolved",
            "ignored"
        ]
    )

    parser.add_argument(
        "--limit",
        type=int,
        default=100
    )

    args = parser.parse_args()

    conflicts = ConflictService().list(
        status=args.status,
        limit=args.limit
    )

    print()
    print("=" * 120)
    print("CONASEMS MENSAGERIA - CONFLITOS DE IDENTIDADE")
    print("=" * 120)

    print(
        f"{'ID':6} "
        f"{'TELEFONE':18} "
        f"{'WHATSAPP ID':18} "
        f"{'CONTATO TEL':12} "
        f"{'CONTATO WA':12} "
        f"{'STATUS':12}"
    )

    print("-" * 120)

    for conflict in conflicts:

        print(
            f"{conflict['id']:6} "
            f"{conflict['phone']:18} "
            f"{conflict['wa_id']:18} "
            f"{conflict['phone_contact_id']:12} "
            f"{conflict['wa_contact_id']:12} "
            f"{conflict['status']:12}"
        )

    print("-" * 120)
    print("Total exibido:", len(conflicts))


if __name__ == "__main__":
    main()

