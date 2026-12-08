
import os
import time
import signal
import logging

from dotenv import load_dotenv

from .database import initialize
from .services.events import process_pending

load_dotenv()


INTERVAL = max(
    1,
    int(os.getenv("MENSAGERIA_WORKER_INTERVAL", "2"))
)

BATCH_SIZE = max(
    1,
    int(os.getenv("MENSAGERIA_WORKER_BATCH_SIZE", "100"))
)


logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(message)s"
)

logger = logging.getLogger(__name__)

running = True


def stop_worker(signum, frame):

    global running

    logger.info("Solicitação de encerramento recebida.")

    running = False


def main():

    signal.signal(signal.SIGTERM, stop_worker)
    signal.signal(signal.SIGINT, stop_worker)

    initialize()

    logger.info(
        "Worker iniciado. Intervalo=%ss, lote=%s",
        INTERVAL,
        BATCH_SIZE
    )

    while running:

        try:

            result = process_pending(
                limit=BATCH_SIZE
            )

            processed = result["processed"]
            failed = result["failed"]

            if processed or failed:

                logger.info(
                    "Processados: %s | Falhas: %s",
                    processed,
                    failed
                )

            if processed + failed >= BATCH_SIZE:
                continue

            time.sleep(INTERVAL)

        except Exception:

            logger.exception(
                "Erro durante o processamento."
            )

            time.sleep(5)

    logger.info("Worker encerrado.")


if __name__ == "__main__":
    main()

