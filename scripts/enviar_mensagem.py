
import json
import argparse

from conasems.mensageria.services.sender import Sender
from conasems.mensageria.exceptions import MensageriaError


def main():

    parser = argparse.ArgumentParser(
        description="Conasems Mensageria - Envio de mensagens"
    )

    parser.add_argument(
        "phone",
        help="Telefone com código do país e DDD"
    )

    parser.add_argument(
        "message",
        help="Conteúdo da mensagem"
    )

    args = parser.parse_args()

    try:

        sender = Sender()

        response = sender.send_text(
            phone=args.phone,
            message=args.message
        )

        print("\nMensagem aceita pela Meta:\n")

        print(json.dumps(
            response,
            indent=4,
            ensure_ascii=False
        ))

    except MensageriaError as error:

        parser.exit(1, f"Erro: {error}\n")


if __name__ == "__main__":
    main()

