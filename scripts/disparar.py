
import os
import json
import time
import argparse

from dotenv import load_dotenv
from conasems.mensageria.services.dispatch_lock import dispatch_lock

from conasems.mensageria.exceptions import (
    MensageriaError
)

from conasems.mensageria.services.dispatch import (
    DispatchService
)





load_dotenv()


def main():

    parser = argparse.ArgumentParser(
        description="Execucao manual de disparos"
    )

    parser.add_argument(
        "campaign_id",
        type=int
    )

    parser.add_argument(
        "--limit",
        type=int,
        default=1
    )

    parser.add_argument(
        "--confirmar",
        action="store_true"
    )

    args = parser.parse_args()

    if not args.confirmar:

        parser.error(
            "Utilize --confirmar para autorizar o envio."
        )

    if not 1 <= args.limit <= 10:

        parser.error(
            "Nesta versao de teste, "
            "o limite deve estar entre 1 e 10."
        )

    enabled = os.environ.get(
        "MENSAGERIA_DISPATCHER_ENABLED",
        "false"
    ).strip().lower()

    if enabled != "true":

        parser.exit(
            1,
            "Dispatcher desabilitado no .env.\n"
        )

    rate = float(
        os.environ.get(
            "MENSAGERIA_DISPATCHER_RATE",
            "1"
        )
    )

    if not 0 < rate <= 1:

        parser.error(
            "Nesta versao, utilize uma velocidade "
            "entre 0 e 1 mensagem por segundo."
        )

    service = DispatchService()

    processed = 0

    try:

        for index in range(args.limit):

            result = service.dispatch_one(
                args.campaign_id
            )

            if result is None:

                print(
                    "Nenhum destinatario "
                    "disponivel para disparo."
                )

                break

            if result["status"] == "quota_wait":
                print(json.dumps(result, indent=4, ensure_ascii=False))
                break

            processed += 1

            print(json.dumps(
                result,
                indent=4,
                ensure_ascii=False
            ))


            if (
                result["status"] in (
                    "uncertain",
                    "financial_block"
                )
                or result.get("identity_conflict")
            ):

                print(
                    "Execucao interrompida "
                    "para analise administrativa."
                )

                break

            if index + 1 < args.limit:

                time.sleep(1 / rate)

    except MensageriaError as exc:

        parser.exit(
            1,
            f"Erro: {exc}\n"
        )

    print()
    print("Destinatarios processados:", processed)


if __name__ == "__main__":

    try:

        with dispatch_lock():

            main()

    except MensageriaError as exc:

        raise SystemExit(
            f"Erro: {exc}"
        )


