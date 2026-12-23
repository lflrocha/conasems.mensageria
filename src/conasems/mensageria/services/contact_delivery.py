"""Apuração de resultados de entrega com bloqueio conservador e permanente até revisão."""
from datetime import datetime, timezone
from ..contact_delivery_schema import STATEMENTS
from ..contact_corrections_schema import STATEMENTS as CORRECTION_STATEMENTS
from ..exceptions import MensageriaError
from ..storage import get_connection

LIMIT=3
# Código de falha de entrega observado no histórico. Não inclui erros de serviço,
# limites, templates, orçamento, mensagens incertas nem impedimentos locais.
DELIVERY_CODES=frozenset(("131026",))
BLOCK_LABELS={"error":"Bloqueado por erro","manual":"Bloqueado manualmente"}
STATUS_LABELS={"active":"Ativo","no_consent":"Sem consentimento","opt_out":"Opt-out",
               "blocked_error":"Bloqueado por erro","blocked_manual":"Bloqueado manualmente"}
STATUS_SQL="""CASE WHEN c.opt_in=0 AND c.opt_out_at IS NOT NULL THEN 'opt_out'
    WHEN h.block_kind='manual' THEN 'blocked_manual'
    WHEN h.block_kind='error' THEN 'blocked_error'
    WHEN c.opt_in=1 THEN 'active' ELSE 'no_consent' END"""

class DeliveryBlocked(MensageriaError):
    def __init__(self, kind):
        self.reason="blocked_"+kind
        super().__init__(BLOCK_LABELS[kind])

def now():
    return datetime.now(timezone.utc).isoformat()

def block_kind(conn, contact_id):
    row=conn.execute("SELECT block_kind FROM contact_delivery_health WHERE contact_id=?",(contact_id,)).fetchone()
    return row["block_kind"] if row else None

def assert_campaign_allowed(conn, contact_id):
    kind=block_kind(conn,contact_id)
    if kind:
        raise DeliveryBlocked(kind)

def refresh_contact(conn, contact_id):
    """Uma linha por mensagem (não por webhook). Deve estar na transação do chamador."""
    reset=conn.execute("""SELECT COALESCE(MAX(reset_message_id),0)
        FROM contact_delivery_actions WHERE contact_id=? AND action='reactivate'""",(contact_id,)).fetchone()[0]
    rows=conn.execute("""
        SELECT m.id,m.status,m.status_at,
            (SELECT error_code FROM message_status e
                WHERE e.message_id=m.id AND e.status='failed'
                ORDER BY julianday(e.event_at) DESC,e.id DESC LIMIT 1) AS error_code
        FROM messages m WHERE m.contact_id=? AND m.direction='outbound'
        ORDER BY julianday(COALESCE(m.event_at,m.created_at)),m.id
    """,(contact_id,))
    outbound=delivered=read_count=failed=delivery_failures=consecutive=0
    last_delivery=last_failure=None
    for row in rows:
        outbound+=1
        if row["status"] in ("delivered","read"):
            delivered+=1
            read_count+=int(row["status"]=="read")
            if row["id"]>reset:
                consecutive=0
            if row["status_at"] and (not last_delivery or row["status_at"]>last_delivery):
                last_delivery=row["status_at"]
        elif row["status"]=="failed":
            failed+=1
            if row["status_at"] and (not last_failure or row["status_at"]>last_failure):
                last_failure=row["status_at"]
            if str(row["error_code"]) in DELIVERY_CODES:
                delivery_failures+=1
                if row["id"]>reset:
                    consecutive+=1
        # Estados ainda sem confirmação e falhas de outra natureza não
        # são resultados de entregabilidade; não incrementam nem zeram.
    stamp=now()
    block="error" if consecutive>=LIMIT else None
    conn.execute("""INSERT INTO contact_delivery_health
        (contact_id,outbound,delivered,read_count,failed,delivery_failures,consecutive_failures,
         last_delivery_at,last_failure_at,block_kind,blocked_at,block_reason,updated_at)
        VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)
        ON CONFLICT(contact_id) DO UPDATE SET
          outbound=excluded.outbound, delivered=excluded.delivered, read_count=excluded.read_count,
          failed=excluded.failed,delivery_failures=excluded.delivery_failures,
          consecutive_failures=excluded.consecutive_failures,
          last_delivery_at=excluded.last_delivery_at,last_failure_at=excluded.last_failure_at,
          block_kind=COALESCE(contact_delivery_health.block_kind,excluded.block_kind),
          blocked_at=COALESCE(contact_delivery_health.blocked_at,excluded.blocked_at),
          block_reason=COALESCE(contact_delivery_health.block_reason,excluded.block_reason),
          updated_at=excluded.updated_at""",
          (contact_id,outbound,delivered,read_count,failed,delivery_failures,consecutive,
           last_delivery,last_failure,block,stamp if block else None,
           "Três falhas consecutivas de entrega (131026)." if block else None,stamp))
    return dict(conn.execute("SELECT * FROM contact_delivery_health WHERE contact_id=?",(contact_id,)).fetchone())

def refresh_message(conn,message_id):
    row=conn.execute("SELECT contact_id FROM messages WHERE id=? AND direction='outbound'",(message_id,)).fetchone()
    if row:
        refresh_contact(conn,row["contact_id"])

def migrate(confirm=False):
    conn=get_connection()
    try:
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("BEGIN IMMEDIATE")
        for sql in STATEMENTS+CORRECTION_STATEMENTS:
            conn.execute(sql)
        ids=conn.execute("SELECT DISTINCT contact_id FROM messages WHERE direction='outbound'").fetchall()
        for row in ids:
            refresh_contact(conn,row["contact_id"])
        counts=dict(conn.execute("""SELECT COUNT(*) AS contatos_apurados,
            COALESCE(SUM(delivered),0) AS entregues,COALESCE(SUM(read_count),0) AS lidas,
            COALESCE(SUM(failed),0) AS falhas,COALESCE(SUM(delivery_failures),0) AS falhas_entrega,
            COUNT(CASE WHEN consecutive_failures=1 THEN 1 END) AS uma_falha,
            COUNT(CASE WHEN consecutive_failures=2 THEN 1 END) AS duas_falhas,
            COUNT(CASE WHEN block_kind='error' THEN 1 END) AS bloqueados_por_erro
            FROM contact_delivery_health""").fetchone())
        if confirm:
            conn.commit()
        else:
            conn.rollback()
        return {"modo":"confirmado" if confirm else "simulacao",**counts}
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
