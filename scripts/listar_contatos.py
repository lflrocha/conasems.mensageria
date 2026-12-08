
import argparse

from conasems.mensageria.services.contacts import (
    ContactService
)


def main():

    parser = argparse.ArgumentParser()

    parser.add_argument("--search")
    parser.add_argument("--limit", type=int, default=100)
    parser.add_argument("--offset", type=int, default=0)

    group = parser.add_mutually_exclusive_group()

    group.add_argument(
        "--opt-in",
        action="store_true"
    )

    group.add_argument(
        "--sem-opt-in",
        action="store_true"
    )

    args = parser.parse_args()

    opt_in = None

    if args.opt_in:
        opt_in = True

    elif args.sem_opt_in:
        opt_in = False

    service = ContactService()

    contacts = service.list(
        search=args.search,
        opt_in=opt_in,
        limit=max(1, args.limit),
        offset=max(0, args.offset)
    )

    print()
    print("=" * 115)
    print("CONASEMS MENSAGERIA - CONTATOS")
    print("=" * 115)

    print(
        f"{'ID':6} "
        f"{'NOME':35} "
        f"{'TELEFONE':18} "
        f"{'WHATSAPP ID':18} "
        f"{'OPT-IN':10}"
    )

    print("-" * 115)

    for contact in contacts:

        consent = (
            "SIM" if contact["opt_in"]
            else "NAO"
        )

        print(
            f"{contact['id']:6} "
            f"{(contact['name'] or '')[:35]:35} "
            f"{(contact['phone'] or ''):18} "
            f"{contact['wa_id']:18} "
            f"{consent:10}"
        )

    print("-" * 115)
    print(f"Total exibido: {len(contacts)}")


if __name__ == "__main__":
    main()

