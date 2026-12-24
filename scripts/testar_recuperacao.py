
# Entrada padronizada: instala as proteções antes de importar a aplicação.
if __name__ == "__main__":
    from suporte_testes import executar_arquivo
    raise SystemExit(executar_arquivo(__file__))

import os
import sqlite3
import tempfile

from datetime import datetime, timezone, timedelta

from conasems.mensageria.storage import get_connection
from conasems.mensageria.services.recovery import RecoveryService


def main():
    with tempfile.TemporaryDirectory() as directory:

        test_db = os.path.join(directory, "test.db")

        from fixture_testes import criar_base
        criar_base(test_db)

        os.environ["MENSAGERIA_DB_PATH"] = test_db
        os.environ["MENSAGERIA_DISPATCHER_ENABLED"] = "false"
        os.environ["MENSAGERIA_DISPATCHER_RECOVERY_TIMEOUT"] = "300"

        conn = get_connection()

        try:

            actual_db = conn.execute(
                "PRAGMA database_list"
            ).fetchone()[2]

            assert os.path.realpath(actual_db) == os.path.realpath(test_db)

            assert conn.execute("""
                SELECT COUNT(*)
                FROM campaign_recipients
                WHERE campaign_id = 1 AND id = 1
            """).fetchone()[0] == 1

            timestamp = (
                datetime.now(timezone.utc)
                - timedelta(minutes=15)
            ).isoformat()

            conn.execute("""
                UPDATE campaigns
                SET status = 'running',
                    finished_at = NULL
                WHERE id = 1
            """)

            conn.execute("""
                UPDATE campaign_recipients
                SET status = 'processing',
                    attempts = 1,
                    message_id = NULL,
                    last_attempt_at = ?
                WHERE campaign_id = 1
                  AND id = 1
            """, (timestamp,))

            conn.commit()

        finally:
            conn.close()

        service = RecoveryService()

        print("\nSIMULACAO:")
        simulation = service.recover(
            operator="teste",
            dry_run=True
        )
        print(simulation)

        assert simulation["recovered"] == 1
        assert service.inspect()[0]["status"] == "processing"

        print("\nRECUPERACAO:")
        result = service.recover(
            operator="teste"
        )
        print(result)

        assert result["recovered"] == 1

        conn = get_connection()

        try:

            recipient = conn.execute("""
                SELECT status, attempts
                FROM campaign_recipients
                WHERE id = 1
            """).fetchone()

            campaign = conn.execute("""
                SELECT status
                FROM campaigns
                WHERE id = 1
            """).fetchone()

            assert recipient["status"] == "uncertain"
            assert recipient["attempts"] == 1
            assert campaign["status"] == "paused"

        finally:
            conn.close()

        print("\nTESTE DE ENCERRAMENTO:")

        result = service.resolve(
            recipient_id=1,
            operator="teste",
            reason="Simulacao de resultado desconhecido",
            close=True
        )

        print(result)

        assert result["status"] == "skipped"

        print("\nTESTE DE IDEMPOTENCIA:")

        result = service.recover(
            operator="teste"
        )

        assert result["recovered"] == 0

        print("\nTODOS OS TESTES CONCLUIDOS COM SUCESSO.")


import unittest


class FluxoIntegradoTests(unittest.TestCase):
    def test_fluxo_integrado(self):
        main()
