"""Redefinição administrativa: SQLite real, MFA e sessões, sem SMTP externo."""
if __name__ == "__main__":
    from suporte_testes import executar_arquivo
    raise SystemExit(executar_arquivo(__file__))

import unittest
from unittest.mock import Mock
import testar_mfa as fixture
from conasems.mensageria.exceptions import MensageriaError
from conasems.mensageria.services.admin_sessions import SessionService
from conasems.mensageria.services import mfa, mfa_admin_reset as reset


class Tests(unittest.TestCase):
    # Reutiliza o fixture sem repetir os testes de MFA.
    setUp = fixture.Tests.setUp
    connect = fixture.Tests.connect
    audit = fixture.Tests.audit
    row = fixture.Tests.row
    write = fixture.Tests.write
    user = fixture.Tests.user
    start = fixture.Tests.start
    setup = fixture.Tests.setup

    def prepare(self):
        self.sessions = SessionService(self.audit, connect=self.connect, clock=lambda:self.time)
        admin, self.secret, _ = self.setup(1)
        target, self.old_secret, _ = self.setup(2)
        self.old_recovery = target["codes"][0]
        self.admin_token = self.sessions.issue(admin)
        self.target_token = self.sessions.issue(target)
        self.identity = "1:2:mfa"
        self.users = Mock()
        self.users.authenticate.return_value = self.user(1)
        self.write("UPDATE admin_users SET email='target@example.test' WHERE id=2")
        self.time += 30

    def perform(self, **overrides):
        args = dict(token=self.admin_token, identity=self.identity, target_id=2,
                    version=2, password="synthetic-password", code=mfa.totp(self.secret,self.time//30))
        args.update(overrides)
        return reset.reset(self.s,self.sessions,self.users,**args)

    def test_reset_and_reenrollment(self):
        self.prepare()
        result = self.perform()
        code = result["code"]
        self.assertEqual(result["expires_in"],900)
        self.assertTrue(result["notification_queued"])
        self.assertIsNone(self.sessions.validate(self.target_token,"2:2:mfa"))
        self.assertIsNotNone(self.sessions.validate(self.admin_token,self.identity))
        self.assertEqual(self.user(2)["session_version"],3)
        self.assertEqual(self.user(2)["password_hash"],"test-password-hash")
        self.assertEqual(self.s.status(2)[0]["recovery_count"],0)
        self.assertNotIn(code,self.row("SELECT digest FROM admin_mfa_resets WHERE user_id=2")[0])
        self.assertNotIn(code,str(self.row("SELECT GROUP_CONCAT(details) FROM admin_audit")[0]))
        self.assertNotIn(code,str(tuple(self.row("SELECT * FROM admin_mfa_reset_notices"))))
        token = self.start(2)
        secret = self.s.inspect(token)["secret"]
        otp = mfa.totp(secret,self.time//30)
        self.assertIsNone(self.s.finish(token,otp,self.old_recovery))
        self.assertTrue(self.s.finish(token,otp,code)["verified"])
        self.assertIsNone(self.s.finish(token,otp,code))
        self.assertFalse(self.s.status(2)[0]["reset_pending"])

    def test_authorization_and_stale_version(self):
        self.prepare()
        for overrides in (dict(target_id=1),dict(version=1),dict(token=self.target_token,identity="2:2:mfa"),
                          dict(target_id=3),dict(token="invalid")):
            with self.assertRaises(MensageriaError):
                self.perform(**overrides)
        self.write("UPDATE admin_users SET active=0 WHERE id=2")
        with self.assertRaises(MensageriaError):
            self.perform()
        self.assertEqual(self.user(2)["session_version"],2)

    def test_wrong_password_and_totp_lock(self):
        self.prepare()
        self.users.authenticate.return_value=None
        with self.assertRaises(MensageriaError):
            self.perform(password="wrong")
        self.users.authenticate.return_value=self.user(1)
        for _ in range(5):
            with self.assertRaises(MensageriaError):
                self.perform(code="invalid")
        self.assertIsNotNone(self.s.status(1)[0]["locked_until"])
        with self.assertRaises(MensageriaError):
            self.perform()
        self.assertEqual(self.user(2)["session_version"],2)

    def test_replay_and_repeat_pending(self):
        self.prepare()
        first=self.perform()["code"]
        with self.assertRaises(MensageriaError):
            self.perform(version=3)
        self.time += 30
        second=self.perform(version=3)["code"]
        self.assertNotEqual(first,second)
        self.assertEqual(self.user(2)["session_version"],4)

    def test_notice_no_secret_and_no_duplicate(self):
        self.prepare()
        code=self.perform()["code"]
        send=Mock(return_value={"status":"aceito"})
        self.assertEqual(reset.deliver_one(self.s,send),"sent")
        self.assertEqual(reset.deliver_one(self.s,send),"idle")
        send.assert_called_once()
        self.assertEqual(send.call_args.args[0],"target@example.test")
        self.assertNotIn(code,str(send.call_args))

    def test_notice_cancel_on_email_change(self):
        self.prepare()
        self.perform()
        self.write("UPDATE admin_users SET email='other@example.test' WHERE id=2")
        send=Mock()
        self.assertEqual(reset.deliver_one(self.s,send),"cancelled")
        send.assert_not_called()

    def test_notice_ambiguous_delivery_not_retried(self):
        self.prepare()
        self.perform()
        send=Mock(side_effect=RuntimeError())
        self.assertEqual(reset.deliver_one(self.s,send),"uncertain")
        self.assertEqual(reset.deliver_one(self.s,send),"idle")
        send.assert_called_once()
