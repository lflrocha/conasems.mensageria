
# Entrada padronizada: instala as proteções antes de importar a aplicação.
if __name__ == "__main__":
    from suporte_testes import executar_arquivo
    raise SystemExit(executar_arquivo(__file__))


import os
import tempfile

from datetime import (
    datetime,
    timezone,
    timedelta
)

from conasems.mensageria.storage import (
    get_connection
)

from conasems.mensageria.services.dispatch_lock import (
    dispatch_lock
)

from conasems.mensageria.services.continuous_dispatch import (
    ContinuousDispatchService,
    DispatchSafetyError
)

from conasems.mensageria.dispatcher import (
    Dispatcher,
    DispatcherConfig
)


class FakeDispatch:

    def __init__(self):

        self.calls = []
        self.result_status = "accepted"

    def dispatch_one(self, campaign_id):

        self.calls.append(campaign_id)

        return {
            "campaign_id": campaign_id,
            "recipient_id": 1,
            "status": self.result_status
        }


def timestamp(minutes=0):

    return (
        datetime.now(timezone.utc)
        + timedelta(minutes=minutes)
    ).isoformat()


def create_database():

    conn = get_connection()

    try:

        conn.executescript("""

            CREATE TABLE campaigns (
                id INTEGER PRIMARY KEY,
                name TEXT,
                status TEXT,
                scheduled_at TEXT
            );

            CREATE TABLE campaign_recipients (
                id INTEGER PRIMARY KEY,
                campaign_id INTEGER,
                status TEXT,
                attempts INTEGER,
                message_id INTEGER,
                next_attempt_at TEXT
            );

        """)

        campaigns = [

            (1, "Agendada", "scheduled", timestamp(-30)),

            (2, "Em andamento", "running", timestamp(-10)),

            (3, "Futura", "scheduled", timestamp(60)),

            (4, "Pausada", "paused", timestamp(-60)),

            (5, "Concluida", "completed", timestamp(-60)),

            (6, "Cancelada", "cancelled", timestamp(-60)),

            (7, "Agendada depois", "scheduled", timestamp(-5))

        ]

        conn.executemany("""
            INSERT INTO campaigns
            VALUES (?, ?, ?, ?)
        """, campaigns)

        recipients = [

            (1, 1, "queued", 0, None, timestamp(-1)),

            (2, 2, "queued", 0, None, timestamp(-1)),

            (3, 3, "queued", 0, None, timestamp(-1)),

            (4, 4, "queued", 0, None, timestamp(-1)),

            (5, 5, "delivered", 1, 10, timestamp(-1)),

            (6, 6, "cancelled", 0, None, timestamp(-1)),

            (7, 7, "queued", 0, None, timestamp(-1))

        ]

        conn.executemany("""
            INSERT INTO campaign_recipients
            VALUES (?, ?, ?, ?, ?, ?)
        """, recipients)

        conn.commit()

    finally:

        conn.close()


def update(sql, parameters=()):

    conn = get_connection()

    try:

        conn.execute(sql, parameters)
        conn.commit()

    finally:

        conn.close()


def main():

    with tempfile.TemporaryDirectory() as directory:

        test_db = os.path.join(
            directory,
            "dispatcher-test.db"
        )

        os.environ[
            "MENSAGERIA_DB_PATH"
        ] = test_db

        os.environ[
            "MENSAGERIA_DISPATCHER_ENABLED"
        ] = "false"

        conn = get_connection()

        try:

            actual_db = conn.execute(
                "PRAGMA database_list"
            ).fetchone()[2]

            if (
                os.path.realpath(actual_db)
                != os.path.realpath(test_db)
            ):

                raise RuntimeError(
                    "Banco temporario nao selecionado."
                )

        finally:

            conn.close()

        create_database()

        fake = FakeDispatch()

        service = ContinuousDispatchService(
            dispatch=fake
        )

        print("\nTESTE 1: PRIORIDADE DE CAMPANHA ATIVA")

        result = service.process_one()

        assert result["campaign_id"] == 2
        assert fake.calls == [2]

        print(result)

        print("\nTESTE 2: ORDEM DE AGENDAMENTO")

        update("""
            UPDATE campaigns
            SET status = 'completed'
            WHERE id = 2
        """)

        result = service.process_one()

        assert result["campaign_id"] == 1

        print(result)

        print("\nTESTE 3: CAMPANHA PAUSADA")

        update("""
            UPDATE campaigns
            SET status = 'paused'
            WHERE id = 1
        """)

        result = service.process_one()

        assert result["campaign_id"] == 7

        print(result)

        print("\nTESTE 4: AGENDAMENTO FUTURO")

        update("""
            UPDATE campaigns
            SET status = 'completed'
            WHERE id = 7
        """)

        result = service.process_one()

        assert result["status"] == "idle"

        print(result)

        print("\nTESTE 5: LOCK OCUPADO")

        calls_before = len(fake.calls)

        with dispatch_lock():

            result = service.process_one()

            assert result["status"] == "busy"

        assert len(fake.calls) == calls_before

        print(result)

        print("\nTESTE 6: TENTATIVA INTERROMPIDA")

        update("""
            UPDATE campaign_recipients
            SET status = 'processing',
                attempts = 1
            WHERE id = 1
        """)

        try:

            service.process_one()

        except DispatchSafetyError as exc:

            print("Bloqueio correto:", exc)

        else:

            raise AssertionError(
                "Tentativa interrompida nao bloqueada."
            )

        assert len(fake.calls) == calls_before

        print("\nTESTE 7: RESULTADO INCERTO PAUSADO")

        update("""
            UPDATE campaign_recipients
            SET status = 'uncertain'
            WHERE id = 1
        """)

        result = service.process_one()

        assert result["status"] == "idle"

        print(result)

        print("\nTESTE 8: RESULTADO INCERTO ATIVO")

        update("""
            UPDATE campaigns
            SET status = 'running'
            WHERE id = 1
        """)

        try:

            service.process_one()

        except DispatchSafetyError as exc:

            print("Bloqueio correto:", exc)

        else:

            raise AssertionError(
                "Campanha insegura nao bloqueada."
            )

        update("""
            UPDATE campaigns
            SET status = 'paused'
            WHERE id = 1
        """)

        print("\nTESTE 9: DISPATCHER DESABILITADO")

        config = DispatcherConfig()

        dispatcher = Dispatcher(
            config=config,
            service=service
        )

        assert dispatcher.run() == 0

        assert len(fake.calls) == calls_before

        print("\nTESTE 10: BLOQUEIO DE NOVA TENTATIVA")

        update("""
            UPDATE campaigns
            SET status = 'scheduled'
            WHERE id = 7
        """)

        update("""
            UPDATE campaign_recipients
            SET attempts = 1
            WHERE id = 7
        """)

        result = service.process_one()

        assert result["status"] == "idle"

        print(result)

        print("\nTESTE 11: STATUS OPERACIONAL")

        status = service.status()

        assert status["safe"] is True
        assert status["next_campaign"] is None

        print(status)

        print("\nTESTE 12: DESLIGAMENTO CONTROLADO")

        config.enabled = True

        dispatcher = Dispatcher(
            config=config,
            service=service
        )

        dispatcher.stop()

        assert dispatcher.run() == 0

        assert len(fake.calls) == calls_before

        print("\nTESTE 13: BLOQUEIO FINANCEIRO")

        update("""
            UPDATE campaign_recipients
            SET attempts = 0
            WHERE id = 7
        """)

        fake.result_status = "financial_block"

        result = service.process_one()

        assert result["status"] == "financial_block"

        print(result)

        print(
            "\nTODOS OS TESTES CONCLUIDOS COM SUCESSO."
        )


import unittest


class FluxoIntegradoTests(unittest.TestCase):
    def test_fluxo_integrado(self):
        main()
