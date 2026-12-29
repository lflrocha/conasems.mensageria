"""Verificação de versões com fixtures: sem consultas a APT, PyPI ou produção."""

if __name__ == "__main__":
    from suporte_testes import executar_arquivo
    raise SystemExit(executar_arquivo(__file__))

import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from conasems.mensageria.access_policy import role_allowed, ADMIN_ONLY
from conasems.mensageria.services import package_updates as updates

NOW = 1798218000


class QueryTests(unittest.TestCase):
    def test_apt_parser(self):
        result = updates.parse_apt(
            "Listing...\n"
            "libssl3t64/stable-security 3.5.4-1~deb13u2 amd64 [upgradable from: 3.5.4-1~deb13u1]\n"
            "libssl3t64/stable-security 3.5.4-1~deb13u2 i386 [upgradable from: 3.5.4-1~deb13u1]\n"
            "curl/stable,stable-security 8.14.1-2+deb13u2 amd64 [upgradable from: 8.14.1-2+deb13u1]\n"
        )
        self.assertEqual(len(result), 3)
        self.assertEqual(result[0]["name"], "curl")
        self.assertEqual(result[1]["arch"], "amd64")
        self.assertEqual(updates.parse_apt("Listing...\n"), [])
        for invalid in ("", "Listing...\nerror: cache incompleto", "N: inesperado"):
            with self.subTest(invalid=invalid), self.assertRaises(updates.QueryError):
                updates.parse_apt(invalid)

    def test_scope_and_security_channel(self):
        with patch.object(updates, "run_query", return_value="Listing...\nnginx/stable-security 2 amd64 [upgradable from: 1]\npostgresql/stable 2 amd64 [upgradable from: 1]\n"):
            rows = updates.apt_query()
        self.assertEqual([r["name"] for r in rows], ["nginx"])
        self.assertTrue(rows[0]["security"])
        self.assertFalse(updates.selected("postgresql", updates.load_scope()))

    def test_audit_output_and_incomplete(self):
        data = {"dependencies":[{"name":"flask","version":"1.0","vulns":[{"id":"CVE-2025-1234","fix_versions":["2.0"]}]},{"name":"local-project","skip_reason":"not found"}]}
        result = updates.parse_audit(json.dumps(data), 1)
        self.assertEqual(result["findings"][0]["id"], "CVE-2025-1234")
        self.assertEqual(result["skipped"], ["local-project"])
        with self.assertRaises(updates.QueryError):
            updates.parse_audit(json.dumps(data), 0)
        with self.assertRaises(updates.QueryError):
            updates.parse_audit('{"dependencies":[]}', 0)

    def test_audit_deduplicates_and_merges_fixes(self):
        data = {"dependencies": [
            {"name":"My_Pkg","version":"1","vulns":[{"id":"PYSEC-2026-1","fix_versions":["2"]}]},
            {"name":"my-pkg","version":"1","vulns":[{"id":"PYSEC-2026-1","fix_versions":["2","3"]},{"id":"PYSEC-2026-2","fix_versions":[]}]},
            {"name":"my-pkg","version":"4","vulns":[{"id":"PYSEC-2026-1","fix_versions":["5"]}]}
        ]}
        result = updates.parse_audit(json.dumps(data), 1)
        self.assertEqual(result["checked"], 2)
        self.assertEqual(len(result["findings"]), 3)
        self.assertEqual(result["findings"][0]["fixes"], ["2","3"])

    def test_permission_error_does_not_discard_collection(self):
        with patch.object(updates.Path, "is_file", side_effect=PermissionError):
            with self.assertRaisesRegex(updates.QueryError, "command"):
                updates.audit_query(Path("/fake/python"))
        with patch.object(updates, "apt_query", return_value=[]), \
             patch.object(updates, "pip_query", return_value=[]), \
             patch.object(updates, "apt_stamp", return_value=None), \
             patch.object(updates, "audit_query", side_effect=PermissionError):
            result = updates.collect(now=NOW)
        self.assertEqual(result["sources"]["debian"]["state"], "ok")
        self.assertEqual(result["audits"]["application"]["error"], "command")
        self.assertEqual(result["audits"]["backup"]["state"], "error")

    def test_apt_stamp_requires_trusted_marker(self):
        from types import SimpleNamespace
        import stat
        valid = lambda t: SimpleNamespace(st_mode=stat.S_IFREG | 0o644, st_uid=0, st_mtime=t)
        with patch.object(updates.Path,"lstat",side_effect=[FileNotFoundError, valid(NOW)]):
            self.assertEqual(updates.apt_stamp(), NOW)
        with patch.object(updates.Path,"lstat",side_effect=[valid(NOW-100), valid(NOW)]):
            self.assertEqual(updates.apt_stamp(), NOW)
        unsafe = valid(NOW)
        unsafe.st_mode |= 0o002
        with patch.object(updates.Path,"lstat",side_effect=[PermissionError, unsafe]):
            self.assertIsNone(updates.apt_stamp())
        unsafe = valid(NOW)
        unsafe.st_uid = 1000
        with patch.object(updates.Path,"lstat",side_effect=[FileNotFoundError, unsafe]):
            self.assertIsNone(updates.apt_stamp())

    def test_pip_parser_rejects_untrusted_or_partial_values(self):
        self.assertEqual(updates.parse_pip("[]"), [])
        self.assertEqual(updates.parse_pip(
            '[{"name":"Flask","version":"3.1.1","latest_version":"3.1.2"}]'
        ), [updates.row("Flask", "3.1.1", "3.1.2")])
        for invalid in ("{}", "truncated", "[null]", '[{"name":"bad","version":"1"}]',
                        '[{"name":"<script>","version":"1","latest_version":"2"}]',
                        '[{"name":"x","version":"1","latest_version":"1"}]'):
            with self.subTest(invalid=invalid), self.assertRaises(updates.QueryError):
                updates.parse_pip(invalid)

    def test_commands_are_read_only_and_fixed(self):
        with patch.object(updates, "run_query", return_value="Listing...\n") as run:
            self.assertEqual(updates.apt_query(), [])
            self.assertEqual(run.call_args.args[0][0], "/usr/bin/apt")
            self.assertEqual(run.call_args.args[0][-2:], ["list", "--upgradable"])
        with tempfile.TemporaryDirectory() as temp:
            python = Path(temp) / "python"
            python.touch()
            with patch.object(updates, "run_query", return_value="[]") as run:
                self.assertEqual(updates.pip_query(python), [])
                argv = run.call_args.args[0]
                self.assertEqual(argv[0], python)
                self.assertIn("--outdated", argv)
                self.assertIn("--exclude-editable", argv)
                self.assertIn("conasems-mensageria", argv)
                self.assertIn("https://pypi.org/simple", argv)
                self.assertNotIn("install", argv)
        with patch.dict(os.environ, {"META_ACCESS_TOKEN":"private", "PIP_INDEX_URL":"private", "PYTHONPATH":"bad"}):
            environment = updates.command_env()
            self.assertNotIn("META_ACCESS_TOKEN", environment)
            self.assertNotIn("PIP_INDEX_URL", environment)
            self.assertNotIn("PYTHONPATH", environment)
            self.assertEqual(environment["PIP_CONFIG_FILE"], "/dev/null")

    def test_diagnostics_prevent_false_empty_success(self):
        def fake_run(argv, **kwargs):
            kwargs["stdout"].write(b"[]")
            kwargs["stderr"].write(b"WARNING: Failed to fetch package")
            return subprocess.CompletedProcess(argv, 0)
        with patch.object(updates.subprocess, "run", side_effect=fake_run):
            with self.assertRaisesRegex(updates.QueryError, "command"):
                updates.run_query(["fake"], 1)
        with patch.object(updates.subprocess, "run", side_effect=subprocess.TimeoutExpired("fake", 1)):
            with self.assertRaisesRegex(updates.QueryError, "timeout"):
                updates.run_query(["fake"], 1)

    def test_apt_standard_warning_only(self):
        def fake_run(argv, **kwargs):
            kwargs["stdout"].write(b"Listing...\n")
            kwargs["stderr"].write(b"\nWARNING: apt does not have a stable CLI interface. Use with caution in scripts.\n\n")
            return subprocess.CompletedProcess(argv, 0)
        with patch.object(updates.subprocess, "run", side_effect=fake_run):
            self.assertEqual(updates.parse_apt(updates.run_query(["fake"], 1, apt=True)), [])

    def test_collect_keeps_sources_independent(self):
        with patch.object(updates, "apt_query", return_value=[updates.row("curl","1","2","amd64")]), \
             patch.object(updates, "pip_query", side_effect=[updates.QueryError("timeout"), updates.QueryError("missing")]), \
             patch.object(updates, "apt_stamp", return_value=NOW-100), \
             patch.object(updates, "audit_query", side_effect=updates.QueryError("audit_missing")):
            result = updates.collect(now=NOW)
        self.assertEqual(result["sources"]["debian"]["state"], "ok")
        self.assertEqual(result["sources"]["application"]["state"], "error")
        self.assertEqual(result["sources"]["backup"]["state"], "missing")
        self.assertEqual(result["sources"]["application"]["error"], "timeout")


class SnapshotTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "snapshot.json"

    def data(self):
        return {"schema":2, "audits": {key: {"state":"error", "checked":0, "findings":[], "skipped":[], "error":"audit_missing"} for key in updates.PYTHONS}, "checked_at":NOW, "apt_stamp":NOW-100,
                "sources": {
                    "debian":{"state":"ok","rows":[updates.row("curl","1","2","amd64")],"error":None},
                    "application":{"state":"ok","rows":[],"error":None},
                    "backup":{"state":"error","rows":[],"error":"timeout"},
                }}

    def test_snapshot_distinguishes_zero_error_and_old(self):
        updates.publish(self.data(), self.path)
        self.assertEqual(self.path.stat().st_mode & 0o777, 0o600)
        snapshot = updates.snapshot(self.path, now=NOW)
        self.assertEqual(snapshot["state"], "ok")
        self.assertEqual(snapshot["sources"][0]["count"], 1)
        self.assertEqual(snapshot["sources"][1]["state"], "ok")
        self.assertEqual(snapshot["sources"][1]["count"], 0)
        self.assertEqual(snapshot["sources"][2]["state"], "error")
        self.assertTrue(updates.snapshot(self.path, now=NOW+updates.STALE_SECONDS+1)["sources"][0]["stale"])

    def test_existing_snapshot_deduplicates_findings(self):
        data = self.data()
        finding = {"name":"pip","installed":"25.1.1","id":"PYSEC-2026-1","fixes":["26.0"]}
        data["audits"]["backup"] = {"state":"ok","checked":22,"findings":[finding, finding],"skipped":[],"error":None}
        updates.publish(data, self.path)
        result = updates.snapshot(self.path, now=NOW)
        self.assertEqual(len(result["audits"]["backup"]["findings"]), 1)

    def test_apt_stamp_unknown_or_old(self):
        data = self.data()
        for stamp in (None, NOW-updates.APT_STALE_SECONDS-1):
            data["apt_stamp"] = stamp
            updates.publish(data, self.path)
            self.assertTrue(updates.snapshot(self.path, now=NOW)["sources"][0]["apt_uncertain"])

    def test_invalid_missing_insecure_and_symlink_snapshot(self):
        self.assertEqual(updates.snapshot(self.path, now=NOW)["state"], "uninitialized")
        data = self.data()
        data["sources"]["application"]["rows"] = [{"name":"x"}]
        updates.publish(data, self.path)
        self.assertEqual(updates.snapshot(self.path, now=NOW)["state"], "unavailable")
        updates.publish(self.data(), self.path)
        self.path.chmod(0o644)
        self.assertEqual(updates.snapshot(self.path, now=NOW)["state"], "unavailable")
        self.path.unlink()
        target = self.path.parent / "target"
        updates.publish(self.data(), target)
        self.path.symlink_to(target)
        self.assertEqual(updates.snapshot(self.path, now=NOW)["state"], "unavailable")
        self.assertEqual(updates.snapshot(target, now=NOW-1000)["state"], "unavailable")

    def test_admin_only_catalog(self):
        self.assertIn("updates.view", ADMIN_ONLY)
        self.assertTrue(role_allowed("admin","updates.view"))
        for role in ("manager","operator","viewer","invalid"):
            self.assertFalse(role_allowed(role,"updates.view"))

    def test_template(self):
        from jinja2 import ChoiceLoader, DictLoader, Environment, FileSystemLoader, StrictUndefined, select_autoescape
        root = Path(__file__).resolve().parents[1] / "src/conasems/mensageria/admin/templates"
        env = Environment(loader=ChoiceLoader([DictLoader({
            "base.html":"{% block content %}{% endblock %}",
            "components/admin_tabs.html":""
        }), FileSystemLoader(root)]), undefined=StrictUndefined, autoescape=select_autoescape())
        env.filters.update(local_datetime=str, br_integer=str)
        template = env.get_template("users/package_updates.html")
        updates.publish(self.data(), self.path)
        html = template.render(data=updates.snapshot(self.path, now=NOW))
        self.assertIn("curl", html)
        self.assertIn("Sem atualizações encontradas", html)
        self.assertIn("Consulta indisponível", html)
        self.assertIn("Tempo limite", html)
        self.assertIn("Nenhuma consulta registrada", template.render(data={"state":"uninitialized"}))
        self.assertIn("Não foi possível ler", template.render(data={"state":"unavailable"}))


class HttpTests(unittest.TestCase):
    def test_only_active_admin_can_read_and_no_post(self):
        from flask import Flask, Blueprint
        from flask_login import LoginManager, UserMixin
        from conasems.mensageria.admin.views import package_updates as view
        app = Flask(__name__)
        app.secret_key = "synthetic-test"
        lm = LoginManager(app)

        class User(UserMixin):
            def __init__(self, role):
                self.id = self.role = role
                self.session_version = 1

        @lm.user_loader
        def user(role):
            return User(role)

        bp = Blueprint("admin", __name__)
        view.register_package_updates(bp)
        app.register_blueprint(bp)
        client = app.test_client()
        url = "/administracao/atualizacoes"
        with patch.object(view, "get_connection") as get, \
             patch.object(view, "administrator", return_value={"session_version":1}) as actor, \
             patch.object(view.package_updates, "snapshot", return_value={"state":"uninitialized"}) as snap, \
             patch.object(view, "render_template", return_value="ok"):
            self.assertEqual(client.get(url).status_code, 401)
            for role in ("manager","operator","viewer"):
                with client.session_transaction() as session:
                    session["_user_id"] = role
                    session["_fresh"] = True
                self.assertEqual(client.get(url).status_code, 403)
            get.assert_not_called()
            snap.assert_not_called()
            with client.session_transaction() as session:
                session["_user_id"] = "admin"
                session["_fresh"] = True
            self.assertEqual(client.get(url).status_code, 200)
            actor.return_value = {"session_version":2}
            self.assertEqual(client.get(url).status_code, 403)
            self.assertEqual(client.post(url).status_code,405)
            self.assertEqual(client.post(url+"/consultar").status_code,403)
            actor.return_value={"session_version":1,"id":"admin","username":"admin"}
            with patch.object(view.AdminUserService,"audit") as audit, \
                 patch.object(view.updates_requests,"request_refresh",return_value="requested") as queue:
                self.assertEqual(client.post(url+"/consultar").status_code,303)
                queue.assert_called_once()
                audit.assert_called_once()
                for role in ("manager","operator","viewer"):
                    with client.session_transaction() as session:
                        session["_user_id"]=role
                        session["_fresh"]=True
                    self.assertEqual(client.post(url+"/consultar").status_code,403)
                queue.assert_called_once()
            self.assertEqual(snap.call_count,1)
