"""Reprocessamento conservador: somente falhas temporárias comprovadas por webhook."""
import json
from ..exceptions import MensageriaError

CODES={"131016":"Serviço temporariamente indisponível","130429":"Limite de velocidade da API"}
# Política local: margem de 30 minutos após falha, no máximo um reenvio.
REASON="retry_source_invalid"

class RetryBlocked(MensageriaError):
    reason=REASON

def is_retry_set(conn,campaign_id):
    # Compatibilidade com bases antigas de testes. A migração é obrigatória na produção.
    if not conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='campaign_retry_sets'").fetchone():
        return False
    return conn.execute("SELECT 1 FROM campaign_retry_sets WHERE campaign_id=?",(campaign_id,)).fetchone() is not None

def source_row(conn,recipient_id):
    return conn.execute("""SELECT r.*, c.status AS campaign_status,c.template_name,c.language,
        c.template_fingerprint,s.collection_id,p.template_name AS parent_template,p.language AS parent_language,
        m.status AS message_status,m.contact_id AS message_contact,m.direction AS message_direction,
        m.template_name AS message_template,m.payload AS message_payload,m.body AS message_body,e.id AS event_id,e.error_code AS event_code,
        e.event_at AS event_at, julianday(e.event_at)<=julianday('now','-30 minutes') AS cooled,
        EXISTS(SELECT 1 FROM message_status ok WHERE ok.message_id=m.id
           AND ok.status IN ('delivered','read')) AS was_delivered,
        ct.phone,ct.opt_in,ct.wa_id,ct.name
        FROM campaign_recipients r JOIN campaigns c ON c.id=r.campaign_id
        JOIN campaign_collection_sets s ON s.campaign_id=c.id
        JOIN campaign_collections p ON p.id=s.collection_id
        JOIN contacts ct ON ct.id=r.contact_id
        LEFT JOIN messages m ON m.id=r.message_id
        LEFT JOIN message_status e ON e.id=(SELECT id FROM message_status WHERE message_id=m.id
          AND status='failed' ORDER BY julianday(event_at) DESC,id DESC LIMIT 1)
        WHERE r.id=?""",(recipient_id,)).fetchone()

def source_reason(conn,row,other_recipient=None,fingerprint=None):
    if not row or row["campaign_status"]!="completed" or row["status"]!="failed" or row["attempts"]!=1:
        return "origem_nao_concluida"
    if is_retry_set(conn,row["campaign_id"]):
        return "limite_reprocessamento"
    if str(row["error_code"]) not in CODES:
        return "codigo_nao_permitido"
    if (row["message_status"]!="failed" or row["message_contact"]!=row["contact_id"]
        or row["message_direction"]!="outbound" or row["was_delivered"]
        or row["event_id"] is None or str(row["event_code"])!=str(row["error_code"])
        or row["message_template"]!=row["template_name"]):
        return "falha_nao_confirmada"
    try:
        response=json.loads(row["message_payload"])
        body=json.loads(row["message_body"])
        if (str(response["contacts"][0]["input"]).lstrip("+")!=str(row["phone"]).lstrip("+")
            or body["parameters"]!=json.loads(row["parameters"])):
            return "dados_originais_divergentes"
    except (ValueError,TypeError,IndexError,KeyError,AttributeError):
        return "dados_originais_divergentes"
    if not row["cooled"]:
        return "aguardando_intervalo"
    if (not row["template_fingerprint"] or row["template_name"]!=row["parent_template"]
        or row["language"]!=row["parent_language"]
        or (fingerprint is not None and row["template_fingerprint"]!=fingerprint)):
        return "template_alterado"
    link=conn.execute("SELECT recipient_id FROM campaign_retry_links WHERE source_recipient_id=?",
                      (row["id"],)).fetchone()
    if link and link[0]!=other_recipient:
        return "ja_reprocessado"
    if conn.execute("""SELECT 1 FROM campaign_recipients r JOIN campaign_collection_sets s
        ON s.campaign_id=r.campaign_id WHERE s.collection_id=? AND r.contact_id=?
        AND r.id<>? AND r.id<>? LIMIT 1""",
        (row["collection_id"],row["contact_id"],row["id"],other_recipient or -1)).fetchone():
        return "outro_envio_existente"
    return None

def retry_allowed(conn,recipient_id,fingerprint=None):
    base=conn.execute("SELECT campaign_id FROM campaign_recipients WHERE id=?",(recipient_id,)).fetchone()
    if not base:
        return False
    if not is_retry_set(conn,base[0]):
        return True
    recipient=conn.execute("""SELECT r.*,c.template_name,c.language,c.template_fingerprint,
        s.collection_id,ct.phone,ct.opt_in FROM campaign_recipients r JOIN campaigns c ON c.id=r.campaign_id
        LEFT JOIN campaign_collection_sets s ON s.campaign_id=r.campaign_id
        JOIN contacts ct ON ct.id=r.contact_id WHERE r.id=?""",(recipient_id,)).fetchone()
    if not recipient:
        return False
    if not recipient["opt_in"]:
        return False
    link=conn.execute("SELECT * FROM campaign_retry_links WHERE recipient_id=?",(recipient_id,)).fetchone()
    marker=conn.execute("SELECT collection_id FROM campaign_retry_sets WHERE campaign_id=?",(recipient["campaign_id"],)).fetchone()
    if not link or not marker:
        return False
    source=source_row(conn,link["source_recipient_id"])
    fp=fingerprint or recipient["template_fingerprint"] or link["source_template_fingerprint"]
    if source_reason(conn,source,recipient_id,fp):
        return False
    return bool(recipient["collection_id"]==marker[0]==source["collection_id"]
        and recipient["contact_id"]==source["contact_id"]
        and recipient["parameters"]==source["parameters"]
        and recipient["template_name"]==source["template_name"]
        and recipient["language"]==source["language"]
        and recipient["phone"]==link["source_phone"]
        and source["message_id"]==link["source_message_id"]
        and source["event_id"]==link["source_error_event_id"]
        and str(source["error_code"])==link["source_error_code"]
        and source["template_fingerprint"]==link["source_template_fingerprint"]==fp)

def assert_retry_allowed(conn,recipient_id):
    if not retry_allowed(conn,recipient_id):
        raise RetryBlocked("Origem do reprocessamento não é mais elegível.")
