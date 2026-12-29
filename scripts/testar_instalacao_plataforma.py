"""Testes de provisionamento: nenhuma chamada a apt, systemd, DNS ou cloud."""
if __name__=="__main__":
    from suporte_testes import executar_arquivo
    raise SystemExit(executar_arquivo(__file__))

import json
from pathlib import Path
import os
import tempfile
import unittest
from unittest.mock import patch
import instalar_plataforma as inst

PROJECT=Path(__file__).resolve().parents[1]


class Tests(unittest.TestCase):
    def test_environment_safe_defaults(self):
        model=(PROJECT/"deploy/.env.example").read_text()
        with patch.object(inst,"ROOT",Path("/opt/conasems.mensageria")):
            data=inst.new_env(model,"homologacao.example.org").decode()
            other=inst.new_env(model,"homologacao.example.org").decode()
        env=dict(x.split("=",1) for x in data.splitlines() if x and not x.startswith("#"))
        self.assertTrue(all(env[k]=="false" for k in inst.FLAGS))
        self.assertTrue(all(env[k]=="" for k in inst.META_EMPTY))
        self.assertGreaterEqual(len(env["MENSAGERIA_ADMIN_SECRET_KEY"]),64)
        self.assertNotEqual(data,other)
        self.assertEqual(env["MENSAGERIA_ALERTS_HEALTH_URL"],"https://homologacao.example.org/health")
        self.assertNotIn("beta.beat-ti.com.br",data)

    def test_env_rejects_unreviewed_or_duplicated_keys(self):
        sample="META_API_VERSION=v25.0\n"
        for corrupt in ("FLAG_NOVA=true\n","META_API_VERSION=v26.0\n","not syntax\n"):
            with self.assertRaises(inst.InstallError):
                inst.new_env(sample+corrupt,"homologacao.example.org")

    def test_domain_is_configuration_safe(self):
        for value in ("https://abc.com/","abc.com;","a.com\nserver","127.0.0.1","-a.com","local","ABC.com"):
            with self.assertRaises(inst.InstallError): inst.domain_value(value)
        self.assertEqual(inst.domain_value("mensageria.beat-ti.com.br"),"mensageria.beat-ti.com.br")

    def test_http_initial_gate(self):
        text=inst.nginx_text("homologacao.example.org").decode()
        self.assertIn("listen 80;",text)
        self.assertIn("return 503;",text)
        self.assertIn("location ^~ /.well-known/acme-challenge/",text)
        self.assertNotIn("proxy_pass",text)
        self.assertNotIn("listen 443",text)

    def test_https_preserves_login_and_upload_limits(self):
        text=inst.nginx_text("homologacao.example.org",True).decode()
        self.assertIn("ssl_protocols TLSv1.2 TLSv1.3",text)
        self.assertIn("return 308 https://homologacao.example.org",text)
        self.assertIn("limit_req_status 429",text)
        self.assertIn("client_max_body_size 16k",text)
        self.assertEqual(text.count("client_max_body_size 55m"),2)
        self.assertIn("proxy_set_header X-Forwarded-For $remote_addr;",text)
        self.assertNotIn("$proxy_add_x_forwarded_for",text)
        self.assertIn("server_name homologacao.example.org;",text)
        self.assertNotIn("conasemsmensageria.lflr.com.br",text)

    def test_monitor_sqlite_permissions_and_units(self):
        with patch.object(inst,"ROOT",PROJECT):
            for name in inst.UNITS:
                data=inst.unit_source(name)
                self.assertTrue(data)
                if name.endswith(".service") and name not in inst.APT_UNITS:
                    self.assertIn(b"User=mensageria",data)
                    self.assertIn(b"Group=mensageria",data)
            monitor=inst.unit_source(inst.PREFIX+"-monitor.service").decode()
            updates=inst.unit_source(inst.PREFIX+"-updates.service").decode()
            timer=inst.unit_source(inst.PREFIX+"-updates.timer").decode()
        self.assertIn("StateDirectory=conasems-mensageria-updates",updates)
        self.assertIn("ProtectSystem=strict",updates)
        self.assertNotIn("EnvironmentFile=",updates)
        self.assertIn("OnCalendar=*-*-* 07:00:00",timer)
        for line in ("ProtectSystem=strict",
                     "ReadWritePaths=/opt/conasems.mensageria/data",
                     "ReadOnlyPaths=/opt/conasems.mensageria/data/mensageria.db",
                     "InaccessiblePaths=-/opt/conasems.mensageria/data/.admin_mfa.key"):
            self.assertIn(line,monitor)
        self.assertEqual(len(inst.TIMERS),9)
        self.assertEqual(len(inst.SERVICES),12)
        self.assertIn(inst.PREFIX+"-updates.path",inst.UNITS)
        name=inst.PREFIX+"-updates.path"
        valid=(PROJECT/"deploy/systemd"/name).read_bytes()
        with patch.object(inst,"secure_read",return_value=valid):
            self.assertEqual(inst.unit_source(name),valid)
        with patch.object(inst,"secure_read",return_value=valid.replace(b"updates.service",b"apt-update.service")):
            with self.assertRaises(inst.InstallError):
                inst.unit_source(name)

    def test_apt_units_exact_root_allowlist(self):
        for name, source in inst.APT_UNITS.items():
            valid=(PROJECT/"deploy/systemd"/name).read_bytes()
            self.assertEqual(valid,source.encode())
            with patch.object(inst,"secure_read",return_value=valid):
                self.assertEqual(inst.unit_source(name),valid)
            for invalid in (valid+b"\nExecStartPost=/bin/true\n",
                            valid.replace(b"apt-get",b"apt").replace(b"00:00:00",b"01:00:00")):
                with patch.object(inst,"secure_read",return_value=invalid):
                    with self.assertRaises(inst.InstallError):
                        inst.unit_source(name)
        service=inst.APT_UNITS[inst.PREFIX+"-apt-update.service"]
        self.assertIn("User=root",service)
        self.assertIn("apt-get --error-on=any update",service)
        self.assertNotIn("/opt/",service)
        self.assertNotIn("EnvironmentFile=",service)
        self.assertNotIn("upgrade",service)
        self.assertIn("Persistent=true",inst.APT_UNITS[inst.PREFIX+"-apt-update.timer"])

    def test_monitor_boot_wait_only_exact_command(self):
        name = inst.PREFIX+"-monitor.service"
        valid = (PROJECT/"deploy/systemd"/name).read_bytes()
        worker = (PROJECT/"deploy/systemd"/(inst.PREFIX+"-worker.service")).read_bytes()
        pre = next(line for line in valid.splitlines() if line.startswith(b"ExecStartPre="))
        with patch.object(inst,"secure_read",return_value=valid):
            self.assertIn(pre,inst.unit_source(name))
        for invalid in (valid.replace(pre,b"ExecStartPre=/bin/true"),
                        valid.replace(pre,b""),
                        valid + b"\nExecCondition=/bin/true\n"):
            with patch.object(inst,"secure_read",return_value=invalid):
                with self.assertRaises(inst.InstallError):
                    inst.unit_source(name)
        with patch.object(inst,"secure_read",return_value=worker+b"\n"+pre+b"\n"):
            with self.assertRaises(inst.InstallError):
                inst.unit_source(inst.PREFIX+"-worker.service")

    def test_provisioned_auditor_is_private_and_blocks_existing(self):
        self.assertIn(inst.AUDIT_VENV,inst.BLOCKED_PATHS)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            venv = root/"venv"
            venv.mkdir()
            target = root/"outside"
            target.write_text("keep")
            target.chmod(0o600)
            (venv/"python").symlink_to(target)
            executable = venv/"tool"
            executable.write_text("tool")
            executable.chmod(0o700)
            ordinary = venv/"package.py"
            ordinary.write_text("package")
            ordinary.chmod(0o600)
            with patch.object(inst.os,"chown") as chown:
                inst.grant_venv_read(venv,1000,1001)
            self.assertEqual(venv.stat().st_mode & 0o7777,0o2750)
            self.assertEqual(executable.stat().st_mode & 0o777,0o750)
            self.assertEqual(ordinary.stat().st_mode & 0o777,0o640)
            self.assertEqual(target.stat().st_mode & 0o777,0o600)
            self.assertNotIn(target,[call.args[0] for call in chown.call_args_list])

    def test_block_existing_installation(self):
        with patch.object(inst,"ensure_root"),patch.object(inst,"plan",return_value={
            "pode_instalar":False,"bloqueios":["banco existente"]}),patch.object(inst,"cmd") as cmd:
            with self.assertRaises(inst.InstallError):
                inst.install("homologacao.example.org","mantenedor")
            cmd.assert_not_called()

    def test_plan_never_installs(self):
        with patch.object(inst,"conflicts",return_value=[".env existente"]), \
             patch.object(inst,"validate_checkout",return_value="a"*40), \
             patch.object(inst,"os_release",return_value={"ID":"debian","VERSION_ID":"13"}), \
             patch.object(inst,"cmd") as cmd:
            result=inst.plan("homologacao.example.org","mantenedor")
            self.assertFalse(result["pode_instalar"])
            self.assertTrue(result["nenhuma_alteracao"])
            self.assertFalse(result["saidas_habilitadas"])
            self.assertEqual(result["servicos_a_iniciar"],[inst.WEB])
            cmd.assert_not_called()

    def test_exclusive_write_preserves_existing(self):
        with tempfile.TemporaryDirectory() as tmp:
            target=Path(tmp)/"config"
            inst.atomic(target,b"first",0o600,new=True)
            with self.assertRaises(inst.InstallError):
                inst.atomic(target,b"second",new=True)
            self.assertEqual(target.read_bytes(),b"first")
            self.assertEqual(target.stat().st_mode&0o777,0o600)
            link=Path(tmp)/"link"
            link.symlink_to(target)
            with self.assertRaises(inst.InstallError):
                inst.atomic(link,b"second",new=True)
            self.assertEqual(target.read_bytes(),b"first")

    def test_dns_must_point_to_this_server_and_ipv4(self):
        local=[{"addr_info":[{"scope":"global","local":"8.8.8.8"}]}]
        with patch.object(inst.socket,"getaddrinfo",return_value=[(None,None,None,None,("8.8.8.8",80))]):
            self.assertEqual(inst.public_addresses("homologacao.example.org",local),["8.8.8.8"])
        with patch.object(inst.socket,"getaddrinfo",return_value=[(None,None,None,None,("1.1.1.1",80))]):
            with self.assertRaises(inst.InstallError):
                inst.public_addresses("homologacao.example.org",local)

    def test_public_recipient_never_starts_upload(self):
        with tempfile.TemporaryDirectory() as tmp:
            base=Path(tmp); dest=base/"etc";dest.mkdir()
            key=base/"public.txt"; key.write_text("age1"+"q"*58+"\n")
            with patch.object(inst,"CONF",dest),patch.object(inst,"ensure_root"), \
                 patch.object(inst,"read_state",return_value={"fase":"instalada_local"}), \
                 patch.object(inst,"cmd") as cmd:
                inst.configure_backups(key,None)
                self.assertEqual((dest/"backup-recipients.txt").read_bytes(),key.read_bytes())
                cmd.assert_not_called()
                with self.assertRaises(inst.InstallError):
                    inst.configure_backups(key,None)

    def test_reject_private_age_key(self):
        with tempfile.TemporaryDirectory() as tmp:
            base=Path(tmp); key=base/"private";key.write_text("SYNTHETIC-PRIVATE-IDENTITY")
            with patch.object(inst,"CONF",base),patch.object(inst,"ensure_root"), \
                 patch.object(inst,"read_state",return_value={"fase":"instalada_local"}):
                with self.assertRaises(inst.InstallError):
                    inst.configure_backups(key,None)
            self.assertFalse((base/"backup-recipients.txt").exists())
