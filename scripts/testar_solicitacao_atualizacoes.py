"""Fila assíncrona com arquivos temporários, sem executar consultas externas."""
if __name__=="__main__":
    from suporte_testes import executar_arquivo
    raise SystemExit(executar_arquivo(__file__))

import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock
from conasems.mensageria.services import updates_requests as q
from conasems.mensageria.services import package_updates as u

class Tests(unittest.TestCase):
    def setUp(self):
        d=tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.root=Path(d.name)
        self.now=1800000000
    def test_queue_coalescence_and_cooldown(self):
        self.assertEqual(q.request_refresh(self.root,self.now),"requested")
        pending=self.root/"request.pending"
        os.utime(pending,(self.now,self.now))
        self.assertEqual(q.request_refresh(self.root,self.now),"queued")
        def collect():
            self.assertFalse(pending.exists())
            self.assertEqual(q.request_refresh(self.root,self.now),"running")
            return {"result":"ok"}
        publish=Mock()
        q.execute(collect,publish,lambda _:False,self.root,lambda:self.now)
        publish.assert_called_once_with({"result":"ok"})
        self.assertEqual(q.status(self.root,self.now),"cooldown")
        self.assertEqual(q.request_refresh(self.root,self.now+299),"cooldown")
        self.assertEqual(q.request_refresh(self.root,self.now+300),"requested")
    def test_error_and_crash(self):
        q.execute(lambda: {},lambda _:None,lambda _:True,self.root,lambda:self.now)
        self.assertEqual(q.status(self.root,self.now),"error_wait")
        self.assertEqual(q.status(self.root,self.now+300),"error")
        with self.assertRaises(RuntimeError):
            q.execute(Mock(side_effect=RuntimeError),Mock(),lambda _:False,self.root,lambda:self.now)
        self.assertEqual(q.status(self.root,self.now),"error_wait")
        u.publish({"state":"running","at":self.now},self.root/"run.json")
        self.assertEqual(q.status(self.root,self.now+1501),"interrupted")
        self.assertEqual(q.request_refresh(self.root,self.now+1501),"requested")
    def test_delayed_and_invalid(self):
        self.assertEqual(q.request_refresh(self.root,self.now),"requested")
        pending=self.root/"request.pending"
        os.utime(pending,(self.now,self.now))
        self.assertEqual(q.status(self.root,self.now+121),"delayed")
        pending.unlink()
        pending.symlink_to(self.root/"outside")
        self.assertEqual(q.request_refresh(self.root,self.now),"unavailable")
        pending.unlink()
        (self.root/"request.lock").unlink()
        (self.root/"request.lock").symlink_to(self.root/"outside")
        self.assertEqual(q.request_refresh(self.root,self.now),"unavailable")
        self.assertFalse((self.root/"outside").exists())
    def test_serialized_execution(self):
        with q._lock(self.root):
            self.assertEqual(q.request_refresh(self.root),"running")
            with self.assertRaises(BlockingIOError):
                with q._lock(self.root):
                    self.fail("lock não exclusivo")
