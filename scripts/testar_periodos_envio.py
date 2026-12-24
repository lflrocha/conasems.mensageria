
# Entrada padronizada: instala as proteções antes de importar a aplicação.
if __name__ == "__main__":
    from suporte_testes import executar_arquivo
    raise SystemExit(executar_arquivo(__file__))

import sqlite3
import unittest
from datetime import datetime, timezone
from conasems.mensageria.services.campaign_timing import timing,attach_timing
from conasems.mensageria.services.campaign_pdf import build_pdf
from testar_relatorio_campanha import fixture

NOW=datetime(2026,12,17,22,30,tzinfo=timezone.utc)
START="2026-12-17T20:30:14.313776+00:00"
END="2026-12-17T22:27:35.027612+00:00"
SCHEDULED="2026-12-17T18:08:39.240709+00:00"

class Tests(unittest.TestCase):
    def test_completed(self):
        t=timing(dict(status="completed",scheduled_at=SCHEDULED,started_at=START,finished_at=END,attempted=2398),NOW)
        self.assertEqual(t["start"],"17/12/2026 17:30:14")
        self.assertEqual(t["end"],"17/12/2026 19:27:35")
        self.assertEqual(t["elapsed"],"1h 57min 20s")
        self.assertEqual(t["rate"],"0,34")
    def test_running_missing_and_invalid(self):
        row=dict(status="running",scheduled_at=None,started_at=START,finished_at=None,attempted=100)
        t=timing(row,NOW)
        self.assertTrue(t["ongoing"])
        self.assertEqual(t["end"],"—")
        row.update(status="completed",started_at=None,finished_at=END)
        self.assertEqual(timing(row,NOW)["elapsed"],"—")
        row.update(started_at="invalid")
        self.assertEqual(timing(row,NOW)["start"],"—")
        row.update(started_at=END,finished_at=START)
        self.assertEqual(timing(row,NOW)["elapsed"],"—")
    def test_attach_and_pdf(self):
        data=fixture()
        c=sqlite3.connect(":memory:")
        c.row_factory=sqlite3.Row
        c.executescript("""CREATE TABLE campaigns(id INTEGER,status TEXT,scheduled_at TEXT,started_at TEXT,finished_at TEXT);
        CREATE TABLE campaign_collection_sets(collection_id INTEGER,campaign_id INTEGER);
        CREATE TABLE campaign_recipients(campaign_id INTEGER,attempts INTEGER,message_id INTEGER);""")
        for s in data["sets"]:
            c.execute("INSERT INTO campaigns VALUES(?,?,?,?,?)",(s["id"],"completed",SCHEDULED,START,END))
            c.execute("INSERT INTO campaign_collection_sets VALUES(1,?)",(s["id"],))
            c.execute("INSERT INTO campaign_recipients VALUES(?,1,2)",(s["id"],))
        c.commit()
        c.execute("PRAGMA query_only=ON")
        changes=c.total_changes
        attach_timing(c,data,NOW)
        self.assertEqual(c.total_changes,changes)
        self.assertEqual(data["timing"]["end"],"17/12/2026 19:27:35")
        self.assertEqual(data["sets"][0]["timing"]["attempted"],1)
        self.assertTrue(build_pdf(data).startswith(b"%PDF"))
        c.close()

