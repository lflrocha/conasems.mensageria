"""Verifica transições, privacidade, falhas SMTP e sondagens sem rede real."""
if __name__ == "__main__":
    from suporte_testes import executar_arquivo
    raise SystemExit(executar_arquivo(__file__))

from datetime import datetime, timezone
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch, Mock
from conasems.mensageria.services import operational_alerts as alerts
from conasems.mensageria.services.smtp_service import EmailError
import monitorar_operacao as monitor


class Tests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path=Path(self.tmp.name)/"monitor.sqlite"
        self.received=[]
        self.error=None

    def send(self, recipient, subject, body):
        self.received.append((recipient,subject,body))
        if self.error:
            raise self.error
        return {"status":"aceito","message_id":"<synthetic@example.test>"}

    def obs(self,state="problem",severity="alta",key="dispatcher"):
        return alerts.Observation(key,"Sinal de teste",severity,state,"Detalhes agregados.")

    def run_cycle(self,state,now,**kw):
        return alerts.cycle(self.path,[self.obs(state,kw.pop("severity","alta"))],
                            recipient="tester@example.test",now=now,send=self.send,**kw)

    def test_baseline_debounce_and_recovery(self):
        self.run_cycle("ok",100)
        self.run_cycle("problem",400)
        self.assertEqual(self.received,[])
        self.run_cycle("problem",700)
        self.run_cycle("problem",1000)
        self.assertEqual(len(self.received),1)
        self.run_cycle("ok",1300)
        self.assertEqual(len(self.received),1)
        self.run_cycle("ok",1600)
        self.assertEqual(len(self.received),2)
        self.assertIn("RESTABELECIDO",self.received[-1][2])
        history=alerts.report(self.path)
        self.assertEqual(history["verificacoes"][0]["active"],0)
        self.assertEqual(history["notificacoes"],{"accepted":2})
        self.assertEqual(self.path.stat().st_mode & 0o777,0o600)

    def test_critical_immediate_unknown_not_recovery(self):
        self.run_cycle("problem",100,severity="critica")
        self.run_cycle("unknown",400,severity="critica")
        self.run_cycle("ignored",700,severity="critica")
        self.assertEqual(len(self.received),1)
        self.assertEqual(alerts.report(self.path)["verificacoes"][0]["active"],1)

    def test_known_smtp_failure_cooldown(self):
        self.error=EmailError("conexao","PRIVATE_MARKER")
        r=self.run_cycle("problem",100,severity="critica")
        self.assertEqual(r["estado"],"pending")
        self.run_cycle("problem",400,severity="critica")
        self.assertEqual(len(self.received),1)
        self.error=None
        self.run_cycle("problem",1900,severity="critica")
        self.assertEqual(len(self.received),2)
        self.assertNotIn("PRIVATE_MARKER",str(alerts.report(self.path)))

    def test_uncertain_not_resent(self):
        self.error=EmailError("incerto","PRIVATE_MARKER",uncertain=True)
        self.run_cycle("problem",100,severity="critica")
        self.error=None
        self.run_cycle("problem",10000,severity="critica")
        self.assertEqual(len(self.received),1)
        self.assertEqual(alerts.report(self.path)["notificacoes"],{"uncertain":1})

    def test_interrupted_attempt_marked_uncertain(self):
        def interrupted(*args):
            raise KeyboardInterrupt
        with self.assertRaises(KeyboardInterrupt):
            alerts.cycle(self.path,[self.obs(severity="critica")],recipient="tester@example.test",
                         now=100,send=interrupted)
        self.run_cycle("problem",400,severity="critica")
        self.assertEqual(self.received,[])
        self.assertEqual(alerts.report(self.path)["notificacoes"],{"uncertain":1})

    def test_recovery_suppresses_notifications(self):
        self.run_cycle("problem",100,severity="critica",blocked=True)
        self.assertEqual(self.received,[])
        self.assertFalse(self.path.exists())

    def test_multiple_incidents_one_email(self):
        observations=[self.obs(severity="critica",key="one"),self.obs(severity="critica",key="two")]
        alerts.cycle(self.path,observations,recipient="tester@example.test",now=100,send=self.send)
        self.assertEqual(len(self.received),1)
        self.assertEqual(alerts.report(self.path)["notificacoes"],{"accepted":2})
        self.assertNotIn("tester@example.test",str(alerts.report(self.path)))

    def test_report_when_missing_is_read_only(self):
        self.assertFalse(alerts.report(self.path)["inicializado"])
        self.assertFalse(self.path.exists())

    def test_health_rejects_redirect_and_requires_tls(self):
        connection=Mock()
        response=connection.getresponse.return_value
        response.status=302
        response.read.return_value=b"{}"
        with patch.object(monitor.http.client,"HTTPSConnection",return_value=connection) as factory:
            self.assertEqual(monitor.health(monitor.DEFAULT_URL)[0],"problem")
            self.assertTrue(factory.call_args.kwargs["context"].check_hostname)
            response.status=200
            response.read.return_value=b'{"status":"ok"}'
            self.assertEqual(monitor.health(monitor.DEFAULT_URL)[0],"ok")
        with self.assertRaises(ValueError):
            monitor.health("http://example.test/health")

    def test_readonly_database(self):
        p=Path(self.tmp.name)/"production.sqlite"
        c=sqlite3.connect(p)
        c.execute("CREATE TABLE demo(id INTEGER)")
        c.commit()
        c.close()
        c=monitor.readonly_db(p)
        with self.assertRaises(sqlite3.OperationalError):
            c.execute("INSERT INTO demo VALUES(1)")
        c.close()

    def test_dispatcher_disabled_not_incident(self):
        with patch.dict(os.environ,{"MENSAGERIA_DISPATCHER_ENABLED":"false"}):
            with patch.object(monitor,"unit") as unit:
                self.assertEqual(monitor.dispatcher()[0],"ignored")
                unit.assert_not_called()

    def test_failure_probe_sanitized(self):
        def fail():
            raise RuntimeError("PRIVATE_MARKER")
        observations=[]
        monitor.check("key","Test","alta",fail,observations)
        self.assertEqual(observations[0].state,"unknown")
        self.assertNotIn("PRIVATE_MARKER",str(observations))

    def test_backup_age_and_shape(self):
        root=Path(self.tmp.name)/"backups"
        root.mkdir(mode=0o700)
        name="backup-20261225T120000Z-abcdef012345"
        d=root/name
        d.mkdir(mode=0o700)
        for file in (*monitor.backup.FILES,"manifesto.json"):
            (d/file).write_bytes(b"synthetic")
        with patch.object(monitor.backup,"ROOT",root):
            now=monitor.backup_time(name)
            self.assertEqual(monitor.local_backup(now+3600)[0],"ok")
            self.assertEqual(monitor.local_backup(now+9*3600)[0],"problem")
            (d/"manifesto.json").unlink()
            self.assertEqual(monitor.local_backup(now)[0],"problem")

    def test_cloud_retention_alert_distinguishes_old_receipts(self):
        with patch.object(monitor.external,"status",return_value={
                "alerta":True,"retencao_sem_confirmacao":2}):
            state, detail=monitor.remote_backup(0)
            self.assertEqual(state,"problem")
            self.assertIn("mais de 14 dias",detail)
            self.assertIn(": 2.",detail)
        with patch.object(monitor.external,"status",side_effect=PermissionError("private")):
            state, detail=monitor.remote_backup(0)
            self.assertEqual(state,"problem")
            self.assertIn("rodízio local protegido",detail)
            self.assertNotIn("private",detail)

    def test_periodic_detail_per_service(self):
        def unit(name):
            if name.endswith((".timer",".path")):
                return {"ActiveState":"inactive" if "-templates." in name else "active"}
            if "-analytics." in name:
                return {"ActiveState":"failed","Result":"exit-code"}
            if "-backup-upload." in name:
                raise ValueError("PRIVATE_ERROR")
            return {"ActiveState":"inactive","Result":"success"}
        with patch.object(monitor,"unit",side_effect=unit):
            state,detail=monitor.schedules()
        self.assertEqual(state,"problem")
        self.assertIn("Sincronização dos limites da Meta: OK",detail)
        self.assertIn("Sincronização de templates: Problema",detail)
        self.assertIn("Atualização dos indicadores de cliques: Problema",detail)
        self.assertIn("Envio de backup ao Google Cloud: Não verificado",detail)
        self.assertNotIn("PRIVATE_ERROR",detail)
        with patch.object(monitor,"unit",return_value={"ActiveState":"active","Result":"success"}):
            state,detail=monitor.schedules()
            self.assertEqual(state,"ok")
            self.assertIn("Atualização das listas APT: OK",detail)
            self.assertIn("Consulta de atualizações e vulnerabilidades: OK",detail)
            self.assertEqual(len(detail.splitlines()),7)
        with patch.dict(os.environ,{"MENSAGERIA_PASSWORD_RESET_ENABLED":"true"}), \
             patch.object(monitor,"unit",return_value={"ActiveState":"active","Result":"success"}):
            state,detail=monitor.schedules()
            self.assertEqual(state,"ok")
            self.assertIn("E-mails de recuperação de senha: OK",detail)
            self.assertEqual(len(detail.splitlines()),8)

    def test_apt_failed_and_stale(self):
        def unit(name):
            if name.endswith((".timer",".path")):
                return {"ActiveState":"active"}
            if name.endswith("-apt-update.service"):
                return {"ActiveState":"inactive","Result":"success"}
            return {"ActiveState":"inactive","Result":"success"}
        with patch.object(monitor,"unit",side_effect=unit):
            for stamp in (None,1000,900000):
                with patch.object(monitor.package_updates,"apt_stamp",return_value=stamp), \
                     patch.object(monitor.time,"time",return_value=200000):
                    state,detail=monitor.schedules()
                    self.assertEqual(state,"problem")
                    self.assertIn("Atualização das listas APT: Problema",detail)
            with patch.object(monitor.package_updates,"apt_stamp",return_value=199000), \
                 patch.object(monitor.time,"time",return_value=200000):
                state,detail=monitor.schedules()
                self.assertEqual(state,"ok")
                self.assertIn("Atualização das listas APT: OK",detail)

        def failed(name):
            if name.endswith("-apt-update.service"):
                return {"ActiveState":"failed","Result":"exit-code"}
            return unit(name)
        with patch.object(monitor,"unit",side_effect=failed):
            state,detail=monitor.schedules()
        self.assertEqual(state,"problem")
        self.assertIn("Atualização das listas APT: Problema — Última execução falhou.",detail)

    def test_database_error_safe(self):
        exc=sqlite3.OperationalError("PRIVATE_MARKER")
        exc.sqlite_errorname="SQLITE_READONLY_DIRECTORY"
        self.assertIn("modo WAL",monitor.database_error(exc))
        self.assertNotIn("PRIVATE_MARKER",monitor.database_error(exc))
        self.assertIn("não encontrado",monitor.database_error(FileNotFoundError("PRIVATE_PATH")))

    def test_wal_read_only_query_requires_sidecars(self):
        db=Path(self.tmp.name)/"wal-data"
        db.mkdir()
        p=db/"database.sqlite"
        c=sqlite3.connect(p)
        c.execute("PRAGMA journal_mode=WAL")
        c.execute("CREATE TABLE t(id)")
        c.commit()
        c.close()
        self.assertFalse((db/"database.sqlite-shm").exists())
        db.chmod(0o500)
        try:
            # Root can bypass the directory mode; never assert a failure for root.
            if os.geteuid()!=0:
                with self.assertRaises(sqlite3.Error):
                    c=monitor.readonly_db(p)
                    try:
                        c.execute("SELECT COUNT(*) FROM sqlite_master").fetchone()
                    finally:
                        c.close()
        finally:
            db.chmod(0o700)
        c=monitor.readonly_db(p)
        try:
            self.assertEqual(c.execute("SELECT COUNT(*) FROM sqlite_master").fetchone()[0],1)
            with self.assertRaises(sqlite3.Error):
                c.execute("INSERT INTO t VALUES(1)")
        finally:
            c.close()

    def test_aggregate_synthetic_privacy(self):
        conn=sqlite3.connect(":memory:")
        conn.row_factory=sqlite3.Row
        conn.executescript("""
        CREATE TABLE campaign_recipients(status TEXT,last_attempt_at TEXT);
        CREATE TABLE inbox_replies(status TEXT,updated_at TEXT);
        CREATE TABLE webhook_events(processed_at TEXT,received_at TEXT);
        CREATE TABLE admin_audit(action TEXT,outcome TEXT,created_at TEXT,username TEXT);
        CREATE TABLE messaging_limit_snapshots(id INTEGER,business_id TEXT,waba_id TEXT,phone_id TEXT,checked_at TEXT,state TEXT,quality TEXT,limit_count INTEGER);
        CREATE TABLE messaging_quota_bootstrap(business_id TEXT);
        CREATE TABLE messaging_quota_events(business_id TEXT,units INTEGER,occurred_at INTEGER);
        CREATE TABLE financial_monthly_budgets(month TEXT,currency TEXT,limit_micros INTEGER);
        CREATE TABLE financial_ledger(currency TEXT,accounting_month TEXT,status TEXT,estimated_micros INTEGER,confirmed_micros INTEGER);
        INSERT INTO campaign_recipients VALUES('uncertain',NULL);
        INSERT INTO financial_monthly_budgets VALUES('2026-12','BRL',100);
        INSERT INTO financial_ledger VALUES('BRL','2026-12','estimated',95,NULL);
        """)
        now=int(datetime(2026,12,25,15,tzinfo=timezone.utc).timestamp())
        stamp=datetime.fromtimestamp(now,timezone.utc).isoformat()
        conn.execute("INSERT INTO admin_audit VALUES('login_lock','blocked',?,'PRIVATE_USER')",(stamp,))
        conn.execute("INSERT INTO messaging_limit_snapshots VALUES(1,'123','456','789',?,'ok','GREEN',10000)",(stamp,))
        conn.execute("INSERT INTO messaging_quota_bootstrap VALUES('123')")
        conn.execute("INSERT INTO messaging_quota_events VALUES('123',9500,?)",(now,))
        obs=[]
        with patch.dict(os.environ,{"META_BUSINESS_ID":"123","META_WABA_ID":"456","META_PHONE_NUMBER_ID":"789"}):
            monitor.aggregate(conn,obs,now)
        conn.close()
        states={o.key:o.state for o in obs}
        self.assertEqual(states,{"uncertain":"problem","webhook":"ok","login":"problem","meta":"ok","capacity":"problem","budget":"problem"})
        self.assertNotIn("PRIVATE_USER",str(obs))
