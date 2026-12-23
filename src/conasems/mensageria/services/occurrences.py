"""Consulta de ocorrências e registro de análise, sem modificar o envio."""
import hashlib
import json
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo
from ..storage import get_connection
from ..exceptions import MensageriaError

STATUSES = {"failed": "Falha", "skipped": "Envio impedido", "uncertain": "Resultado incerto"}
CATEGORIES = {"temporary": "Possivelmente temporária", "blocked": "Exige correção / não reenviar",
              "delivery": "Falha de entrega — investigar", "uncertain": "Resultado incerto",
              "skipped": "Envio impedido", "unknown": "Não classificada"}
# Mapeamento conservador para triagem, não autorização de reenvio.
# https://developers.facebook.com/documentation/business-messaging/whatsapp/support/error-codes/
TEMPORARY = ("131016", "130429")
BLOCKED = ("131021", "131008", "131009")
DDL = """CREATE TABLE IF NOT EXISTS occurrence_reviews (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    recipient_id INTEGER NOT NULL REFERENCES campaign_recipients(id) ON DELETE RESTRICT,
    fingerprint TEXT NOT NULL,
    status TEXT NOT NULL,
    error_code TEXT,
    error_message TEXT,
    attempts INTEGER NOT NULL,
    message_id INTEGER,
    operator TEXT NOT NULL,
    reason TEXT NOT NULL,
    created_at TEXT NOT NULL,
    UNIQUE(recipient_id, fingerprint)
)"""

def migrate(conn):
    conn.execute(DDL)

BASE = """
WITH raw AS (
    SELECT r.id, r.campaign_id, r.contact_id, r.status, r.message_id,
           r.attempts, r.updated_at, r.last_attempt_at,
           COALESCE(NULLIF(TRIM(r.error_code),''),NULLIF(TRIM(e.error_code),''),'') AS error_code,
           COALESCE(NULLIF(TRIM(r.error_message),''),NULLIF(TRIM(e.error_message),''),'') AS error_message,
           e.id AS error_event_id,
           COALESCE(p.name,c.name) AS campaign_name,
           s.collection_id, COALESCE(s.label,c.name) AS set_name,
           c.template_name, c.language
    FROM campaign_recipients r
    JOIN campaigns c ON c.id=r.campaign_id
    LEFT JOIN campaign_collection_sets s ON s.campaign_id=c.id
    LEFT JOIN campaign_collections p ON p.id=s.collection_id
    LEFT JOIN message_status e ON e.id=(
        SELECT id FROM message_status WHERE message_id=r.message_id AND status='failed'
        ORDER BY julianday(event_at) DESC,id DESC LIMIT 1
    ) AND r.status='failed'
    WHERE r.status IN ('failed','skipped','uncertain')
), classified AS (
    SELECT raw.*,
      CASE WHEN status='uncertain' THEN 'uncertain'
           WHEN status='skipped' THEN 'skipped'
           WHEN error_code IN ('131016','130429') THEN 'temporary'
           WHEN error_code IN ('131021','131008','131009') THEN 'blocked'
           WHEN error_code='131026' THEN 'delivery'
           ELSE 'unknown' END AS category,
      json_array(status, attempts, message_id, error_code, error_message, updated_at, error_event_id)
        AS fingerprint
    FROM raw
), items AS (
    SELECT classified.*, rv.id AS review_id, rv.operator AS reviewer, rv.created_at AS reviewed_at
    FROM classified LEFT JOIN occurrence_reviews rv
      ON rv.recipient_id=classified.id AND rv.fingerprint=classified.fingerprint
)
"""
def token(row):
    return hashlib.sha256(row["fingerprint"].encode()).hexdigest()

def _filters(args):
    filters = {}
    clauses, params = [], []
    for key, col in (("status","status"),("category","category"),("code","error_code"),
                     ("campaign","collection_id"),("set","campaign_id")):
        value = str(args.get(key,"") or "").strip()
        if not value:
            continue
        if key in ("status","category") and value not in (STATUSES if key=="status" else CATEGORIES):
            raise MensageriaError("Filtro inválido.")
        if key in ("campaign","set"):
            if not value.isascii() or not value.isdigit() or not 0<int(value)<2**63:
                raise MensageriaError("Campanha ou conjunto inválido.")
            params.append(int(value))
        else:
            params.append(value if not (key=="code" and value=="__none__") else "")
        clauses.append(col+"=?")
        filters[key]=value
    review = args.get("review","")
    if review not in ("","pending","reviewed"):
        raise MensageriaError("Situação inválida.")
    if review:
        filters["review"]=review
        clauses.append("review_id IS "+("NOT NULL" if review=="reviewed" else "NULL"))
    days = {}
    for key, op in (("start",">="),("end","<")):
        value = str(args.get(key,"") or "")
        if value:
            try:
                day = date.fromisoformat(value)
                if day.isoformat()!=value:
                    raise ValueError()
                days[key]=day
                bound = day + timedelta(days=1) if key=="end" else day
                timestamp = datetime.combine(bound,datetime.min.time(),ZoneInfo("America/Sao_Paulo"))
            except (ValueError,OverflowError):
                raise MensageriaError("Data inválida.")
            clauses.append("julianday(updated_at) "+op+" julianday(?)")
            params.append(timestamp.astimezone(timezone.utc).isoformat())
            filters[key]=value
    if "start" in days and "end" in days and days["start"]>days["end"]:
        raise MensageriaError("Período inválido.")
    return filters, (" WHERE "+" AND ".join(clauses) if clauses else ""),params

def group_key(status, code, reason):
    identity = [status, code, reason if not code else ""]
    return hashlib.sha256(json.dumps(identity, ensure_ascii=False, separators=(",",":")).encode()).hexdigest()


GROUPS = """SELECT status,category,error_code,
    CASE WHEN error_code='' THEN error_message ELSE '' END AS reason_key,
    MIN(error_message) AS error_message, COUNT(DISTINCT error_message) AS reason_count,
    COUNT(*) AS total, COUNT(review_id) AS reviewed,
    COUNT(CASE WHEN review_id IS NULL THEN 1 END) AS pending
    FROM items"""


def _groups(conn, where, params):
    groups = [dict(r) for r in conn.execute(BASE+GROUPS+where+
        " GROUP BY status,category,error_code,reason_key ORDER BY pending DESC,total DESC,status,error_code,reason_key",params)]
    for g in groups:
        g["key"] = group_key(g["status"],g["error_code"],g["reason_key"])
    return groups


def _group_where(conn, args, key):
    filters, where, params = _filters(args)
    group = next((g for g in _groups(conn,where,params) if g["key"]==key),None)
    if group is None:
        raise MensageriaError("Grupo não encontrado para os filtros selecionados.")
    where += (" AND " if where else " WHERE ")+"status=? AND error_code=?"
    params += [group["status"],group["error_code"]]
    if not group["error_code"]:
        where += " AND error_message=?"
        params.append(group["reason_key"])
    return filters,where,params,group


def _pending_members(conn, where, params):
    # Inclui a versão de cada ocorrência; uma nova falha não é coberta por análise antiga.
    return conn.execute(BASE+"SELECT id,fingerprint,status,error_code,error_message,attempts,message_id "
        +"FROM items"+where+" AND review_id IS NULL ORDER BY id",params).fetchall()


def _batch_token(key, filters, members):
    digest=hashlib.sha256()
    digest.update(json.dumps([key,filters],sort_keys=True,ensure_ascii=False).encode())
    for r in members:
        digest.update(json.dumps([r["id"],r["fingerprint"]],ensure_ascii=False).encode())
    return digest.hexdigest()


def group_preview(args,key,page=1):
    conn=get_connection()
    try:
        conn.execute("BEGIN")
        filters,where,params,group=_group_where(conn,args,key)
        members=_pending_members(conn,where,params)
        pages=max(1,(group["total"]+49)//50)
        page=max(1,min(int(page),pages))
        rows=[dict(r) for r in conn.execute(BASE+"SELECT * FROM items"+where+
             " ORDER BY (review_id IS NOT NULL),julianday(updated_at) DESC,id DESC LIMIT 50 OFFSET ?",
             [*params,(page-1)*50])]
        scope = {}
        if filters.get("campaign"):
            row=conn.execute("SELECT name FROM campaign_collections WHERE id=?",(int(filters["campaign"]),)).fetchone()
            scope["campanha"]=row["name"] if row else filters["campaign"]
        if filters.get("set"):
            row=conn.execute("SELECT c.name, s.label FROM campaigns c LEFT JOIN campaign_collection_sets s ON s.campaign_id=c.id WHERE c.id=?",(int(filters["set"]),)).fetchone()
            scope["conjunto"]=(row["label"] or row["name"]) if row else filters["set"]
        if filters.get("start"): scope["de"]=filters["start"]
        if filters.get("end"): scope["até"]=filters["end"]
        return dict(filters=filters,group=group,rows=rows,page=page,pages=pages,scope=scope,
                    token=_batch_token(key,filters,members))
    finally:
        conn.close()


def review_group(args,key,expected,operator,reason=""):
    reason=str(reason or "").strip()
    if not operator or len(reason)>1000:
        raise MensageriaError("A observação deve ter no máximo 1.000 caracteres.")
    conn=get_connection()
    try:
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("BEGIN IMMEDIATE")
        filters,where,params,group=_group_where(conn,args,key)
        members=_pending_members(conn,where,params)
        if not members or _batch_token(key,filters,members)!=expected:
            raise MensageriaError("O grupo mudou desde a consulta. Revise a quantidade atual e confirme novamente.")
        stamp=datetime.now(timezone.utc).isoformat()
        conn.executemany("""INSERT INTO occurrence_reviews
            (recipient_id,fingerprint,status,error_code,error_message,attempts,message_id,operator,reason,created_at)
            VALUES (?,?,?,?,?,?,?,?,?,?)""",
            [(r["id"],r["fingerprint"],r["status"],r["error_code"],r["error_message"],
              r["attempts"],r["message_id"],operator,reason,stamp) for r in members])
        conn.commit()
        return len(members)
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def listing(args, page=1):
    filters, where, params = _filters(args)
    conn = get_connection()
    try:
        conn.execute("BEGIN")
        counts = dict(conn.execute(BASE+"""SELECT COUNT(*) AS total,
            COUNT(CASE WHEN status='failed' THEN 1 END) AS failed,
            COUNT(CASE WHEN status='uncertain' THEN 1 END) AS uncertain,
            COUNT(CASE WHEN status='skipped' THEN 1 END) AS skipped,
            COUNT(CASE WHEN review_id IS NULL THEN 1 END) AS pending
            FROM items"""+where,params).fetchone())
        page = max(1,min(int(page),max(1,(counts["total"]+49)//50)))
        rows = [dict(r) for r in conn.execute(BASE+"SELECT * FROM items"+where+
              " ORDER BY julianday(updated_at) DESC,id DESC LIMIT 50 OFFSET ?",[*params,(page-1)*50])]
        groups = _groups(conn,where,params)
        collections = [dict(r) for r in conn.execute("SELECT id,name FROM campaign_collections ORDER BY name,id")]
        sets = [dict(r) for r in conn.execute("""SELECT c.id, COALESCE(p.name||' / '||s.label,c.name) AS name
                   FROM campaigns c LEFT JOIN campaign_collection_sets s ON s.campaign_id=c.id
                   LEFT JOIN campaign_collections p ON p.id=s.collection_id ORDER BY name,c.id""")]
        return dict(filters=filters,counts=counts,rows=rows,groups=groups,collections=collections,
                    sets=sets,page=page,pages=max(1,(counts["total"]+49)//50))
    finally:
        conn.close()

def detail(recipient_id):
    conn = get_connection()
    try:
        conn.execute("BEGIN")
        row = conn.execute(BASE+"SELECT * FROM items WHERE id=?",(recipient_id,)).fetchone()
        if row is None:
            return None
        item = dict(row)
        item["token"]=token(row)
        item["events"]=[dict(r) for r in conn.execute("""SELECT status,event_at,error_code,error_message
            FROM message_status WHERE message_id=? ORDER BY julianday(event_at) DESC,id DESC LIMIT 100""",(row["message_id"],))]
        item["audit"]=[dict(r) for r in conn.execute("""SELECT action,previous_status,new_status,operator,reason,created_at
            FROM dispatch_audit WHERE recipient_id=? ORDER BY id DESC LIMIT 100""",(recipient_id,))]
        item["reviews"]=[dict(r) for r in conn.execute("""SELECT status,error_code,attempts,operator,reason,created_at
            FROM occurrence_reviews WHERE recipient_id=? ORDER BY id DESC LIMIT 100""",(recipient_id,))]
        return item
    finally:
        conn.close()
