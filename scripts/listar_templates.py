
from conasems.mensageria.templates import Templates
from conasems.mensageria.exceptions import MensageriaError


def main():

    try:

        manager = Templates()
        templates = manager.list()

        print()
        print("=" * 100)
        print("CONASEMS MENSAGERIA - TEMPLATES")
        print("=" * 100)

        print(
            f"{'NOME':40} "
            f"{'STATUS':15} "
            f"{'CATEGORIA':15} "
            f"{'IDIOMA':10}"
        )

        print("-" * 100)

        for template in templates:

            print(
                f"{template.get('name', ''):40} "
                f"{template.get('status', ''):15} "
                f"{template.get('category', ''):15} "
                f"{template.get('language', ''):10}"
            )

        print("-" * 100)
        print(f"Total: {len(templates)}")
        print()

    except MensageriaError as error:

        print(f"Erro: {error}")


if __name__ == "__main__":
    main()

