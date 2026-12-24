"""Intervenções administrativas. Números anteriores nunca são reaproveitados."""
from ..storage import get_connection
from ..exceptions import MensageriaError
from ..contact_corrections_schema import STATEMENTS
from .contact_delivery import refresh_contact, now
from .contacts import ContactService
from .identity import brazilian_candidates, resolve_contact
from .conflicts import ConflictService
from .admin_contacts import AdminContactService

REASONS = {
    "wrong_number": "Número incorreto ou de outra pessoa",
    "invalid_number": "Número inválido ou desativado",
    "review": "Bloqueio preventivo para revisão",
    "other": "Outro motivo",
}

def migrate():
    conn = get_connection()
    try:
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("BEGIN IMMEDIATE")
        for sql in STATEMENTS:
            conn.execute(sql)
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()

def history(conn, contact_id):
    rows=conn.execute("""SELECT * FROM contact_delivery_actions
        WHERE contact_id=? OR replacement_id=? ORDER BY id DESC""",
        (contact_id,contact_id)).fetchall()
    return [dict(r) for r in rows]

def replacement(conn, contact_id):
    return conn.execute("""SELECT replacement_id FROM contact_delivery_actions
        WHERE contact_id=? AND action='replace_phone'""",(contact_id,)).fetchone()

def _record(conn, contact, health, action, reason_code, reason, actor,
            reset=None, new=None):
    ts=now()
    conn.execute("""INSERT INTO contact_delivery_actions
        (contact_id,action,reason_code,reason,previous_block,previous_reason,
         previous_blocked_at,previous_streak,reset_message_id,replacement_id,
         old_phone,new_phone,operator,operator_id,created_at)
        VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (contact["id"],action,reason_code,reason,health["block_kind"],
         health["block_reason"],health["blocked_at"],health["consecutive_failures"],
         reset,new["id"] if new else None,contact["phone"],
         new["phone"] if new else None,actor["username"],actor["id"],ts))
    AdminContactService._audit(conn,actor,"contact.delivery."+action,
        {"contact_id":contact["id"],"reason_code":reason_code,
         "replacement_id":new["id"] if new else None})

def _prevent_active_queue(conn, contact_id):
    if conn.execute("""SELECT 1 FROM campaign_recipients
        WHERE contact_id=? AND status IN ('queued','processing','uncertain') LIMIT 1""",
        (contact_id,)).fetchone():
        raise MensageriaError("Há envios pendentes, em processamento ou incertos para este contato. Resolva a fila antes de reativar.")

def apply_in_transaction(conn, contact_id, action, reason, actor, reason_code="", phone="", expected=None, batch=False):
    reason=(reason or "").strip()
    if action not in ("block","reactivate","replace_phone"):
        raise MensageriaError("Operação inválida.")
    if action=="block" and reason_code not in REASONS:
        raise MensageriaError("Selecione o motivo do bloqueio.")
    if not reason and action=="block" and not batch and reason_code!="other":
        reason=REASONS[reason_code]
    if not reason or len(reason)>1000:
        raise MensageriaError("Informe uma justificativa de até 1.000 caracteres.")
    new_phone=ContactService.normalize_phone(phone) if action=="replace_phone" else None
    contact=AdminContactService._get(conn,contact_id)
    if replacement(conn,contact_id):
        raise MensageriaError("Este número já foi substituído. Consulte o novo cadastro.")
    health=refresh_contact(conn,contact_id)
    if expected is not None and expected != (health["block_kind"] or ""):
        raise MensageriaError("O estado do contato mudou. Reabra a operação.")
    ts=now()
    new=None
    if action=="block":
        if health["block_kind"]=="manual":
            raise MensageriaError("O contato já está bloqueado manualmente.")
        _record(conn,contact,health,action,reason_code,reason,actor)
        conn.execute("""UPDATE contact_delivery_health SET block_kind='manual',
            blocked_at=?,block_reason=?,updated_at=? WHERE contact_id=?""",
            (ts,REASONS[reason_code] if reason==REASONS[reason_code] else REASONS[reason_code]+": "+reason,ts,contact_id))
    elif action=="reactivate":
        if not health["block_kind"] and not (batch and health["consecutive_failures"]>0):
            raise MensageriaError("O contato não está bloqueado nem possui falhas pendentes.")
        _prevent_active_queue(conn,contact_id)
        normalized=ContactService.normalize_phone(contact["phone"])
        if ConflictService.has_pending(conn,normalized):
            raise MensageriaError("Resolva o conflito de identidade antes de reativar.")
        reset=conn.execute("SELECT COALESCE(MAX(id),0) FROM messages WHERE contact_id=?",
                           (contact_id,)).fetchone()[0]
        _record(conn,contact,health,action,"verified",reason,actor,reset=reset)
        conn.execute("""UPDATE contact_delivery_health SET block_kind=NULL,
            blocked_at=NULL,block_reason=NULL,consecutive_failures=0,updated_at=?
            WHERE contact_id=?""",(ts,contact_id))
        refresh_contact(conn,contact_id)
    else:
        if not health["block_kind"]:
            if not batch or health["consecutive_failures"]<=0:
                raise MensageriaError("Bloqueie o número anterior antes de substituí-lo.")
        if conn.execute("""SELECT 1 FROM campaign_recipients WHERE contact_id=?
            AND status IN ('processing','uncertain') LIMIT 1""",(contact_id,)).fetchone():
            raise MensageriaError("Existem envios em processamento ou incertos para este número.")
        for identifier in brazilian_candidates(new_phone):
            if resolve_contact(conn,identifier) is not None or ConflictService.has_pending(conn,identifier):
                raise MensageriaError("O novo número já está associado a um cadastro ou conflito. Não é possível substituir automaticamente.")
        result=ContactService._upsert(conn,new_phone,contact["name"])
        if not result["created"]:
            raise MensageriaError("O novo número já está cadastrado.")
        new=result["contact"]
        _record(conn,contact,health,action,"wrong_number",reason,actor,new=new)
        # Grupos representam a vinculação atual; campanhas e mensagens não mudam.
        conn.execute("""INSERT INTO contact_group_members(group_id,contact_id,added_by,created_at)
            SELECT group_id,?,?,? FROM contact_group_members WHERE contact_id=?""",
            (new["id"],actor["username"],ts,contact_id))
        conn.execute("DELETE FROM contact_group_members WHERE contact_id=?",(contact_id,))
        conn.execute("""UPDATE contact_delivery_health SET block_kind='manual',blocked_at=?,
            block_reason=?,updated_at=? WHERE contact_id=?""",
            (ts,"Número substituído: "+reason,ts,contact_id))
        # Não transfere opt-in: o titular do novo número precisa de evidência.
    return new["id"] if new else contact_id

def apply(contact_id, action, reason, actor, reason_code="", phone="", expected=None):
    conn=get_connection()
    try:
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("BEGIN IMMEDIATE")
        result=apply_in_transaction(conn,contact_id,action,reason,actor,reason_code,phone,expected)
        conn.commit()
        return result
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
