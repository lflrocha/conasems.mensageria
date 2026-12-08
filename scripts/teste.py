
import json

from conasems.mensageria.whatsapp import WhatsApp
from conasems.mensageria.exceptions import WhatsAppAPIError


def main():

    api = WhatsApp()

    try:

        info = api.get_phone_info()

        print(
            json.dumps(
                info,
                indent=4,
                ensure_ascii=False
            )
        )

        response = api.send_text(
            phone="5561996668618",
            message=(
                "Olá! Esta mensagem foi enviada "
                "pelo pacote conasems.mensageria."
            )
        )

        print(
            json.dumps(
                response,
                indent=4,
                ensure_ascii=False
            )
        )

    except WhatsAppAPIError as error:

        print(f"HTTP: {error.status_code}")
        print(f"Código: {error.code}")
        print(f"Subcódigo: {error.subcode}")
        print(f"Mensagem: {error.message}")
        print(f"Trace ID: {error.trace_id}")


if __name__ == "__main__":
    main()

