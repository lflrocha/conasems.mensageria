"""Envio individual de atendimento, sem alterações nas campanhas."""
import json
import math
import os
import re
import uuid
from datetime import datetime, timezone

from ..exceptions import MensageriaError
from ..storage import get_connection
from .dispatch_lock import dispatch_lock
from .identity import resolve_contact
from . import recovery_hold

DDL = """
CREATE TABLE IF NOT EXISTS inbox_replies (
    token TEXT PRIMARY KEY,
    contact_id INTEGER NOT NULL REFERENCES contacts(id),
    user_id INTEGER NOT NULL REFERENCES admin_users(id),
    username TEXT NOT NULL,
    ip_address TEXT,
    phone TEXT NOT NULL,
    body TEXT NOT NULL,
    status TEXT NOT NULL CHECK(status IN ('prepared','sending','accepted','blocked','uncertain')),
    wamid TEXT UNIQUE,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_inbox_replies_contact ON inbox_replies(contact_id,status);
"""
VALID_TYPES = ("text", "image", "audio", "video", "document", "sticker",
               "location", "contacts", "button", "interactive")

class ReplyError(MensageriaError):
    pass


def migrate():
    conn = get_connection()
    try:
        conn.executescript(DDL)
        conn.commit()
    finally:
        conn.close()


def enabled():
    return os.getenv("MENSAGERIA_INBOX_REPLY_ENABLED", "false").strip().lower() == "true"


def now():
    return datetime.now(timezone.utc)


def eligibility(conn, contact_id, at=None, own_token=None):
    at = at or now()
    def deny(reason):
        return {"allowed":False, "reason":reason, "expires_at":None}
    if recovery_hold.active(conn):
        return deny(recovery_hold.REASON)
    if not enabled():
        return deny("Envio de respostas desabilitado.")
    test_id = os.getenv("MENSAGERIA_INBOX_REPLY_TEST_CONTACT_ID", "").strip()
    if test_id and test_id != str(contact_id):
        return deny("Envio em fase de teste para outro contato.")
    c = conn.execute("SELECT * FROM contacts WHERE id=?", (contact_id,)).fetchone()
    if not c:
        return deny("Contato inexistente.")
    # Primeira versão conservadora: não revoga nem concede consentimento.
    last = conn.execute("""SELECT action FROM contact_consents WHERE contact_id=?
        ORDER BY julianday(created_at) DESC,id DESC LIMIT 1""", (contact_id,)).fetchone()
    if not c["opt_in"] or (last and last["action"] == "opt_out"):
        return deny("Contato sem consentimento ativo.")
    if conn.execute("""SELECT 1 FROM contact_conflicts WHERE status='pending'
        AND (phone_contact_id=? OR wa_contact_id=?) LIMIT 1""", (contact_id,contact_id)).fetchone():
        return deny("Conflito de identidade pendente.")
    if conn.execute("""SELECT 1 FROM inbox_replies WHERE contact_id=?
        AND status IN ('prepared','sending','uncertain') AND token<>? LIMIT 1""",
        (contact_id,own_token or "")).fetchone():
        return deny("Existe uma resposta sem conclusão. Solicite revisão administrativa; não reenvie.")
    # Usa o timestamp original da Meta: mensagens sem timestamp, reações
    # e eventos de status não abrem a janela.
    for row in conn.execute("""SELECT wamid,message_type,payload FROM messages
        WHERE contact_id=? AND direction='inbound' AND status='received'
        AND julianday(event_at)>julianday(?) ORDER BY julianday(event_at) DESC,id DESC""",
        (contact_id,datetime.fromtimestamp(at.timestamp()-86400,timezone.utc).isoformat())):
        if row["message_type"] not in VALID_TYPES:
            continue
        try:
            msg=json.loads(row["payload"] or "{}")
            stamp=int(msg["timestamp"])
            phone=msg["from"]
            if msg["id"] != row["wamid"] or msg["type"] != row["message_type"]:
                continue
            if not isinstance(phone,str) or not re.fullmatch(r"[0-9]{8,15}",phone):
                continue
            if not 0 <= at.timestamp()-stamp < 86400:
                continue
            if resolve_contact(conn,phone) != contact_id:
                return deny("Identidade do remetente não confirmada.")
        except (ValueError,TypeError,KeyError,OverflowError,MensageriaError):
            continue
        return {"allowed":True,"reason":None,"phone":phone,
                "expires_at":datetime.fromtimestamp(stamp+86400,timezone.utc).isoformat()}
    return deny("Janela de atendimento de 24 horas encerrada ou não confirmada.")


def actor_gate(conn, contact_id, user_id):
    actor=conn.execute("SELECT role FROM admin_users WHERE id=? AND active=1",(user_id,)).fetchone()
    if actor and actor["role"]=="admin":
        return None
    if not actor or actor["role"] not in ("manager","operator"):
        return "Usuário sem autorização para responder."
    if (os.getenv("MENSAGERIA_INBOX_REPLY_STAFF_ENABLED","false").strip().lower()!="true"
            or not conn.execute("SELECT 1 FROM admin_reply_permissions WHERE user_id=?",(user_id,)).fetchone()):
        return "Envio ainda não liberado para seu usuário."
    from .inbox_workflow import state
    current=state(conn,contact_id)
    if current["workflow_status"]!="open" or current["owner_id"]!=user_id:
        return "Assuma este atendimento aberto antes de responder."
    return None


def view(conn, contact_id, user_id):
    reason=actor_gate(conn,contact_id,user_id)
    result = {"allowed":False,"reason":reason,"expires_at":None} if reason else eligibility(conn, contact_id)
    result["token"] = uuid.uuid4().hex
    return result


def audit(conn,row,action,outcome):
    conn.execute("""INSERT INTO admin_audit(user_id,username,action,outcome,ip_address,details,created_at)
        VALUES(?,?,?,?,?,?,?)""",
        (row["user_id"],row["username"],action,outcome,row["ip_address"],
         json.dumps({"contact_id":row["contact_id"],"reply_token":row["token"],"wamid":row["wamid"]}),
         now().isoformat()))


def authorize_reply(conn, state, payload, quota):
    # Invocada somente dentro da transação do controle central, antes de HTTP.
    from .messaging_quota import quota_check
    row=conn.execute("SELECT * FROM inbox_replies WHERE token=?", (state["reply_token"],)).fetchone()
    if not row or row["status"]!="prepared":
        raise ReplyError("Resposta já utilizada ou não autorizada.")
    if (payload.get("type")!="text" or payload.get("to")!=row["phone"]
        or (payload.get("text") or {}).get("body")!=row["body"]
        or payload.get("messaging_product")!="whatsapp"
        or payload.get("recipient_type")!="individual"
        or (payload.get("text") or {}).get("preview_url") is not False
        or set(payload)!={"messaging_product","recipient_type","to","type","text"}
        or set(payload["text"])!={"body","preview_url"}):
        raise ReplyError("Conteúdo divergente da resposta autorizada.")
    reason=actor_gate(conn,row["contact_id"],row["user_id"])
    if reason:
        raise ReplyError(reason)
    check=eligibility(conn,row["contact_id"],own_token=row["token"])
    if not check["allowed"] or check["phone"]!=row["phone"]:
        raise ReplyError("Janela, consentimento ou identidade não autorizados.")
    quota_check(conn,quota)
    conn.execute("""INSERT INTO messaging_quota_events
        (business_id,source_key,contact_id,occurred_at,units,source)
        VALUES(?,?,?,?,1,'inbox_http_attempt')""",
        (quota.business,"inbox:"+row["token"],row["contact_id"],math.ceil(quota.limits.clock().timestamp())))
    conn.execute("UPDATE inbox_replies SET status='sending',updated_at=? WHERE token=?",
                 (now().isoformat(),row["token"]))
    audit(conn,row,"inbox.reply_attempt","success")


def update(token,status,wamid=None):
    conn=get_connection()
    try:
        conn.execute("BEGIN IMMEDIATE")
        row=conn.execute("SELECT * FROM inbox_replies WHERE token=?", (token,)).fetchone()
        if row["status"] not in ("prepared","sending"):
            raise ReplyError("Resposta fora do estado esperado.")
        conn.execute("UPDATE inbox_replies SET status=?,wamid=COALESCE(?,wamid),updated_at=? WHERE token=?",
                     (status,wamid,now().isoformat(),token))
        row=conn.execute("SELECT * FROM inbox_replies WHERE token=?", (token,)).fetchone()
        audit(conn,row,"inbox.reply_"+status,"success" if status in ("accepted","sending") else "failure")
        conn.commit()
    finally:
        conn.close()


def send(contact_id,token,body,user_id,username,ip_address,api=None):
    from .messaging_quota import inbox_reply_context
    from .sender import Sender
    if not isinstance(token,str) or not re.fullmatch(r"[a-f0-9]{32}",token):
        raise ReplyError("Identificador inválido. Atualize a conversa.")
    body=body.strip() if isinstance(body,str) else ""
    if not body or len(body)>4096:
        raise ReplyError("Informe uma resposta de até 4.096 caracteres.")
    with dispatch_lock():
        conn=get_connection()
        try:
            conn.execute("PRAGMA foreign_keys=ON")
            conn.execute("BEGIN IMMEDIATE")
            previous=conn.execute("SELECT * FROM inbox_replies WHERE token=?", (token,)).fetchone()
            if previous:
                if previous["contact_id"]!=contact_id or previous["user_id"]!=user_id or previous["body"]!=body:
                    raise ReplyError("Identificador já utilizado.")
                return previous["status"]
            reason=actor_gate(conn,contact_id,user_id)
            if reason:
                raise ReplyError(reason)
            check=eligibility(conn,contact_id)
            if not check["allowed"]:
                raise ReplyError(check["reason"])
            # Impede duplo clique ou repetição imediata com um novo formulário.
            if conn.execute("""SELECT 1 FROM inbox_replies WHERE contact_id=? AND body=?
                AND status='accepted' AND julianday(updated_at)>julianday(?)""",
                (contact_id,body,datetime.fromtimestamp(now().timestamp()-60,timezone.utc).isoformat())).fetchone():
                raise ReplyError("Resposta idêntica enviada há menos de um minuto.")
            stamp=now().isoformat()
            conn.execute("""INSERT INTO inbox_replies(token,contact_id,user_id,username,ip_address,phone,body,status,created_at,updated_at)
                VALUES(?,?,?,?,?,?,?,'prepared',?,?)""",
                (token,contact_id,user_id,username,ip_address,check["phone"],body,stamp,stamp))
            row=conn.execute("SELECT * FROM inbox_replies WHERE token=?", (token,)).fetchone()
            audit(conn,row,"inbox.reply_prepare","success")
            conn.commit()
        finally:
            conn.close()
        wamid=None
        state=None
        try:
            sender=Sender(api)
            # O método HTTP continua sujeito à mesma autorização das campanhas.
            with inbox_reply_context(token) as state:
                response=sender.api.send_text(phone=check["phone"],message=body)
                if not state["used"]:
                    raise ReplyError("Transporte sem autorização registrada.")
                wamid=response["messages"][0]["id"]
                if not isinstance(wamid,str) or not wamid:
                    wamid=None
                    raise ReplyError("Identificador da Meta ausente.")
                # Conserva o identificador antes de registrar a mensagem normal.
                update(token,"sending",wamid)
                result=sender._register_message(check["phone"],response,"text",body=body)
                if result["identity_conflict"]:
                    raise ReplyError("Divergência de identidade na resposta Meta.")
                conn=get_connection()
                try:
                    registered=conn.execute("SELECT contact_id,direction FROM messages WHERE wamid=?", (wamid,)).fetchone()
                    if not registered or registered["contact_id"]!=contact_id or registered["direction"]!="outbound":
                        raise ReplyError("Registro da resposta não confirmado.")
                finally:
                    conn.close()
                update(token,"accepted",wamid)
            return "accepted"
        except Exception:
            # Se o HTTP foi autorizado, não presumimos que a Meta não recebeu.
            # Inclusive em erro de persistência, jamais repetir automaticamente.
            status="uncertain" if state and state["used"] else "blocked"
            update(token,status,wamid)
            return status
