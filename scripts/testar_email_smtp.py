"""Suíte SMTP com transporte simulado; não abre socket nem usa dados reais."""
if __name__ == "__main__":
    from suporte_testes import executar_arquivo
    raise SystemExit(executar_arquivo(__file__))

import logging
import os
from pathlib import Path
import smtplib
import ssl
import tempfile
import unittest
from unittest.mock import patch

from conasems.mensageria.services import smtp_service as smtp


class FakeSMTP:
    def __init__(self):
        self.events = []
        self.offer_tls = True
        self.auth_error = None
        self.send_error = None
        self.quit_error = None
        self.refused = {}
        self.message = None
        self.tls_context = None

    def ehlo(self):
        self.events.append("ehlo")
        return 250, b"OK"

    def has_extn(self, name):
        return name == "starttls" and self.offer_tls

    def starttls(self, *, context):
        self.events.append("starttls")
        self.tls_context = context
        return 220, b"OK"

    def login(self, username, password):
        self.events.append("login")
        if self.auth_error:
            raise self.auth_error
        assert username == "mailer@example.test" and password == "MockSecret2026!"

    def send_message(self, message, *, from_addr, to_addrs):
        self.events.append("send")
        self.message = message
        self.envelope = from_addr, to_addrs
        if self.send_error:
            raise self.send_error
        return self.refused

    def quit(self):
        self.events.append("quit")
        if self.quit_error:
            raise self.quit_error

    def close(self):
        self.events.append("close")


class Tests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "smtp-password"
        smtp.store_password(self.path, "MockSecret2026!")
        self.env = dict(MENSAGERIA_SMTP_ENABLED="true", MENSAGERIA_SMTP_HOST="smtp.example.test",
                        MENSAGERIA_SMTP_USERNAME="mailer@example.test",
                        MENSAGERIA_SMTP_FROM="mailer@example.test",
                        MENSAGERIA_SMTP_PASSWORD_FILE=str(self.path))
        self.client = FakeSMTP()
        self.p1 = patch.object(smtp.smtplib, "SMTP_SSL", return_value=self.client)
        self.p2 = patch.object(smtp.smtplib, "SMTP", return_value=self.client)
        self.secure = self.p1.start()
        self.plain = self.p2.start()
        self.addCleanup(self.p1.stop)
        self.addCleanup(self.p2.stop)

    def service(self):
        return smtp.SMTPService(smtp.SMTPConfig.from_env(self.env))

    def test_disabled_and_status_offline(self):
        self.assertEqual(smtp.SMTPService(smtp.SMTPConfig.from_env({})).status()["habilitado"], False)
        with self.assertRaises(smtp.EmailError):
            smtp.SMTPService(smtp.SMTPConfig.from_env({})).verify()
        self.assertTrue(self.service().status()["credencial_privada"])
        self.secure.assert_not_called()
        self.plain.assert_not_called()

    def test_required_tls_and_matching_sender(self):
        for key, value in (("TLS", "none"), ("FROM", "other@example.test"),
                           ("TIMEOUT", "300"), ("PORT", "0"), ("HOST", "host/path"),
                           ("USERNAME", "user@example.test,other@example.test")):
            with self.subTest(key=key):
                with self.assertRaises(smtp.EmailError):
                    smtp.SMTPConfig.from_env(dict(self.env, **{"MENSAGERIA_SMTP_"+key:value}))
        self.secure.assert_not_called()
        self.plain.assert_not_called()

    def test_private_password(self):
        self.assertEqual(self.path.stat().st_mode & 0o777, 0o600)
        with self.assertRaises(smtp.EmailError):
            smtp.store_password(self.path, "new")
        self.assertEqual(smtp.read_password(self.path), "MockSecret2026!")
        self.path.chmod(0o640)
        with self.assertRaises(smtp.EmailError):
            self.service().verify()
        self.path.chmod(0o600)
        linked = self.path.with_name("link")
        linked.symlink_to(self.path)
        with self.assertRaises(smtp.EmailError):
            smtp.read_password(linked)
        os.link(self.path, self.path.with_name("hardlink"))
        with self.assertRaises(smtp.EmailError):
            smtp.read_password(self.path)
        self.secure.assert_not_called()

    def test_tls_context_and_auth_without_send(self):
        self.assertEqual(self.service().verify(), {"autenticacao":"ok", "mensagem_enviada":False})
        self.assertEqual(self.client.events, ["ehlo","login","quit","close"])
        context = self.secure.call_args.kwargs["context"]
        self.assertTrue(context.check_hostname)
        self.assertEqual(context.verify_mode, ssl.CERT_REQUIRED)
        self.assertEqual(context.minimum_version, ssl.TLSVersion.TLSv1_2)
        self.plain.assert_not_called()

    def test_starttls_auth_order(self):
        self.env.update(MENSAGERIA_SMTP_TLS="starttls", MENSAGERIA_SMTP_PORT="587")
        self.service().verify()
        self.assertEqual(self.client.events, ["ehlo","starttls","ehlo","login","quit","close"])
        self.assertTrue(self.client.tls_context.check_hostname)
        self.secure.assert_not_called()

    def test_no_starttls_no_login(self):
        self.env["MENSAGERIA_SMTP_TLS"] = "starttls"
        self.client.offer_tls = False
        with self.assertRaisesRegex(smtp.EmailError, "STARTTLS"):
            self.service().verify()
        self.assertEqual(self.client.events, ["ehlo","close"])

    def test_invalid_certificate_no_fallback(self):
        self.secure.side_effect = ssl.SSLCertVerificationError("private marker")
        with self.assertRaises(smtp.EmailError) as caught:
            self.service().verify()
        self.assertEqual(caught.exception.code, "tls")
        self.assertNotIn("private marker", str(caught.exception))
        self.plain.assert_not_called()

    def test_authentication_failure_sanitized(self):
        self.client.auth_error = smtplib.SMTPAuthenticationError(535, b"MockSecret2026!")
        with self.assertRaises(smtp.EmailError) as caught:
            self.service().verify()
        self.assertEqual(caught.exception.code, "autenticacao")
        self.assertNotIn("MockSecret", str(caught.exception))
        self.assertNotIn("send", self.client.events)

    def test_message_and_log_privacy(self):
        with self.assertLogs(smtp.logger, logging.INFO) as logs:
            result = self.service().send("recipient@example.test", "Olá", "Corpo particular")
        self.assertEqual(result["status"], "aceito")
        self.assertEqual(str(self.client.message["Message-ID"]), result["message_id"])
        self.assertEqual(self.client.envelope, ("mailer@example.test", ["recipient@example.test"]))
        self.assertIn("Corpo particular", self.client.message.get_content())
        self.assertIn("quoted-printable", str(self.client.message["Content-Transfer-Encoding"]))
        for private in ("recipient@example.test", "Corpo particular", "MockSecret"):
            self.assertNotIn(private, "\n".join(logs.output))

    def test_injection_and_multiple_recipients(self):
        for address, subject in (("a@example.test,b@example.test","Normal"),
                                 ("a@example.test","Normal\r\nBcc: b@example.test"),
                                 ("a@example.test\nBcc:b@example.test","Normal")):
            with self.subTest():
                with self.assertRaises(smtp.EmailError):
                    self.service().send(address, subject, "body")
        self.secure.assert_not_called()

    def test_explicit_refusal(self):
        self.client.send_error = smtplib.SMTPDataError(550, b"PRIVATE")
        with self.assertRaises(smtp.EmailError) as caught:
            self.service().send("recipient@example.test", "Test", "body")
        self.assertFalse(caught.exception.uncertain)
        self.assertEqual(caught.exception.code, "recusado")
        self.assertNotIn("PRIVATE", str(caught.exception))
        self.assertEqual(self.client.events.count("send"), 1)

    def test_uncertain_not_retried(self):
        self.client.send_error = smtplib.SMTPServerDisconnected("PRIVATE")
        with self.assertRaises(smtp.EmailError) as caught:
            self.service().send("recipient@example.test", "Test", "body")
        self.assertTrue(caught.exception.uncertain)
        self.assertEqual(self.client.events.count("send"), 1)
        self.secure.assert_called_once()
        self.assertNotIn("PRIVATE", str(caught.exception))

    def test_quit_failure_does_not_undo_acceptance(self):
        self.client.quit_error = smtplib.SMTPServerDisconnected("PRIVATE")
        result = self.service().send("recipient@example.test", "Test", "body")
        self.assertEqual(result["status"], "aceito")
        self.assertEqual(self.client.events.count("send"), 1)
        self.assertIn("close", self.client.events)
