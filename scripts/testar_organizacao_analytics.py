"""Testa agregação da página inicial sem usar o banco de produção."""

# Entrada padronizada: instala as proteções antes de importar a aplicação.
if __name__ == "__main__":
    from suporte_testes import executar_arquivo
    raise SystemExit(executar_arquivo(__file__))

import unittest
import testar_analytics_campanha
from conasems.mensageria.services.collection_analytics import overview_report


class OverviewTests(unittest.TestCase):
    def setUp(self):
        self.fixture=testar_analytics_campanha.Tests()
        self.fixture.setUp()
        self.c=self.fixture.c
        self.c.execute("PRAGMA query_only=OFF")
        self.c.executescript("""
        INSERT INTO campaign_collections VALUES(2,'b','Outra','aula','pt_BR','teste','2026-01-01');
        INSERT INTO campaign_collection_sets VALUES(3,2,'Envio','teste','2026-01-01');
        INSERT INTO campaign_collections VALUES(3,'vazia','Vazia','aula','pt_BR','teste','2026-01-01');
        """)
        self.c.execute("PRAGMA query_only=ON")

    def tearDown(self):
        self.fixture.tearDown()

    def test_consolidated(self):
        data=overview_report(self.c)
        self.assertEqual(len(data["collections"]),3)
        self.assertEqual(data["totals"]["total"],6)
        self.assertEqual(data["totals"]["attempted"],5)
        self.assertEqual(data["totals"]["delivered"],4)
        self.assertEqual(data["totals"]["read"],3)
        self.assertEqual(data["totals"]["failed"],1)
        self.assertEqual(data["totals"]["delivery_rate"],"80,0%")
        self.assertEqual(data["totals"]["read_rate"],"75,0%")
        self.assertEqual(data["collections"][0]["metrics"]["attempted"],0)

    def test_excludes_unlinked(self):
        self.c.execute("PRAGMA query_only=OFF")
        self.c.execute("DELETE FROM campaign_collection_sets WHERE collection_id=2")
        self.c.commit()
        self.c.execute("PRAGMA query_only=ON")
        self.assertEqual(overview_report(self.c)["totals"]["total"],5)


