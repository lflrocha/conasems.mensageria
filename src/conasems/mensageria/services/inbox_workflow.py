"""Organização da fila de atendimento; nenhuma chamada à Meta."""
from datetime import datetime, timezone
import json

from ..storage import get_connection
from .inbox import reaction_info, PAGE_SIZE

ROLES = ("admin", "manager", "operator")
VALID_OWNER = "u.active=1 AND u.role IN ('admin','manager','operator')"

# O watermark é o maior ID local de mensagem recebida. Um novo registro
# reabre a conversa automaticamente, mesmo se o webhook roda em outro processo.
# Repetições de webhook com o mesmo wamid não criam uma nova mensagem.
STATE = """
    CASE WHEN s.watermark=0 THEN 'none'
         WHEN COALESCE(w.resolved_through,0)>=s.watermark THEN 'resolved'
         ELSE 'open' END
"""
OWNER = f"CASE WHEN {VALID_OWNER} THEN u.id ELSE NULL END"
CTE = f"""
WITH stats AS (
    SELECT m.contact_id,
           MAX(CASE WHEN m.direction='inbound' THEN m.id ELSE 0 END) AS watermark,
           SUM(CASE WHEN m.direction='inbound' THEN 1 ELSE 0 END) AS inbound_count,
           SUM(CASE WHEN m.direction='inbound' AND r.message_id IS NULL THEN 1 ELSE 0 END) AS unread_count
    FROM messages m LEFT JOIN inbox_message_reads r ON r.message_id=m.id
    GROUP BY m.contact_id
), queue AS (
    SELECT s.*, {STATE} AS workflow_status, {OWNER} AS owner_id,
           CASE WHEN {VALID_OWNER} THEN u.name ELSE NULL END AS owner_name,
           COALESCE(w.version,0) AS version
    FROM stats s LEFT JOIN inbox_conversation_state w ON w.contact_id=s.contact_id
    LEFT JOIN admin_users u ON u.id=w.assigned_user_id
)
"""


def counts(conn, user_id):
    row=conn.execute(CTE+"""
        SELECT COUNT(CASE WHEN workflow_status='open' THEN 1 END) AS open,
               COUNT(CASE WHEN workflow_status='resolved' THEN 1 END) AS resolved,
               COUNT(CASE WHEN workflow_status='open' AND owner_id IS NULL THEN 1 END) AS unassigned,
               COUNT(CASE WHEN workflow_status='open' AND owner_id=? THEN 1 END) AS mine
        FROM queue
    """, (user_id,)).fetchone()
    return dict(row)


def listing(conn, search="", mode="received", page=1, status="all", owner="all", user_id=None):
    filters=["1=1"]
    args=[]
    if search:
        term="%"+search.replace("!", "!!").replace("%", "!%").replace("_", "!_")+"%"
        filters.append("(c.name LIKE ? ESCAPE '!' OR c.phone LIKE ? ESCAPE '!' OR c.wa_id LIKE ? ESCAPE '!')")
        args += [term]*3
    if mode=="received":
        filters.append("q.inbound_count>0")
    elif mode=="unread":
        filters.append("q.unread_count>0")
    elif mode=="read":
        filters.append("q.inbound_count>0 AND q.unread_count=0")
    if status in ("open","resolved"):
        filters.append("q.workflow_status=?")
        args.append(status)
    if owner=="mine":
        filters.append("q.owner_id=?")
        args.append(user_id)
    elif owner=="unassigned":
        filters.append("q.owner_id IS NULL AND q.watermark>0")
    base=" FROM queue q JOIN contacts c ON c.id=q.contact_id WHERE "+" AND ".join(filters)
    total=conn.execute(CTE+" SELECT COUNT(*) "+base,args).fetchone()[0]
    pages=max(1,(total+PAGE_SIZE-1)//PAGE_SIZE)
    page=min(max(page,1),pages)
    rows=conn.execute(CTE+"""
        SELECT c.id,c.name,c.phone,c.wa_id,q.inbound_count,q.unread_count,
               q.workflow_status,q.owner_id,q.owner_name,
               last.direction,last.message_type,last.template_name,
               substr(last.body,1,180) AS body,
               CASE WHEN last.message_type='reaction' THEN last.payload END AS reaction_payload,
               COALESCE(last.event_at,last.created_at) AS event_at
        FROM queue q JOIN contacts c ON c.id=q.contact_id
        JOIN messages last ON last.id=(
            SELECT x.id FROM messages x WHERE x.contact_id=c.id
            ORDER BY julianday(COALESCE(x.event_at,x.created_at)) DESC,x.id DESC LIMIT 1
        )
        WHERE """+" AND ".join(filters)+"""
        ORDER BY julianday(COALESCE(last.event_at,last.created_at)) DESC,last.id DESC
        LIMIT ? OFFSET ?
    """,(*args,PAGE_SIZE,(page-1)*PAGE_SIZE)).fetchall()
    return {"rows":[reaction_info(row) for row in rows],"total":total,"page":page,"pages":pages}


def state(conn, contact_id):
    # Consulta individual, sem varrer o histórico de todos os contatos.
    row=conn.execute(f"""
        WITH s AS (
            SELECT COALESCE(MAX(id),0) AS watermark FROM messages
            WHERE contact_id=? AND direction='inbound'
        )
        SELECT s.watermark,{STATE} AS workflow_status,{OWNER} AS owner_id,
               CASE WHEN {VALID_OWNER} THEN u.name ELSE NULL END AS owner_name,
               COALESCE(w.version,0) AS version,COALESCE(w.resolved_through,0) AS resolved_through
        FROM s LEFT JOIN inbox_conversation_state w ON w.contact_id=?
        LEFT JOIN admin_users u ON u.id=w.assigned_user_id
    """,(contact_id,contact_id)).fetchone()
    return dict(row)


def users(conn):
    return [dict(r) for r in conn.execute("""
        SELECT id,name,username FROM admin_users
        WHERE active=1 AND role IN ('admin','manager','operator')
        ORDER BY name COLLATE NOCASE,id
    """)]


def actions(value, user_id, role):
    status=value["workflow_status"]
    owner=value["owner_id"]
    privileged=role in ("admin","manager")
    operator=role=="operator"
    return {
        "assign":status=="open" and privileged,
        "take":status=="open" and (privileged or operator) and owner is None,
        "release":status=="open" and owner is not None and (privileged or (operator and owner==user_id)),
        "resolve":status=="open" and (privileged or (operator and owner==user_id)),
        "reopen":status=="resolved" and (privileged or (operator and owner==user_id)),
    }


def change(contact_id, action, version, watermark, user_id, assigned_id=None, ip=None):
    """Confere operador e snapshot dentro de uma única transação de escrita."""
    c=get_connection()
    try:
        c.execute("PRAGMA foreign_keys=ON")
        c.execute("BEGIN IMMEDIATE")
        actor=c.execute("SELECT id,username,role FROM admin_users WHERE id=? AND active=1",(user_id,)).fetchone()
        if actor is None or actor["role"] not in ROLES:
            raise PermissionError("Sem permissão para gerenciar atendimento.")
        if not c.execute("SELECT 1 FROM contacts WHERE id=?",(contact_id,)).fetchone():
            raise LookupError("Contato inexistente.")
        old=state(c,contact_id)
        if version!=old["version"] or watermark!=old["watermark"]:
            raise ValueError("A conversa foi atualizada. Confira o estado atual e tente novamente.")
        if not actions(old,user_id,actor["role"]).get(action,False):
            raise PermissionError("Ação não permitida para este atendimento.")
        owner=old["owner_id"]
        resolved=old["resolved_through"]
        if action=="assign":
            if not c.execute("SELECT 1 FROM admin_users WHERE id=? AND active=1 AND role IN ('admin','manager','operator')",(assigned_id,)).fetchone():
                raise ValueError("Selecione um responsável ativo.")
            owner=assigned_id
        elif action=="take":
            owner=user_id
        elif action=="release":
            owner=None
        elif action=="resolve":
            resolved=old["watermark"]
        elif action=="reopen":
            resolved=0
        if owner==old["owner_id"] and resolved==old["resolved_through"]:
            c.rollback()
            return old
        now=datetime.now(timezone.utc).isoformat()
        c.execute("""
            INSERT INTO inbox_conversation_state(contact_id,assigned_user_id,resolved_through,version,updated_at)
            VALUES(?,?,?,1,?)
            ON CONFLICT(contact_id) DO UPDATE SET assigned_user_id=excluded.assigned_user_id,
                 resolved_through=excluded.resolved_through,version=inbox_conversation_state.version+1,
                 updated_at=excluded.updated_at
        """,(contact_id,owner,resolved,now))
        new=state(c,contact_id)
        details={"contact_id":contact_id,"previous_status":old["workflow_status"],"status":new["workflow_status"],
                 "previous_owner_id":old["owner_id"],"owner_id":new["owner_id"],"watermark":watermark}
        c.execute("""INSERT INTO admin_audit(user_id,username,action,outcome,ip_address,details,created_at)
                     VALUES(?,?,?,'success',?,?,?)""",
                  (user_id,actor["username"],"inbox.workflow."+action,ip,json.dumps(details),now))
        c.commit()
        return new
    except Exception:
        c.rollback()
        raise
    finally:
        c.close()
