"""Textos reutilizáveis e indicadores; nenhum envio de mensagens."""
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo
import json
import unicodedata

from ..storage import get_connection
from .inbox_workflow import counts as queue_counts

TZ = ZoneInfo("America/Sao_Paulo")
PERIODS = (7, 30, 90)


def quick_list(conn, active_only=False):
    where = " WHERE active=1" if active_only else ""
    return [dict(r) for r in conn.execute(
        "SELECT id,title,body,active,version,updated_at FROM inbox_quick_replies"+where+
        " ORDER BY active DESC,title_key,id")]


def change_quick(user_id, action, item_id=None, version=None, title="", body="", ip=None):
    if action not in ("create", "edit", "archive", "restore"):
        raise ValueError("Ação inválida.")
    if action=="create":
        item_id=None
    if action in ("create","edit"):
        title = unicodedata.normalize("NFC", title.strip())
        body = body.strip()
        if not title or len(title)>100 or not body or len(body)>4096:
            raise ValueError("Informe título de até 100 caracteres e texto de até 4.096 caracteres.")
        key = title.casefold()
    c=get_connection()
    try:
        c.execute("PRAGMA foreign_keys=ON")
        c.execute("BEGIN IMMEDIATE")
        actor=c.execute("SELECT username,role FROM admin_users WHERE id=? AND active=1",(user_id,)).fetchone()
        if not actor or actor["role"] not in ("admin","manager"):
            raise PermissionError("Ação não autorizada.")
        old=None
        if action!="create":
            old=c.execute("SELECT * FROM inbox_quick_replies WHERE id=?",(item_id,)).fetchone()
            if not old:
                raise LookupError("Resposta rápida inexistente.")
            if old["version"]!=version:
                raise ValueError("O texto foi atualizado por outro usuário. Recarregue a página.")
        if action in ("create","edit"):
            if c.execute("SELECT 1 FROM inbox_quick_replies WHERE title_key=? AND id!=?",(key,item_id or 0)).fetchone():
                raise ValueError("Já existe uma resposta rápida com este título.")
        now=datetime.now(timezone.utc).isoformat()
        if action=="create":
            cur=c.execute("""INSERT INTO inbox_quick_replies(title,title_key,body,updated_at,updated_by)
                VALUES(?,?,?,?,?)""",(title,key,body,now,user_id))
            item_id=cur.lastrowid
        elif action=="edit":
            c.execute("""UPDATE inbox_quick_replies SET title=?,title_key=?,body=?,updated_at=?,updated_by=?,version=version+1
                WHERE id=?""",(title,key,body,now,user_id,item_id))
        else:
            target=int(action=="restore")
            if old["active"]==target:
                c.rollback()
                return item_id
            c.execute("""UPDATE inbox_quick_replies SET active=?,updated_at=?,updated_by=?,version=version+1
                WHERE id=?""",(target,now,user_id,item_id))
        c.execute("""INSERT INTO admin_audit(user_id,username,action,outcome,ip_address,details,created_at)
            VALUES(?,?,?,'success',?,?,?)""",
            (user_id,actor["username"],"inbox.quick."+action,ip,json.dumps({"quick_reply_id":item_id}),now))
        c.commit()
        return item_id
    except Exception:
        c.rollback()
        raise
    finally:
        c.close()


def period(days, at=None):
    if days not in PERIODS:
        raise ValueError("Período inválido.")
    at = (at or datetime.now(timezone.utc)).astimezone(TZ)
    start=(at-timedelta(days=days-1)).replace(hour=0,minute=0,second=0,microsecond=0)
    return start,at


def indicators(c, user_id, days=30, at=None):
    start,end=period(days,at)
    bounds=(start.astimezone(timezone.utc).isoformat(),end.astimezone(timezone.utc).isoformat())
    # Registro local de entrada, sem usar a data de entrega de mensagens de campanha.
    inbound=c.execute("""SELECT COUNT(*) AS received,COUNT(DISTINCT contact_id) AS contacts
        FROM messages WHERE direction='inbound' AND julianday(created_at)>=julianday(?)
        AND julianday(created_at)<julianday(?)""",bounds).fetchone()
    reply=c.execute("""SELECT COUNT(*) AS accepted,COUNT(DISTINCT contact_id) AS answered
        FROM inbox_replies WHERE status='accepted' AND julianday(updated_at)>=julianday(?)
        AND julianday(updated_at)<julianday(?)""",bounds).fetchone()
    resolution=c.execute("""SELECT COUNT(*) FROM admin_audit WHERE action='inbox.workflow.resolve' AND outcome='success'
        AND julianday(created_at)>=julianday(?) AND julianday(created_at)<julianday(?)""",bounds).fetchone()[0]
    uncertain=c.execute("SELECT COUNT(*) FROM inbox_replies WHERE status IN ('prepared','sending','uncertain')").fetchone()[0]
    # Primeira resposta aceita após uma nova mensagem elegível: diferença entre
    # a última entrada local antes da preparação e o início da resposta.
    # Não conta respostas consecutivas ao mesmo evento. Horário de trabalho não é descontado.
    latency=c.execute("""WITH accepted AS (
        SELECT r.token,r.contact_id,julianday(r.created_at) AS began,
          (SELECT MAX(julianday(m.created_at)) FROM messages m
           WHERE m.contact_id=r.contact_id AND m.direction='inbound'
             AND m.message_type IN ('text','image','audio','video','document','sticker','location','contacts','button','interactive')
             AND julianday(m.created_at)<julianday(r.created_at)) AS inbound
        FROM inbox_replies r WHERE r.status='accepted'
          AND julianday(r.updated_at)>=julianday(?) AND julianday(r.updated_at)<julianday(?)
    ), samples AS (
        SELECT (a.began-a.inbound)*86400 AS seconds
        FROM accepted a WHERE a.inbound IS NOT NULL
          AND NOT EXISTS (SELECT 1 FROM inbox_replies x WHERE x.contact_id=a.contact_id
            AND x.status='accepted' AND julianday(x.created_at)>a.inbound
            AND (julianday(x.created_at)<a.began OR (julianday(x.created_at)=a.began AND x.token<a.token)))
    ) SELECT COUNT(*) AS samples,AVG(seconds) AS average_seconds FROM samples""",bounds).fetchone()
    # Nome e métricas atribuídos ao autor da ação, não ao responsável atual.
    people=[dict(r) for r in c.execute("""WITH activity AS (
        SELECT user_id,COUNT(*) AS replies,0 AS resolutions FROM inbox_replies
        WHERE status='accepted' AND julianday(updated_at)>=julianday(?) AND julianday(updated_at)<julianday(?)
        GROUP BY user_id
        UNION ALL
        SELECT user_id,0,COUNT(*) FROM admin_audit WHERE action='inbox.workflow.resolve' AND outcome='success'
        AND julianday(created_at)>=julianday(?) AND julianday(created_at)<julianday(?) GROUP BY user_id
    ) SELECT a.user_id,COALESCE(u.name,u.username,'Usuário indisponível') AS name,
        SUM(replies) AS replies,SUM(resolutions) AS resolutions
        FROM activity a LEFT JOIN admin_users u ON u.id=a.user_id
        GROUP BY a.user_id,u.name,u.username ORDER BY SUM(replies)+SUM(resolutions) DESC,name
    """,bounds+bounds)]
    average=latency["average_seconds"]
    if average is None:
        duration="—"
    else:
        minutes=max(0,round(average/60))
        duration=f"{minutes//60}h {minutes%60:02d}min" if minutes>=60 else f"{minutes}min"
    return {**dict(inbound),**dict(reply),"resolutions":resolution,"uncertain":uncertain,
            "samples":latency["samples"],"average_seconds":average,"duration":duration,
            "queue":queue_counts(c,user_id),"people":people,
            "start":start.strftime("%d/%m/%Y"),"end":end.strftime("%d/%m/%Y")}
