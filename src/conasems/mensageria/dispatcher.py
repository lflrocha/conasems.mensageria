
import os
import math
import signal
import logging
import threading

from dotenv import load_dotenv

from .exceptions import MensageriaError

from .services.continuous_dispatch import (
    ContinuousDispatchService,
    DispatchSafetyError
)


logger = logging.getLogger(
    "conasems.mensageria.dispatcher"
)


class DispatcherConfig:

    def __init__(self):

        load_dotenv()

        self.enabled = (
            os.getenv(
                "MENSAGERIA_DISPATCHER_ENABLED",
                "false"
            ).strip().lower() == "true"
        )

        try:

            self.interval = float(
                os.getenv(
                    "MENSAGERIA_DISPATCHER_INTERVAL",
                    "2"
                )
            )

            self.rate = float(
                os.getenv(
                    "MENSAGERIA_DISPATCHER_RATE",
                    "1"
                )
            )

        except ValueError as exc:

            raise MensageriaError(
                "Configuracao invalida do dispatcher."
            ) from exc

        if (
            not math.isfinite(self.interval)
            or self.interval < 0.5
            or self.interval > 300
        ):

            raise MensageriaError(
                "Intervalo deve estar entre "
                "0.5 e 300 segundos."
            )

        if (
            not math.isfinite(self.rate)
            or self.rate <= 0
            or self.rate > 1
        ):

            raise MensageriaError(
                "Nesta fase, a velocidade deve estar "
                "entre zero e uma mensagem por segundo."
            )

        self.send_interval = 1 / self.rate


class Dispatcher:

    def __init__(
        self,
        config=None,
        service=None
    ):

        self.config = (
            config
            if config is not None
            else DispatcherConfig()
        )

        self.service = service

        self.stop_event = threading.Event()

    def stop(self, signum=None, frame=None):

        self.stop_event.set()

    def run(self):

        if not self.config.enabled:

            logger.warning(
                "Dispatcher desabilitado por configuracao."
            )

            return 0

        if self.service is None:

            self.service = ContinuousDispatchService()

        logger.info(
            "Dispatcher iniciado. "
            "Intervalo: %.2fs. "
            "Velocidade maxima: %.2f msg/s.",
            self.config.interval,
            self.config.rate
        )

        previous_state = None

        while not self.stop_event.is_set():

            try:

                result = self.service.process_one()

                status = result.get("status")

                if status == "idle":

                    if previous_state != "idle":

                        logger.info(
                            "Aguardando campanhas elegiveis."
                        )

                    wait_time = self.config.interval

                elif status == "busy":

                    if previous_state != "busy":

                        logger.info(
                            "Aguardando liberacao do lock."
                        )

                    wait_time = self.config.interval

                elif status == "financial_block":

                    logger.warning(
                        "Campanha %s pausada "
                        "por bloqueio financeiro.",
                        result.get("campaign_id")
                    )

                    wait_time = self.config.send_interval

                elif status == "uncertain":

                    logger.warning(
                        "Resultado incerto. "
                        "Campanha: %s. Destinatario: %s.",
                        result.get("campaign_id"),
                        result.get("recipient_id")
                    )

                    wait_time = self.config.send_interval

                elif status in (
                    "accepted",
                    "sent",
                    "delivered",
                    "read",
                    "failed",
                    "skipped"
                ):

                    logger.info(
                        "Campanha: %s. "
                        "Destinatario: %s. "
                        "Status: %s.",
                        result.get("campaign_id"),
                        result.get("recipient_id"),
                        status
                    )

                    wait_time = self.config.send_interval

                else:

                    raise DispatchSafetyError(
                        "Resultado inesperado do dispatcher."
                    )

                previous_state = status

                self.stop_event.wait(wait_time)

            except DispatchSafetyError as exc:

                logger.error(
                    "Dispatcher interrompido "
                    "por seguranca: %s",
                    exc
                )

                return 2

            except Exception as exc:

                logger.error(
                    "Falha inesperada no dispatcher: %s. "
                    "Verificacao administrativa necessaria.",
                    type(exc).__name__
                )

                return 1

        logger.info(
            "Dispatcher encerrado normalmente."
        )

        return 0


def main():

    logging.basicConfig(
        level=logging.INFO,
        format=(
            "%(asctime)s "
            "%(levelname)s "
            "%(name)s "
            "%(message)s"
        )
    )

    try:

        dispatcher = Dispatcher()

    except MensageriaError as exc:

        logger.error(str(exc))

        return 1

    signal.signal(
        signal.SIGTERM,
        dispatcher.stop
    )

    signal.signal(
        signal.SIGINT,
        dispatcher.stop
    )

    return dispatcher.run()


if __name__ == "__main__":

    raise SystemExit(main())

