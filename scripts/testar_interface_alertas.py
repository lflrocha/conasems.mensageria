"""Valida leitura do monitor, paginação, apresentação e autorização administrativa."""
if __name__ == "__main__":
    from suporte_testes import executar_arquivo
    raise SystemExit(executar_arquivo(__file__))

import os
from pathlib import Path
import sqlite3
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from conasems.mensageria.access_policy import role_allowed
from conasems.mensageria.services import alert_admin as admin
from conasems.mensageria.services import operational_alerts as monitor


class Tests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "monitor.sqlite"
        self.now = 1800000000
        self.selected = admin.filters({})

    def snapshot(self, args=None, now=None):
        return admin.snapshot(admin.filters(args or {}), path=self.path,
                              now=self.now if now is None else now)

    def seed(self):
        c = monitor.state_connection(self.path)
        with c:
            monitor.observe(c, [
                monitor.Observation("critical", "Verificação crítica", "critica", "problem", "Ocorrências: 10184."),
                monitor.Observation("warning", "Verificação alta", "alta", "problem", "Uso: 95.1%."),
                monitor.Observation("ok", "Normal", "alta", "ok", "Valor normal."),
                monitor.Observation("unknown", "Indisponível", "alta", "unknown", "Não consultado."),
                monitor.Observation("ignored", "Ignorada", "informativa", "ignored", "Não aplicável."),
            ], self.now)
        c.close()

    def test_missing_and_invalid_not_healthy(self):
        self.assertEqual(self.snapshot()["state"], "uninitialized")
        self.assertFalse(self.path.exists())
        self.path.write_text("invalid")
        self.path.chmod(0o600)
        self.assertEqual(self.snapshot()["state"], "unavailable")
        self.assertIsNone(self.snapshot()["counts"])

    def test_private_file_and_symlink(self):
        self.seed()
        self.path.chmod(0o644)
        self.assertEqual(self.snapshot()["state"], "unavailable")
        self.path.chmod(0o600)
        actual = self.path.with_name("original.sqlite")
        self.path.rename(actual)
        self.path.symlink_to(actual)
        self.assertEqual(self.snapshot()["state"], "unavailable")

    def test_freshness_active_and_debounce(self):
        self.seed()
        before = self.path.read_bytes()
        data = self.snapshot()
        self.assertEqual(data["state"], "fresh")
        self.assertEqual(data["counts"], {"active": 1, "normal": 1, "pending": 1, "uncertain": 0})
        self.assertTrue(data["checks"][0]["active"])
        self.assertEqual(data["checks"][0]["detail"], "Ocorrências: 10.184.")
        warning = next(r for r in data["checks"] if r["label"] == "Verificação alta")
        self.assertEqual(warning["label_state"], "Problema")
        self.assertIn("sujeita à confirmação", warning["note"])
        self.assertEqual(warning["detail"], "Uso: 95,1%.")
        self.assertEqual(self.snapshot(now=self.now+901)["state"], "stale")
        self.assertEqual(self.snapshot(now=self.now-61)["state"], "stale")
        self.assertEqual(self.path.read_bytes(), before)

    def test_partial_and_active_unknown(self):
        self.seed()
        with monitor.state_connection(self.path) as c:
            monitor.observe(c, [monitor.Observation("critical","Verificação crítica","critica","unknown","Inconclusivo.")], self.now+1200)
        c.close()
        data = self.snapshot(now=self.now+1200)
        self.assertEqual(data["state"], "partial")
        self.assertTrue(data["checks"][0]["active"])
        self.assertEqual(data["checks"][0]["label_state"], "Não verificado")

    def test_recovery_and_notification_status(self):
        self.seed()
        c = monitor.state_connection(self.path)
        with c:
            monitor.observe(c,[monitor.Observation("critical","Verificação crítica","critica","ok","Normal.")],self.now+300)
            c.execute("UPDATE events SET notification='accepted',message_id='PRIVATE_ID',attempts=1")
        check = self.snapshot(now=self.now+300)["checks"][0]
        self.assertEqual(check["label_state"], "OK")
        self.assertIn("aguardando confirmação",check["note"])
        with c:
            monitor.observe(c,[monitor.Observation("critical","Verificação crítica","critica","ok","Normal.")],self.now+600)
            c.execute("UPDATE events SET notification='uncertain',attempts=2,notification_error='PRIVATE_ERROR' WHERE transition='restabelecido'")
        c.close()
        data = self.snapshot(now=self.now+600)
        self.assertEqual(data["counts"]["active"], 0)
        self.assertEqual(data["counts"]["uncertain"], 1)
        self.assertEqual(len(data["incidents"]), 1)
        incident = data["incidents"][0]
        self.assertEqual(incident["status"], "resolvido")
        self.assertEqual(incident["duration"], "10 min")
        self.assertEqual(incident["opening"]["notification_label"], "Aceito pelo servidor de e-mail")
        self.assertEqual(incident["closing"]["notification"], "uncertain")
        self.assertEqual(incident["closing"]["attempts"], 2)
        self.assertEqual(self.snapshot({"notification":"uncertain"})["pagination"]["total"], 1)
        self.assertEqual(self.snapshot({"notification":"accepted"})["pagination"]["total"], 1)
        self.assertEqual(self.snapshot({"status":"aberto"})["pagination"]["total"], 0)
        self.assertEqual(self.snapshot({"status":"resolvido"})["pagination"]["total"], 1)
        self.assertNotIn("PRIVATE_ID", str(data))
        self.assertNotIn("PRIVATE_ERROR", str(data))

    def test_pagination_filters_and_pending(self):
        self.seed()
        c = monitor.state_connection(self.path)
        with c:
            c.executemany("""INSERT INTO events(key,label,severity,transition,detail,occurred_at,
                notification,attempts,next_attempt) VALUES(?,?,'alta','aberto','Info',?,
                'pending',2,?)""", [(f"test{i}",str(i),self.now,self.now+1800) for i in range(75)])
        c.close()
        data = self.snapshot({"severity":"alta","notification":"pending"})
        self.assertEqual(data["pagination"]["total"], 75)
        self.assertEqual(len(data["incidents"]), 50)
        self.assertEqual(data["incidents"][0]["label"], "74")
        self.assertEqual(data["incidents"][0]["opening"]["notification_label"], "Aguardando nova tentativa")
        self.assertEqual(data["counts"]["pending"], 76)
        page = self.snapshot({"severity":"alta","page":"999"})
        self.assertEqual(page["pagination"]["page"], 2)
        self.assertEqual(page["pagination"]["first"], 51)
        self.assertEqual(page["pagination"]["last"], 75)
        empty = self.snapshot({"status":"resolvido"})["pagination"]
        self.assertEqual((empty["first"],empty["last"],empty["total"]), (0,0,0))
        for args in ({"severity":"x' OR 1=1"}, {"page":"0"}, {"page":"-1"}, {"notification":"unknown"}, {"status":"unknown"}):
            with self.assertRaises(ValueError):
                admin.filters(args)

    def test_multiple_incidents_and_interleaving(self):
        c = monitor.state_connection(self.path)
        rows = [
            ("a", "aberto", 0),
            ("b", "aberto", 3),
            ("a", "restabelecido", 70),
            ("a", "aberto", 81),
            ("b", "restabelecido", 90),
            ("a", "restabelecido", 160),
            ("a", "aberto", 180),
        ]
        with c:
            c.executemany("""INSERT INTO events(key,label,severity,transition,detail,
                occurred_at,next_attempt) VALUES(?,?,'alta',?,?,?,?)""",
                [(key,key,transition,transition,self.now+delta,self.now+delta)
                 for key,transition,delta in rows])
        c.close()
        before = self.path.read_bytes()
        data = self.snapshot(now=self.now+200)
        incidents = data["incidents"]
        self.assertEqual(data["pagination"]["total"],4)
        self.assertEqual([(i["label"],i["status"],i["duration"]) for i in incidents],
                         [("a","aberto","20 s"),("a","resolvido","1 min 19 s"),
                          ("b","resolvido","1 min 27 s"),("a","resolvido","1 min 10 s")])
        self.assertIsNone(incidents[0]["closing"])
        self.assertEqual(self.snapshot({"status":"resolvido"})["pagination"]["total"],3)
        self.assertEqual(self.snapshot({"status":"aberto","severity":"alta"})["pagination"]["total"],1)
        self.assertEqual(self.path.read_bytes(),before)

    def test_resolved_pagination_and_both_notification_filters(self):
        c = monitor.state_connection(self.path)
        with c:
            for i in range(55):
                key = f"k{i}"
                for transition, notification, delta in (
                    ("aberto","accepted",0), ("restabelecido","uncertain",10)
                ):
                    c.execute("""INSERT INTO events(key,label,severity,transition,detail,
                        occurred_at,next_attempt,notification) VALUES(?,?,'alta',?,?,?,?,?)""",
                        (key,key,transition,transition,self.now+delta,self.now+delta,notification))
        c.close()
        for notification in ("accepted","uncertain"):
            data = self.snapshot({"status":"resolvido","notification":notification})
            self.assertEqual(data["pagination"]["total"],55)
            self.assertEqual(len(data["incidents"]),50)
            self.assertEqual(data["incidents"][0]["label"],"k54")
            self.assertEqual(data["incidents"][0]["opening"]["notification"],"accepted")
            self.assertEqual(data["incidents"][0]["closing"]["notification"],"uncertain")
        page = self.snapshot({"status":"resolvido","page":"2"})
        self.assertEqual(page["pagination"]["first"],51)
        self.assertEqual(page["pagination"]["last"],55)
        self.assertEqual(len(page["incidents"]),5)

    def test_incomplete_history_and_clock_adjustment(self):
        c = monitor.state_connection(self.path)
        with c:
            c.executemany("""INSERT INTO events(key,label,severity,transition,detail,
                occurred_at,next_attempt) VALUES('a','A','alta',?,'Info',?,?)""",
                [(transition,self.now+delta,self.now+delta)
                 for transition,delta in (
                     ("restabelecido",0),("aberto",10),("aberto",20),("restabelecido",15)
                 )])
        c.close()
        data = self.snapshot()
        self.assertEqual([i["status"] for i in data["incidents"]],
                         ["resolvido","incompleto","incompleto"])
        self.assertTrue(all(i["duration"] is None for i in data["incidents"]))
        self.assertIsNone(data["incidents"][1]["closing"])
        self.assertIsNone(data["incidents"][2]["opening"])
        self.assertEqual(self.snapshot({"status":"incompleto"})["pagination"]["total"],2)

    def test_inactive_check_without_recorded_resolution(self):
        self.seed()
        c = monitor.state_connection(self.path)
        with c:
            # Histórico incompleto: o estado atual não informa a hora de resolução.
            c.execute("UPDATE checks SET active=0,observed='ok',good_streak=2 WHERE key='critical'")
        c.close()
        incident = self.snapshot()["incidents"][0]
        self.assertEqual(incident["status"],"incompleto")
        self.assertIsNone(incident["closing"])
        self.assertIsNone(incident["duration"])

    def test_only_admin(self):
        self.assertTrue(role_allowed("admin","alerts.view"))
        for role in ("manager","operator","viewer","invalid"):
            self.assertFalse(role_allowed(role,"alerts.view"))

    def test_template(self):
        from jinja2 import ChoiceLoader, DictLoader, Environment, FileSystemLoader, StrictUndefined, select_autoescape
        templates = Path(__file__).resolve().parents[1]/"src/conasems/mensageria/admin/templates"
        env = Environment(loader=ChoiceLoader([DictLoader({"base.html":"{% block content %}{% endblock %}"}),
                                              FileSystemLoader(templates)]), undefined=StrictUndefined,
                          autoescape=select_autoescape())
        env.filters["br_integer"] = lambda value: format(value,",d").replace(",",".")
        env.filters["local_datetime"] = lambda value: value or "—"
        template = env.get_template("users/alerts.html")
        def render(data):
            if data["pagination"]:
                data["pagination"].update(previous_url=None,next_url=None)
            return template.render(data=data,selected=self.selected,filter_options=admin.FILTERS,
                                   has_permission=lambda *_:True,current_user=object(),
                                   url_for=lambda endpoint:"/"+endpoint,
                                   request=SimpleNamespace(endpoint="admin.user_alerts"))
        self.assertIn("Ainda não há verificações", render(self.snapshot()))
        self.seed()
        html = render(self.snapshot())
        self.assertIn("10.184",html)
        self.assertIn("Problemas detectados",html)
        self.assertIn("Não verificado",html)
        self.assertNotIn("Última observação",html)
        self.assertIn("aria-current=",html)
        self.assertIn('name="notification"',html)
        self.assertIn('name="status"',html)
        self.assertIn("Histórico de incidentes",html)
        self.assertIn("Consultar e-mails",html)
        self.assertIn("Abertura",html)
        self.assertIn("Resolução",html)
        self.assertIn("Duração",html)
        # Após restabelecimento, a ocorrência continua em uma linha, agora resolvida.
        c=monitor.state_connection(self.path)
        with c:
            for delta in (300,600):
                monitor.observe(c,[monitor.Observation("critical","Verificação crítica","critica","ok","Normal.")],self.now+delta)
        c.close()
        resolved=self.snapshot(now=self.now+600)
        self.assertEqual(len(resolved["incidents"]),1)
        html=render(resolved)
        self.assertIn("Resolvido",html)
        self.assertIn("10 min",html)
        self.assertIn("Resolução: Normal.",html)
        self.assertIn("Monitor desatualizado",render(self.snapshot(now=self.now+1501)))
        self.path.chmod(0o644)
        html = render(self.snapshot())
        self.assertIn("Não foi possível consultar",html)
        self.assertNotIn("metric-value",html)

    def test_periodic_details_and_stale(self):
        from conasems.mensageria.services.alert_catalog import SCHEDULES
        labels=[label for label,_ in SCHEDULES.values()]
        detail="\n".join(f"{label}: {'Problema' if i==1 else 'OK'} — Detalhe {i}."
                         for i,label in enumerate(labels))
        c=monitor.state_connection(self.path)
        with c:
            monitor.observe(c,[monitor.Observation("timers","Serviços periódicos","alta","problem",detail)],self.now)
        c.close()
        data=self.snapshot()
        self.assertEqual(data["overview"],{"ok":len(labels)-1,"problem":1,"unknown":0,"ignored":0})
        group=data["groups"][0]
        self.assertEqual(group["title"],"Rotinas automáticas")
        self.assertEqual([r["label"] for r in group["items"]],labels)
        self.assertEqual(group["items"][1]["label_state"],"Problema")
        self.assertEqual(self.snapshot(now=self.now+901)["overview"]["unknown"],len(labels))

    def test_old_timer_record_does_not_infer_detail(self):
        c=monitor.state_connection(self.path)
        with c:
            monitor.observe(c,[monitor.Observation("timers","Serviços periódicos","alta","ok","Timers ativos e sem falha registrada.")],self.now)
        c.close()
        items=self.snapshot()["groups"][0]["items"]
        self.assertEqual(len(items),1)
        self.assertEqual(items[0]["label"],"Serviços agendados")

    def test_http_access(self):
        try:
            from flask import Flask, Blueprint
            from flask_login import LoginManager, UserMixin
        except ImportError:
            self.skipTest("Flask indisponível neste ambiente de desenvolvimento")
        from conasems.mensageria.admin.views import alerts
        app = Flask(__name__)
        app.secret_key = "synthetic-test-only"
        lm = LoginManager(app)
        class User(UserMixin):
            def __init__(self, role):
                self.id = role
                self.role = role
                self.session_version = 1
        @lm.user_loader
        def load(role):
            return User(role)
        bp = Blueprint("admin", __name__)
        alerts.register_alerts(bp)
        app.register_blueprint(bp)
        client = app.test_client()
        url = "/administracao/alertas"
        with patch.object(alerts,"get_connection") as get, patch.object(alerts.alert_admin,"snapshot") as snap, \
             patch.object(alerts,"administrator",return_value={"session_version":1}) as actor, \
             patch.object(alerts,"render_template",return_value="ok"):
            snap.return_value = {"pagination":None}
            self.assertEqual(client.get(url).status_code,401)
            for role in ("manager","operator","viewer"):
                with client.session_transaction() as session:
                    session["_user_id"]=role
                    session["_fresh"]=True
                self.assertEqual(client.get(url).status_code,403)
            get.assert_not_called()
            snap.assert_not_called()
            with client.session_transaction() as session:
                session["_user_id"]="admin"
                session["_fresh"]=True
            self.assertEqual(client.get(url).status_code,200)
            actor.return_value={"session_version":2}
            self.assertEqual(client.get(url).status_code,403)
            self.assertEqual(snap.call_count,1)
            self.assertEqual(client.post(url).status_code,405)
