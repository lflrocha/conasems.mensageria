"""Testes isolados de textos internos e indicadores, sem acesso à produção."""

# Entrada padronizada: instala as proteções antes de importar a aplicação.
if __name__ == "__main__":
    from suporte_testes import executar_arquivo
    raise SystemExit(executar_arquivo(__file__))

import sqlite3
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

from conasems.mensageria.services import inbox_tools as tools
from conasems.mensageria.inbox_tools_schema import DDL
from conasems.mensageria.inbox_schema import DDL as READS
from conasems.mensageria.inbox_workflow_schema import DDL as WORKFLOW

class Tests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path=Path(self.tmp.name)/"test.db"
        self.addCleanup(patch.stopall)
        patch.object(tools,"get_connection",self.connect).start()
        c=self.connect()
        c.executescript("""
        CREATE TABLE contacts(id INTEGER PRIMARY KEY);
        CREATE TABLE admin_users(id INTEGER PRIMARY KEY,username TEXT,name TEXT,role TEXT,active INTEGER);
        CREATE TABLE admin_audit(id INTEGER PRIMARY KEY,user_id INTEGER,username TEXT,action TEXT,
          outcome TEXT,ip_address TEXT,details TEXT,created_at TEXT);
        CREATE TABLE messages(id INTEGER PRIMARY KEY AUTOINCREMENT,contact_id INTEGER,direction TEXT,
          message_type TEXT,created_at TEXT);
        CREATE TABLE inbox_replies(token TEXT PRIMARY KEY,contact_id INTEGER,user_id INTEGER,
          status TEXT,created_at TEXT,updated_at TEXT);
        INSERT INTO contacts VALUES(1),(2),(3);
        INSERT INTO admin_users VALUES(1,'admin','Admin','admin',1),(2,'gestor','Gestor','manager',1),
          (3,'op','Operador','operator',1),(4,'off','Inativo','manager',0);
        """)
        c.executescript(READS+WORKFLOW+DDL)
        c.executescript(DDL)
        c.close()

    def connect(self):
        c=sqlite3.connect(self.path)
        c.row_factory=sqlite3.Row
        c.execute("PRAGMA foreign_keys=ON")
        self.addCleanup(c.close)
        return c

    def create(self,title="Acesso",body="Olá!\nConfira o AVA.",user=1):
        return tools.change_quick(user,"create",title=title,body=body)

    def test_create_edit_archive_restore(self):
        item=self.create(user=2)
        c=self.connect()
        self.assertEqual(tools.quick_list(c,True)[0]["body"],"Olá!\nConfira o AVA.")
        tools.change_quick(1,"edit",item,1,"Acesso ao curso","Texto atualizado")
        tools.change_quick(2,"archive",item,2)
        self.assertEqual(tools.quick_list(c,True),[])
        self.assertEqual(tools.quick_list(c)[0]["active"],0)
        tools.change_quick(1,"restore",item,3)
        self.assertEqual(tools.quick_list(c,True)[0]["version"],4)
        self.assertEqual(c.execute("SELECT COUNT(*) FROM admin_audit").fetchone()[0],4)
        self.assertEqual(c.execute("SELECT COUNT(*) FROM messages").fetchone()[0],0)

    def test_permissions_and_validation(self):
        with self.assertRaises(PermissionError): self.create(user=3)
        with self.assertRaises(PermissionError): self.create(user=4)
        with self.assertRaises(ValueError): self.create(body=" ")
        with self.assertRaises(ValueError): self.create(body="x"*4097)
        self.create("Orientação")
        with self.assertRaises(ValueError): self.create("ORIENTAÇÃO")

    def test_stale_and_audit_rollback(self):
        item=self.create()
        tools.change_quick(1,"edit",item,1,"Novo","Texto")
        with self.assertRaises(ValueError): tools.change_quick(2,"archive",item,1)
        c=self.connect()
        with c: c.execute("CREATE TRIGGER reject_audit BEFORE INSERT ON admin_audit BEGIN SELECT RAISE(ABORT,'audit'); END;")
        with self.assertRaises(sqlite3.IntegrityError): tools.change_quick(1,"archive",item,2)
        self.assertEqual(tools.quick_list(c,True)[0]["version"],2)

    def test_metrics_and_latency(self):
        c=self.connect()
        # hoje local começa às 03:00 UTC; uma entrada anterior não integra o volume.
        with c:
            c.executemany("INSERT INTO messages(contact_id,direction,message_type,created_at) VALUES(?,?,?,?)",[
                (1,"inbound","text","2026-12-15T02:59:00+00:00"),
                (1,"inbound","text","2026-12-15T03:00:00+00:00"),
                (1,"inbound","text","2026-12-15T03:02:00+00:00"),
                (1,"outbound","template","2026-12-15T03:03:00+00:00"),
                (2,"inbound","reaction","2026-12-16T12:00:00+00:00"),
                (1,"inbound","text","2026-12-17T12:00:00+00:00"),
            ])
            c.executemany("INSERT INTO inbox_replies VALUES(?,?,?,?,?,?)",[
                ("a",1,1,"accepted","2026-12-15T03:04:00+00:00","2026-12-15T03:04:02+00:00"),
                ("b",1,2,"accepted","2026-12-15T03:06:00+00:00","2026-12-15T03:06:02+00:00"),
                ("c",1,1,"accepted","2026-12-17T12:04:00+00:00","2026-12-17T12:04:02+00:00"),
                ("d",2,1,"uncertain","2026-12-17T12:04:00+00:00","2026-12-17T12:04:02+00:00"),
                ("e",2,2,"accepted","2026-12-18T12:00:00+00:00","2026-12-18T12:00:02+00:00"),
            ])
            c.executemany("INSERT INTO admin_audit(user_id,action,outcome,created_at) VALUES(?,?,?,?)",[
                (2,"inbox.workflow.resolve","success","2026-12-17T12:00:00+00:00"),
                (2,"inbox.workflow.resolve","success","2026-12-18T12:00:00+00:00"),
                (1,"inbox.workflow.resolve","failure","2026-12-18T12:00:00+00:00"),
            ])
        data=tools.indicators(c,1,7,datetime(2026,12,21,18,tzinfo=timezone.utc))
        self.assertEqual(data["received"],4)
        self.assertEqual(data["contacts"],2)
        self.assertEqual(data["accepted"],4)
        self.assertEqual(data["answered"],2)
        self.assertEqual(data["resolutions"],2)
        self.assertEqual(data["samples"],2) # reação e resposta repetida não entram
        self.assertAlmostEqual(data["average_seconds"],180,places=2)
        self.assertEqual(data["duration"],"3min")
        self.assertEqual(data["uncertain"],1)
        self.assertEqual(data["queue"]["open"],2)
        self.assertEqual(sum(p["replies"] for p in data["people"]),4)
        self.assertEqual(sum(p["resolutions"] for p in data["people"]),2)

    def test_empty_period(self):
        c=self.connect()
        data=tools.indicators(c,1,30,datetime(2026,12,21,18,tzinfo=timezone.utc))
        self.assertEqual(data["duration"],"—")
        self.assertEqual(data["people"],[])
        self.assertEqual(data["received"],0)
        with self.assertRaises(ValueError): tools.period(8)

