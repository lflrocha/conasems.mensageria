"""Revisão administrativa: nunca chama a Meta nem repete uma resposta."""
import json

from ..storage import get_connection
from .dispatch_lock import dispatch_lock
from .inbox_replies import ReplyError, now

PENDING = ("prepared", "sending", "uncertain")
PAGE_SIZE = 30


def admin(conn, user_id):
    actor = conn.execute("SELECT username FROM admin_users WHERE id=? AND active=1 AND role='admin'", (user_id,)).fetchone()
    if not actor:
        raise ReplyError("Revisão exclusiva de administradores ativos.")
    return actor


def evidence(conn, row):
    attempted = conn.execute("SELECT 1 FROM messaging_quota_events WHERE source_key=? LIMIT 1",
                             ("inbox:"+row["token"],)).fetchone()
    audited = conn.execute("""SELECT 1 FROM admin_audit WHERE action='inbox.reply_attempt'
        AND CASE WHEN json_valid(details) THEN json_extract(details,'$.reply_token') END=? LIMIT 1""",
        (row["token"],)).fetchone()
    if row["status"] == "prepared" and not row["wamid"] and not attempted and not audited:
        return "cancel", "Solicitação preparada, sem autorização HTTP registrada."
    if row["wamid"] and (attempted or audited):
        message = conn.execute("""SELECT contact_id,direction,message_type,body,status
            FROM messages WHERE wamid=?""", (row["wamid"],)).fetchone()
        if (message and message["contact_id"] == row["contact_id"]
                and message["direction"] == "outbound" and message["message_type"] == "text"
                and message["body"] == row["body"]
                and message["status"] in ("accepted","sent","delivered","read","failed")):
            return "confirm", "Registro de saída correspondente (estado: "+{
                "accepted":"aceita","sent":"enviada","delivered":"entregue","read":"lida",
                "failed":"falha de entrega"}[message["status"]]+")."
    return "", "Evidência insuficiente. Mantenha o bloqueio; não reenvie."


def listing(conn, user_id, page=1):
    admin(conn,user_id)
    total=conn.execute("SELECT COUNT(*) FROM inbox_replies WHERE status IN ('prepared','sending','uncertain')").fetchone()[0]
    pages=max(1,(total+PAGE_SIZE-1)//PAGE_SIZE)
    page=max(1,min(page,pages))
    rows=[]
    for r in conn.execute("""SELECT r.*,c.name AS contact_name FROM inbox_replies r
        JOIN contacts c ON c.id=r.contact_id WHERE r.status IN ('prepared','sending','uncertain')
        ORDER BY r.created_at,r.token LIMIT ? OFFSET ?""",(PAGE_SIZE,(page-1)*PAGE_SIZE)):
        item=dict(r)
        item["action"],item["evidence"]=evidence(conn,r)
        rows.append(item)
    return {"rows":rows,"total":total,"page":page,"pages":pages}


def review(token, expected_status, expected_updated_at, action, note, user_id, ip=None):
    note=note.strip() if isinstance(note,str) else ""
    if not 10<=len(note)<=1000:
        raise ReplyError("Informe uma justificativa de 10 a 1.000 caracteres.")
    if action not in ("cancel","confirm"):
        raise ReplyError("Ação inválida.")
    with dispatch_lock():
        conn=get_connection()
        try:
            conn.execute("BEGIN IMMEDIATE")
            actor=admin(conn,user_id)
            row=conn.execute("SELECT * FROM inbox_replies WHERE token=?",(token,)).fetchone()
            if (not row or row["status"] not in PENDING or row["status"]!=expected_status
                    or row["updated_at"]!=expected_updated_at):
                raise ReplyError("Registro atualizado. Confira a revisão novamente.")
            allowed,_=evidence(conn,row)
            if allowed!=action:
                raise ReplyError("Não existe evidência suficiente para esta ação.")
            status="accepted" if action=="confirm" else "blocked"
            stamp=now().isoformat()
            conn.execute("UPDATE inbox_replies SET status=?,updated_at=? WHERE token=?",(status,stamp,token))
            conn.execute("""INSERT INTO admin_audit(user_id,username,action,outcome,ip_address,details,created_at)
                VALUES(?,?,?,?,?,?,?)""",(user_id,actor["username"],"inbox.reply_review_"+action,"success",ip,
                json.dumps({"contact_id":row["contact_id"],"reply_token":token,
                    "wamid":row["wamid"],"previous_status":row["status"],"new_status":status,"reason":note},
                    ensure_ascii=False),stamp))
            conn.commit()
            return status
        finally:
            conn.close()
