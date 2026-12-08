
import argparse

from conasems.mensageria.services.contacts import (
    ContactService
)

from conasems.mensageria.exceptions import (
    MensageriaError
)


def main():

    parser = argparse.ArgumentParser()

    parser.add_argument("phone")

    parser.add_argument(
        "action",
        choices=["opt-in", "opt-out"]
    )

    parser.add_argument(
        "--source",
        required=True
    )

    parser.add_argument(
        "--evidence"
    )

    args = parser.parse_args()

    service = ContactService()

    try:

        result = service.set_consent(
            phone=args.phone,
            authorized=args.action == "opt-in",
            source=args.source,
            evidence=args.evidence
        )

        print("Telefone:", result["phone"])
        print("Acao:", result["action"])
        print("Autorizado:", result["authorized"])

    except MensageriaError as exc:

        parser.exit(1, f"Erro: {exc}\n")


if __name__ == "__main__":
    main()

