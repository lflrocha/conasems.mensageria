
import argparse

from conasems.mensageria.services.templates import (
    TemplateService
)


def main():

    parser = argparse.ArgumentParser()

    parser.add_argument("--status")
    parser.add_argument("--category")

    args = parser.parse_args()

    service = TemplateService()

    templates = service.list(
        status=args.status,
        category=args.category
    )

    print()
    print("=" * 90)
    print("CONASEMS MENSAGERIA - TEMPLATES LOCAIS")
    print("=" * 90)

    print(
        f"{'NOME':40} "
        f"{'STATUS':15} "
        f"{'CATEGORIA':15} "
        f"{'IDIOMA':10}"
    )

    print("-" * 90)

    for template in templates:

        print(
            f"{template['name']:40} "
            f"{template['status']:15} "
            f"{template['category']:15} "
            f"{template['language']:10}"
        )

    print("-" * 90)
    print("Total:", len(templates))


if __name__ == "__main__":
    main()

