"""Testes isolados; não abrem DB real nem consultam serviços do servidor."""

# Entrada padronizada: instala as proteções antes de importar a aplicação.
if __name__ == "__main__":
    from suporte_testes import executar_arquivo
    raise SystemExit(executar_arquivo(__file__))

import json
import sqlite3
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from conasems.mensageria.services.dispatch_monitor import (
    Heartbeat,read_runtime,estimate,queued_campaigns,observed_rate,iso
)

NOW=1797590000
def row(i,n,status="scheduled",due=NOW):
    return dict(id=i,name=str(i),status=status,remaining=n,queued=n,processing=0,
                pending=0,blocked=0,uncertain=0,campaign_due=due,min_due=due,
                max_due=due,eta=None,eta_reason=None)

RUNTIME=dict(verified=True,state="sending",rate=1.0)
def forecast(items,**kw):
    params=dict(now=NOW,capacity=100,nominal=100,expirations=[],
                observed=0.5,processing=0,uncertain=0,quota_reason=None)
    params.update(kw)
    runtime=params.pop("runtime",RUNTIME)
    return estimate(items,runtime,**params)


class Tests(unittest.TestCase):
    def test_runtime(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)/"heartbeat.json"
            cfg=SimpleNamespace(enabled=True,rate=1,interval=2)
            h=Heartbeat(cfg,p)
            h.publish("idle",2)
            pid=json.loads(p.read_text())["pid"]
            active={"ActiveState":"active","MainPID":str(pid)}
            self.assertEqual(read_runtime(p,active)["state"],"idle")
            self.assertEqual(read_runtime(p,{"ActiveState":"inactive"})["state"],"stopped")
            self.assertEqual(read_runtime(p,{"ActiveState":"failed"})["state"],"error")
            self.assertEqual(read_runtime(p,{"ActiveState":"active","MainPID":"999999"})["state"],"unconfirmed")
            h.publish("quota_wait",300)
            self.assertEqual(read_runtime(p,active,now=time.time()+310)["state"],"quota_wait")
            self.assertEqual(read_runtime(p,active,now=time.time()+500)["state"],"unconfirmed")
            p.write_text("broken")
            self.assertEqual(read_runtime(p,active)["state"],"unconfirmed")
            Heartbeat(cfg,p/"nonexistent").publish("idle")  # best effort

    def test_eta_order_and_pause(self):
        items=[row(1,20),row(2,10,"running"),row(3,80,"paused")]
        f=forecast(items)
        self.assertEqual(f["remaining"],30)
        self.assertEqual(f["paused"],80)
        self.assertEqual(items[1]["eta"],iso(NOW+20))
        self.assertEqual(items[0]["eta"],iso(NOW+60))
        self.assertIsNone(items[2]["eta"])
        self.assertEqual(f["rate_source"],"observed")

    def test_rolling_quota(self):
        items=[row(1,3)]
        f=forecast(items,capacity=0,nominal=2,observed=1,
                   expirations=[{"occurred_at":NOW-86400+10,"units":2}])
        self.assertEqual(f["eta"],iso(NOW+10+86400+1))
        f=forecast([row(1,1)], capacity=0,nominal=1,observed=1,
                   expirations=[{"occurred_at":NOW-86400+20,"units":1}])
        self.assertEqual(f["eta"],iso(NOW+21))

    def test_future_and_holds(self):
        f=forecast([row(1,10,due=NOW+100)],observed=None)
        self.assertEqual(f["eta"],iso(NOW+110))
        self.assertEqual(f["rate_source"],"configured")
        self.assertIsNone(forecast([row(1,10)],capacity=None)["eta"])
        self.assertIsNone(forecast([row(1,10)],uncertain=1)["eta"])
        self.assertIsNone(forecast([row(1,10)],runtime=dict(verified=False,state="stopped"))["eta"])
        r=row(1,10); r["max_due"]=NOW+100
        self.assertIsNone(forecast([r])["eta"])

    def test_queries(self):
        with sqlite3.connect(":memory:") as c:
            c.row_factory=sqlite3.Row
            c.executescript("""CREATE TABLE campaigns(id INTEGER,name TEXT,status TEXT,scheduled_at TEXT);
            CREATE TABLE campaign_recipients(id INTEGER,campaign_id INTEGER,status TEXT,attempts INTEGER,message_id INTEGER,next_attempt_at TEXT);
            CREATE TABLE messaging_quota_events(business_id TEXT,source TEXT,occurred_at INTEGER);
            INSERT INTO campaigns VALUES(1,'A','running','2026-12-17T12:00:00+00:00'),(2,'B','completed',NULL);
            INSERT INTO campaign_recipients VALUES(1,1,'queued',0,NULL,'2026-12-17T12:00:00+00:00'),
                (2,1,'read',1,2,NULL),(3,1,'queued',1,NULL,NULL),(4,2,'read',1,4,NULL);""")
            items=queued_campaigns(c,NOW)
            self.assertEqual(len(items),1)
            self.assertEqual(items[0]["queued"],2)
            self.assertEqual(items[0]["blocked"],1)
            self.assertEqual(items[0]["processed"],1)
            c.executemany("INSERT INTO messaging_quota_events VALUES('b','campaign_http_attempt',?)",[(NOW-i*5,) for i in range(6)])
            self.assertAlmostEqual(observed_rate(c,"b",NOW),.2)
            self.assertIsNone(observed_rate(c,"x",NOW))

