"""Testes de atendimento em SQLite temporário, nunca no banco de produção."""

# Entrada padronizada: instala as proteções antes de importar a aplicação.
if __name__ == "__main__":
    from suporte_testes import executar_arquivo
    raise SystemExit(executar_arquivo(__file__))

import os
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from conasems.mensageria.inbox_schema import DDL
from conasems.mensageria.services import inbox


class InboxTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name)/"test.db"
        self.patcher=patch.object(inbox,"get_connection",self.connection)
        self.patcher.start()
        self.addCleanup(self.patcher.stop)
        with self.connection() as c:
            c.executescript("""
                CREATE TABLE contacts(id INTEGER PRIMARY KEY,name TEXT,phone TEXT,wa_id TEXT);
                CREATE TABLE messages(id INTEGER PRIMARY KEY AUTOINCREMENT,
                    contact_id INTEGER,direction TEXT,message_type TEXT,template_name TEXT,
                    body TEXT,status TEXT,event_at TEXT,created_at TEXT,wamid TEXT UNIQUE,payload TEXT);
                CREATE TABLE admin_users(id INTEGER PRIMARY KEY);
                CREATE TABLE admin_audit(id INTEGER PRIMARY KEY,user_id INTEGER,username TEXT,
                    action TEXT,outcome TEXT,ip_address TEXT,details TEXT,created_at TEXT);
                INSERT INTO contacts VALUES(1,'Maria','55111','55111'),(2,'João','55222','55222'),
                    (3,'Sem resposta','55333','55333');
                INSERT INTO admin_users VALUES(1),(2);
            """)
            c.executescript(DDL)
            c.executescript(DDL)
        self.add(1,"outbound","sent")
        self.add(1,"inbound","received")
        self.add(1,"inbound","received")
        self.add(2,"inbound","received")
        self.add(3,"outbound","read")

    def connection(self):
        c=sqlite3.connect(self.path)
        c.row_factory=sqlite3.Row
        c.execute("PRAGMA foreign_keys=ON")
        self.addCleanup(c.close)
        return c

    def add(self,contact,direction,status,body="<script>alert(1)</script>"):
        with self.connection() as c:
            cur=c.execute("""INSERT INTO messages(contact_id,direction,status,body,event_at,created_at)
                    VALUES(?,?,?,?,'2026-12-18T12:00:00+00:00','2026-12-18T12:00:00+00:00')""",
                    (contact,direction,status,body))
            return cur.lastrowid

    def mark(self,action,watermark,contact=1,user=1):
        return inbox.set_read_state(contact,action,watermark,user,"operador",None)

    def test_filters_and_count(self):
        with self.connection() as c:
            self.assertEqual(inbox.unread_counts(c),{"messages":3,"conversations":2})
            self.assertEqual(inbox.conversations(c)["total"],2)
            self.assertEqual(inbox.conversations(c,mode="all")["total"],3)
            self.assertEqual(inbox.conversations(c,mode="unread")["total"],2)
            self.assertEqual(inbox.conversations(c,mode="read")["total"],0)
            self.assertEqual(inbox.conversations(c,search="55111")["total"],1)
            self.assertEqual(inbox.conversations(c,search="%")["total"],0)
            self.assertEqual(inbox.thread(c,1)["watermark"],3)
            self.assertEqual(len(inbox.thread(c,1)["messages"]),3)
            self.assertIsNone(inbox.thread(c,999))

    def test_shared_read_and_audit(self):
        self.assertEqual(self.mark("read",3),2)
        self.assertEqual(self.mark("read",3,user=2),0)
        with self.connection() as c:
            self.assertEqual(inbox.unread_counts(c)["messages"],1)
            self.assertEqual(inbox.conversations(c,mode="read")["total"],1)
            self.assertEqual(c.execute("SELECT COUNT(*) FROM admin_audit").fetchone()[0],1)
            self.assertEqual(c.execute("SELECT status FROM messages WHERE id=2").fetchone()[0],"received")
            self.assertEqual(c.execute("SELECT status FROM messages WHERE id=5").fetchone()[0],"read")
        self.assertEqual(self.mark("unread",3,user=2),1)
        with self.connection() as c:
            self.assertEqual(inbox.thread(c,1)["unread"],1)
            self.assertEqual(c.execute("SELECT COUNT(*) FROM admin_audit").fetchone()[0],2)

    def test_new_message_not_marked_by_old_snapshot(self):
        new=self.add(1,"inbound","received")
        self.mark("read",3)
        with self.connection() as c:
            self.assertEqual(inbox.thread(c,1)["unread"],1)
            self.assertEqual(inbox.thread(c,1)["watermark"],new)
        with self.assertRaises(ValueError):
            self.mark("read",4)
        with self.assertRaises(ValueError):
            self.mark("read",9999)
        with self.assertRaises(ValueError):
            self.mark("other",3)

    def test_reaction_display(self):
        import json
        with self.connection() as c:
            c.execute("UPDATE messages SET wamid='target' WHERE id=1")
        rid=self.add(1,"inbound","received",None)
        with self.connection() as c:
            c.execute("UPDATE messages SET message_type='reaction',payload=? WHERE id=?",
                      (json.dumps({"reaction":{"emoji":"👍🏽","message_id":"target"}}),rid))
            data = inbox.thread(c,1)["messages"][-1]
            self.assertEqual(data["reaction_emoji"],"👍🏽")
            self.assertEqual(data["reaction_target_id"],1)
            self.assertNotIn("reaction_payload",data)
            listing=inbox.conversations(c)["rows"][0]
            self.assertEqual(listing["reaction_emoji"],"👍🏽")
        with self.connection() as c:
            c.execute("UPDATE messages SET payload=? WHERE id=?",
                      (json.dumps({"reaction":{"emoji":"","message_id":"target"}}),rid))
            self.assertTrue(inbox.thread(c,1)["messages"][-1]["reaction_removed"])
            c.execute("UPDATE messages SET payload='bad JSON' WHERE id=?",(rid,))
            self.assertIsNone(inbox.thread(c,1)["messages"][-1]["reaction_emoji"])
            c.execute("UPDATE messages SET payload=? WHERE id=?",
                      (json.dumps({"reaction":{"emoji":"❤️","message_id":"target"}}),rid))
            c.execute("UPDATE messages SET contact_id=2 WHERE id=1")
            self.assertIsNone(inbox.thread(c,1)["messages"][-1]["reaction_target_id"])

    def test_pagination(self):
        for _ in range(55):
            self.add(1,"inbound","received")
        with self.connection() as c:
            first=inbox.thread(c,1)
            second=inbox.thread(c,1,2)
            self.assertEqual(len(first["messages"]),50)
            self.assertEqual(len(second["messages"]),8)
            self.assertTrue(set(m["id"] for m in first["messages"]).isdisjoint(m["id"] for m in second["messages"]))

    def test_audit_failure_rolls_back(self):
        with self.connection() as c:
            c.execute("DROP TABLE admin_audit")
        with self.assertRaises(sqlite3.OperationalError):
            self.mark("read",3)
        with self.connection() as c:
            self.assertEqual(inbox.unread_counts(c)["messages"],3)


