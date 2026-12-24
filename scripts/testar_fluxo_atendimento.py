"""Testa fila de atendimento em SQLite temporário, sem envios ou banco real."""

# Entrada padronizada: instala as proteções antes de importar a aplicação.
if __name__ == "__main__":
    from suporte_testes import executar_arquivo
    raise SystemExit(executar_arquivo(__file__))

import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from conasems.mensageria import inbox_workflow_schema
from conasems.mensageria.services import inbox_workflow as flow
from conasems.mensageria.inbox_schema import DDL as READS

class Tests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path=Path(self.tmp.name)/"test.db"
        self.patcher=patch.object(flow,"get_connection",self.connect)
        self.patcher.start()
        self.addCleanup(self.patcher.stop)
        c=self.connect()
        c.executescript("""
        CREATE TABLE contacts(id INTEGER PRIMARY KEY,name TEXT,phone TEXT,wa_id TEXT);
        CREATE TABLE admin_users(id INTEGER PRIMARY KEY,name TEXT,username TEXT,role TEXT,active INTEGER);
        CREATE TABLE admin_audit(id INTEGER PRIMARY KEY,user_id INTEGER,username TEXT,action TEXT,
          outcome TEXT,ip_address TEXT,details TEXT,created_at TEXT);
        CREATE TABLE messages(id INTEGER PRIMARY KEY AUTOINCREMENT,
          contact_id INTEGER,direction TEXT,message_type TEXT,template_name TEXT,body TEXT,
          status TEXT,event_at TEXT,created_at TEXT,wamid TEXT UNIQUE,payload TEXT);
        INSERT INTO contacts VALUES(1,'Maria','55111','55111'),(2,'João','55222','55222'),(3,'Só envio','55333','55333');
        INSERT INTO admin_users VALUES(1,'Admin','admin','admin',1),(2,'Operador A','a','operator',1),
          (3,'Operador B','b','operator',1),(4,'Consulta','c','viewer',1),(5,'Inativo','d','operator',0),
          (6,'Gestor','g','manager',1);
        """)
        c.executescript(READS+inbox_workflow_schema.DDL)
        c.executescript(inbox_workflow_schema.DDL)
        c.close()
        self.add(1,"inbound","a1")
        self.add(2,"inbound","b1")
        self.add(3,"outbound","c1")

    def connect(self):
        c=sqlite3.connect(self.path)
        c.row_factory=sqlite3.Row
        c.execute("PRAGMA foreign_keys=ON")
        self.addCleanup(c.close)
        return c

    def add(self,contact,direction,wamid):
        c=self.connect()
        with c:
            c.execute("""INSERT OR IGNORE INTO messages(contact_id,direction,message_type,body,status,event_at,created_at,wamid)
             VALUES(?,?,'text','Olá',?,'2026-12-21T12:00:00+00:00','2026-12-21T12:00:00+00:00',?)""",
             (contact,direction,"received" if direction=="inbound" else "sent",wamid))
        c.close()

    def get(self, contact=1):
        c=self.connect()
        try: return flow.state(c,contact)
        finally: c.close()

    def change(self,action,user=1,contact=1,assigned=None,snapshot=None):
        s=snapshot or self.get(contact)
        return flow.change(contact,action,s["version"],s["watermark"],user,assigned)

    def test_existing_and_counts(self):
        c=self.connect()
        self.assertEqual(flow.counts(c,2),{"open":2,"resolved":0,"unassigned":2,"mine":0})
        self.assertEqual(self.get(3)["workflow_status"],"none")
        self.assertEqual(flow.listing(c,mode="all")["total"],3)
        self.assertEqual(flow.listing(c,status="open")["total"],2)
        self.assertEqual(flow.listing(c,search="%")["total"],0)
        self.assertEqual(flow.listing(c,search="João")["total"],1)
        self.assertEqual(flow.listing(c,status="resolved")["total"],0)
        c.close()

    def test_assign_and_filter(self):
        self.change("take",user=2)
        c=self.connect()
        self.assertEqual(flow.counts(c,2)["mine"],1)
        self.assertEqual(flow.listing(c,owner="mine",user_id=2)["rows"][0]["owner_name"],"Operador A")
        self.assertEqual(flow.listing(c,owner="unassigned")["total"],1)
        c.close()
        self.change("assign",user=6,assigned=3)
        self.assertEqual(self.get()["owner_id"],3)
        self.change("release",user=3)
        self.assertIsNone(self.get()["owner_id"])

    def test_permission_and_invalid_target(self):
        with self.assertRaises(PermissionError): self.change("take",user=4)
        with self.assertRaises(PermissionError): self.change("take",user=5)
        with self.assertRaises(PermissionError): self.change("resolve",user=2)
        with self.assertRaises(PermissionError): self.change("take",contact=3)
        with self.assertRaises(ValueError): self.change("assign",assigned=4)
        with self.assertRaises(ValueError): self.change("assign",assigned=5)
        self.change("take",user=2)
        with self.assertRaises(PermissionError): self.change("take",user=3)
        with self.assertRaises(PermissionError): self.change("release",user=3)
        with self.assertRaises(PermissionError): self.change("assign",user=2,assigned=3)

    def test_resolution_and_auto_reopen(self):
        self.change("take",user=2)
        self.change("resolve",user=2)
        self.assertEqual(self.get()["workflow_status"],"resolved")
        self.add(1,"outbound","a2")
        self.add(1,"inbound","a1")
        self.assertEqual(self.get()["workflow_status"],"resolved")
        self.add(1,"inbound","a3")
        self.assertEqual(self.get()["workflow_status"],"open")
        self.assertEqual(self.get()["owner_id"],2)
        self.change("resolve",user=2)
        self.change("reopen",user=2)
        self.assertEqual(self.get()["workflow_status"],"open")

    def test_stale_concurrent_actions(self):
        s=self.get()
        self.change("take",user=2,snapshot=s)
        with self.assertRaises(ValueError): self.change("take",user=3,snapshot=s)
        s=self.get()
        self.add(1,"inbound","new")
        with self.assertRaises(ValueError): self.change("resolve",user=2,snapshot=s)
        self.assertEqual(self.get()["workflow_status"],"open")

    def test_inactive_assignee(self):
        self.change("take",user=2)
        c=self.connect()
        with c: c.execute("UPDATE admin_users SET active=0 WHERE id=2")
        c.close()
        self.assertIsNone(self.get()["owner_id"])
        self.change("take",user=3)
        self.assertEqual(self.get()["owner_id"],3)

    def test_audit_atomic_and_independent(self):
        self.change("resolve")
        c=self.connect()
        self.assertEqual(c.execute("SELECT action FROM admin_audit").fetchone()[0],"inbox.workflow.resolve")
        self.assertEqual(c.execute("SELECT COUNT(*) FROM inbox_message_reads").fetchone()[0],0)
        self.assertEqual(c.execute("SELECT status FROM messages WHERE wamid='a1'").fetchone()[0],"received")
        with c:
            c.execute("CREATE TRIGGER reject_audit BEFORE INSERT ON admin_audit BEGIN SELECT RAISE(ABORT,'audit'); END;")
        c.close()
        with self.assertRaises(sqlite3.IntegrityError): self.change("reopen")
        self.assertEqual(self.get()["workflow_status"],"resolved")

