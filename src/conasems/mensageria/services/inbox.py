"""Leitura administrativa compartilhada; não altera messages.status."""
from datetime import datetime, timezone
import json

from ..storage import get_connection

PAGE_SIZE = 30
THREAD_SIZE = 50


def reaction_info(row, conn=None):
    """Apresenta reação recebida sem modificar payload ou status do WhatsApp."""
    item = dict(row)
    raw = item.pop("reaction_payload", None)
    if item.get("message_type") != "reaction":
        return item
    item.update(reaction_emoji=None, reaction_removed=False, reaction_target_id=None)
    try:
        payload = json.loads(raw or "{}")
        reaction = payload.get("reaction") if isinstance(payload, dict) else None
        if not isinstance(reaction, dict):
            return item
        emoji = reaction.get("emoji")
        if isinstance(emoji, str):
            item["reaction_emoji"] = emoji[:128] or None
            item["reaction_removed"] = emoji == ""
        target = reaction.get("message_id")
        if conn is not None and isinstance(target, str) and target:
            original = conn.execute(
                "SELECT id FROM messages WHERE wamid=? AND contact_id=?",
                (target, item["contact_id"]),
            ).fetchone()
            if original:
                item["reaction_target_id"] = original["id"]
    except (ValueError, TypeError, RecursionError):
        pass
    return item


def unread_counts(conn):
    row = conn.execute("""
        SELECT COUNT(*) AS messages, COUNT(DISTINCT m.contact_id) AS conversations
        FROM messages m LEFT JOIN inbox_message_reads r ON r.message_id = m.id
        WHERE m.direction = 'inbound' AND r.message_id IS NULL
    """).fetchone()
    return dict(row)


def conversations(conn, search="", mode="received", page=1):
    # Uma conversa por contato; não traz o payload nem o histórico inteiro.
    filters = ["1=1"]
    args = []
    if search:
        # Busca literal; curingas digitados não ampliam a consulta.
        term = "%" + search.replace("!", "!!").replace("%", "!%").replace("_", "!_") + "%"
        filters.append("(c.name LIKE ? ESCAPE '!' OR c.phone LIKE ? ESCAPE '!' OR c.wa_id LIKE ? ESCAPE '!')")
        args += [term] * 3
    if mode == "received":
        filters.append("s.inbound_count > 0")
    elif mode == "unread":
        filters.append("s.unread_count > 0")
    elif mode == "read":
        filters.append("s.inbound_count > 0 AND s.unread_count = 0")

    base = """
        WITH stats AS (
            SELECT m.contact_id,
                   SUM(CASE WHEN m.direction='inbound' THEN 1 ELSE 0 END) AS inbound_count,
                   SUM(CASE WHEN m.direction='inbound' AND r.message_id IS NULL THEN 1 ELSE 0 END) AS unread_count
            FROM messages m
            LEFT JOIN inbox_message_reads r ON r.message_id=m.id
            GROUP BY m.contact_id
        )
        FROM stats s JOIN contacts c ON c.id=s.contact_id
        JOIN messages last ON last.id=(
            SELECT x.id FROM messages x WHERE x.contact_id=c.id
            ORDER BY julianday(COALESCE(x.event_at,x.created_at)) DESC, x.id DESC LIMIT 1
        )
        WHERE """ + " AND ".join(filters)
    cte, tail = base.split("        FROM stats", 1)
    tail = " FROM stats" + tail
    total = conn.execute(cte + " SELECT COUNT(*) " + tail, args).fetchone()[0]
    pages = max(1, (total + PAGE_SIZE - 1) // PAGE_SIZE)
    page = min(max(page, 1), pages)
    rows = conn.execute(cte + """
        SELECT c.id, c.name, c.phone, c.wa_id, s.inbound_count, s.unread_count,
               last.direction, last.message_type, last.template_name,
               substr(last.body,1,180) AS body,
               CASE WHEN last.message_type='reaction' THEN last.payload END AS reaction_payload,
               COALESCE(last.event_at,last.created_at) AS event_at
    """ + tail + """
        ORDER BY julianday(COALESCE(last.event_at,last.created_at)) DESC, last.id DESC
        LIMIT ? OFFSET ?
    """, (*args, PAGE_SIZE, (page-1)*PAGE_SIZE)).fetchall()
    return {"rows": [reaction_info(row) for row in rows], "total": total, "page": page, "pages": pages}


def thread(conn, contact_id, page=1):
    contact = conn.execute(
        "SELECT id,name,phone,wa_id FROM contacts WHERE id=?", (contact_id,)
    ).fetchone()
    if not contact:
        return None
    stats = conn.execute("""
        SELECT COUNT(*) AS total,
               COALESCE(MAX(CASE WHEN m.direction='inbound' THEN m.id END),0) AS watermark,
               SUM(CASE WHEN m.direction='inbound' AND r.message_id IS NULL THEN 1 ELSE 0 END) AS unread
        FROM messages m LEFT JOIN inbox_message_reads r ON r.message_id=m.id
        WHERE m.contact_id=?
    """, (contact_id,)).fetchone()
    pages = max(1, (stats["total"]+THREAD_SIZE-1)//THREAD_SIZE)
    page = min(max(page,1),pages)
    messages = conn.execute("""
        SELECT m.id,m.contact_id,m.direction,m.message_type,m.template_name,m.body,m.status,
               CASE WHEN m.message_type='reaction' THEN m.payload END AS reaction_payload,
               COALESCE(m.event_at,m.created_at) AS event_at,
               CASE WHEN m.direction='inbound' AND r.message_id IS NULL THEN 1 ELSE 0 END AS unread
        FROM messages m LEFT JOIN inbox_message_reads r ON r.message_id=m.id
        WHERE m.contact_id=?
        ORDER BY julianday(COALESCE(m.event_at,m.created_at)) DESC,m.id DESC
        LIMIT ? OFFSET ?
    """, (contact_id,THREAD_SIZE,(page-1)*THREAD_SIZE)).fetchall()
    return {"contact":dict(contact),"messages":[reaction_info(m,conn) for m in reversed(messages)],
            "page":page,"pages":pages,"total":stats["total"],"watermark":stats["watermark"],
            "unread":stats["unread"] or 0}


def set_read_state(contact_id, action, watermark, user_id, username, ip_address):
    if action not in ("read","unread") or watermark < 0:
        raise ValueError("Ação inválida.")
    conn = get_connection()
    try:
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("BEGIN IMMEDIATE")
        if not conn.execute("SELECT 1 FROM contacts WHERE id=?", (contact_id,)).fetchone():
            raise LookupError("Contato inexistente.")
        # Não confia em um watermark que pertença a outro contato ou seja futuro.
        if not watermark or not conn.execute(
            "SELECT 1 FROM messages WHERE id=? AND contact_id=? AND direction='inbound'",
            (watermark,contact_id)
        ).fetchone():
            raise ValueError("A conversa mudou. Atualize a página.")
        now = datetime.now(timezone.utc).isoformat()
        if action == "read":
            # Uma nova mensagem inserida depois do snapshot permanece não lida.
            cur = conn.execute("""
                INSERT OR IGNORE INTO inbox_message_reads(message_id,user_id,read_at)
                SELECT id,?,? FROM messages
                WHERE contact_id=? AND direction='inbound' AND id<=?
            """, (user_id,now,contact_id,watermark))
        else:
            # Marca a última mensagem recebida da visão do operador como não lida.
            cur = conn.execute("DELETE FROM inbox_message_reads WHERE message_id=?", (watermark,))
        changed = cur.rowcount
        if changed:
            conn.execute("""
                INSERT INTO admin_audit(user_id,username,action,outcome,ip_address,details,created_at)
                VALUES(?,?,?,'success',?,?,?)
            """, (user_id,username,"inbox.mark_"+action,ip_address,
                  json.dumps({"contact_id":contact_id,"watermark":watermark,"messages":changed}),now))
        conn.commit()
        return changed
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
