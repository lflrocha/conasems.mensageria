"""Promoção conservadora de alias para telefone principal, sem fundir cadastros."""
import json
from ..exceptions import MensageriaError, InvalidPhoneError
from .identity import resolve_contact, now
from .conflicts import ConflictService
from .contacts import ContactService

META_SOURCES = frozenset(("meta_input", "meta_wa_id", "meta_response", "whatsapp"))

def legacy_target(phone):
    if not isinstance(phone, str) or len(phone) != 12 or not phone.startswith("55") or not phone.isascii() or not phone.isdigit():
        return None
    try:
        candidate, repaired = ContactService.normalize_input_phone_info(phone)
        return candidate if repaired and candidate == phone[:4] + "9" + phone[4:] else None
    except InvalidPhoneError:
        return None

def inspect(conn, contact):
    old = contact["phone"]
    target = legacy_target(old)
    if not target:
        try:
            ContactService.normalize_phone(old)
            return "valid", None
        except InvalidPhoneError:
            return "invalid_other", None
    cid = contact["id"]
    try:
        if resolve_contact(conn, old) != cid:
            return "conflict", target
        owner = resolve_contact(conn, target)
        if owner is not None and owner != cid:
            return "conflict", target
        if ConflictService.has_pending(conn, old) or ConflictService.has_pending(conn, target):
            return "conflict", target
    except MensageriaError:
        return "conflict", target
    if conn.execute("SELECT 1 FROM contact_delivery_actions WHERE contact_id=? AND action='replace_phone' LIMIT 1", (cid,)).fetchone():
        return "replaced", target
    if conn.execute("SELECT 1 FROM contact_delivery_health WHERE contact_id=? AND block_kind IS NOT NULL", (cid,)).fetchone():
        return "blocked", target
    if conn.execute("SELECT 1 FROM campaign_recipients WHERE contact_id=? AND status IN ('queued','processing','uncertain') LIMIT 1", (cid,)).fetchone():
        return "active_dispatch", target
    if conn.execute("SELECT 1 FROM inbox_replies WHERE contact_id=? AND status IN ('prepared','sending','uncertain') LIMIT 1", (cid,)).fetchone():
        return "active_reply", target
    old_alias = conn.execute("SELECT source FROM contact_aliases WHERE alias=? AND contact_id=?", (old,cid)).fetchone()
    alias = conn.execute("SELECT source FROM contact_aliases WHERE alias=? AND contact_id=?", (target,cid)).fetchone()
    if owner != cid or not alias or not old_alias:
        return "missing_alias", target
    return ("eligible_meta" if alias["source"] in META_SOURCES else "needs_confirmation"), target

def promote(conn, contact_id, candidate=None, actor=None, reason=None):
    if not conn.in_transaction:
        raise MensageriaError("A correção exige transação ativa.")
    row=conn.execute("SELECT * FROM contacts WHERE id=?", (contact_id,)).fetchone()
    if not row:
        raise MensageriaError("Contato não encontrado.")
    status, target=inspect(conn,row)
    if candidate is not None and candidate != target:
        return False
    if status=="valid":
        return False
    if actor is None:
        if status!="eligible_meta":
            return False
        username="sistema"
        uid=None
        reason="Normalização na importação; alias previamente registrado pela integração."
    else:
        if status not in ("eligible_meta","needs_confirmation"):
            raise MensageriaError("Correção bloqueada: "+status)
        user=conn.execute("SELECT id,username FROM admin_users WHERE username=? AND role='admin' AND active=1",(actor,)).fetchone()
        if not user or not reason or not reason.strip() or len(reason)>1000:
            raise MensageriaError("Informe administrador ativo e justificativa de até 1.000 caracteres.")
        uid=user["id"]
        username=user["username"]
    stamp=now()
    conn.execute("UPDATE contacts SET phone=?,updated_at=? WHERE id=? AND phone=?", (target,stamp,contact_id,row["phone"]))
    conn.execute("""INSERT INTO admin_audit(user_id,username,action,outcome,details,created_at)
        VALUES(?,?,'contact.phone_normalized','success',?,?)""",
        (uid,username,json.dumps({"contact_id":contact_id,"old_phone":row["phone"],"new_phone":target,"reason":reason},ensure_ascii=False),stamp))
    return True

def auto_promote(conn, contact_id, candidate):
    row=conn.execute("SELECT phone FROM contacts WHERE id=?", (contact_id,)).fetchone()
    old=row["phone"] if row else None
    if (isinstance(old,str) and len(old)==12 and candidate==old[:4]+"9"+old[4:]):
        return promote(conn,contact_id,candidate=candidate)
    return False

def preferred_phone(conn, contact_id, incoming):
    """Não rebaixa um telefone canônico quando a Meta usa seu alias antigo."""
    if not isinstance(incoming,str) or len(incoming)!=12 or not incoming.startswith("55"):
        return incoming
    row=conn.execute("SELECT phone FROM contacts WHERE id=?", (contact_id,)).fetchone()
    current=row["phone"] if row else None
    if current and current==incoming[:4]+"9"+incoming[4:] and legacy_target(incoming)==current:
        if resolve_contact(conn,current)==contact_id and resolve_contact(conn,incoming)==contact_id:
            return current
    return incoming
