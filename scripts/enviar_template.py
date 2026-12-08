
import json
import argparse

from conasems.mensageria.services.sender import Sender
from conasems.mensageria.exceptions import MensageriaError


def main():

    parser = argparse.ArgumentParser(
        description="Conasems Mensageria - Envio de templates"
    )

    parser.add_argument("phone")
    parser.add_argument("template")
    parser.add_argument("parameters", nargs="*")

    parser.add_argument(
        "--language",
        default="pt_BR"
    )

    args = parser.parse_args()

    try:

        sender = Sender()

        response = sender.send_template(
            phone=args.phone,
            template_name=args.template,
            parameters=args.parameters,
            language=args.language
        )

        print(json.dumps(
            response,
            indent=4,
            ensure_ascii=False
        ))

    except MensageriaError as error:

        parser.exit(1, f"Erro: {error}\n")


if __name__ == "__main__":
    main()

