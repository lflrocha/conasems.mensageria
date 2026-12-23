"""Cria somente rascunhos, sem autorizar orçamento nem iniciar disparos."""
import hashlib
import json
from collections import Counter
from ..storage import get_connection
from ..retry_schema import STATEMENTS
from ..exceptions import MensageriaError
from .retry_gate import CODES,source_row,source_reason
from .collection_gate import assert_collection_open
from .campaign_collection_creation import validate_text,normalized,audit,timestamp
from .campaign_validation import CampaignValidationService
from .recipients import RecipientService
from .template_variables import TemplateVariables

MAX_ROWS=10000
EXCLUSIONS={
    "origem_nao_concluida":"Origem não concluída ou tentativa inválida",
    "limite_reprocessamento":"Já é um reprocessamento",
    "codigo_nao_permitido":"Código não elegível para reenvio",
    "dados_originais_divergentes":"Telefone ou parâmetros originais não comprovados",
    "falha_nao_confirmada":"Falha não comprovada nos eventos da Meta",
    "aguardando_intervalo":"Aguardando intervalo mínimo de 30 minutos",
    "template_alterado":"Template alterado ou sem referência original",
    "ja_reprocessado":"Já vinculado a outro reprocessamento",
    "outro_envio_existente":"Outro registro de envio para o mesmo contato",
    "invalid_parameters":"Parâmetros inválidos",
    "without_consent":"Sem consentimento","blocked_error":"Bloqueado por erro",
    "blocked_manual":"Bloqueado manualmente","missing_phone":"Telefone ausente",
    "invalid_phone":"Telefone inválido","identity_conflict":"Conflito de identidade",
    "possible_duplicate":"Possível duplicidade",
}

def migrate():
    conn=get_connection()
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

def _preview(conn,collection_id,code="",source_set=None):
    if code and code not in CODES:
        raise MensageriaError("Código não autorizado para reprocessamento.")
    parent=conn.execute("SELECT * FROM campaign_collections WHERE id=?",(collection_id,)).fetchone()
    if not parent:
        raise MensageriaError("Campanha não encontrada.")
    assert_collection_open(conn,collection_id)
    sets=[dict(r) for r in conn.execute("""SELECT s.campaign_id AS id,s.label
        FROM campaign_collection_sets s JOIN campaigns c ON c.id=s.campaign_id
        WHERE s.collection_id=? AND c.status='completed' ORDER BY s.campaign_id""",(collection_id,))]
    if source_set is not None and source_set not in [r["id"] for r in sets]:
        raise MensageriaError("Selecione um conjunto concluído desta campanha.")
    query="""SELECT r.id FROM campaign_recipients r JOIN campaign_collection_sets s ON s.campaign_id=r.campaign_id
        WHERE s.collection_id=? AND r.status='failed'"""
    params=[collection_id]
    if code:
        query+=" AND r.error_code=?"; params.append(code)
    if source_set is not None:
        query+=" AND r.campaign_id=?"; params.append(source_set)
    template=RecipientService._get_template(conn,dict(parent))
    if template["status"]!="APPROVED":
        raise MensageriaError("Template não aprovado.")
    fingerprint=CampaignValidationService._fingerprint(template)
    variables=TemplateVariables(template)
    rows=[]; excluded=Counter(); codes=Counter()
    for candidate in conn.execute(query+" ORDER BY r.id",params):
        row=source_row(conn,candidate[0])
        reason=source_reason(conn,row,fingerprint=fingerprint)
        if not reason:
            eligible,reason=RecipientService.eligibility(conn,{"id":row["contact_id"],"opt_in":row["opt_in"],
                "phone":row["phone"],"wa_id":row["wa_id"],"name":row["name"]})
            if eligible:
                try:
                    values=json.loads(row["parameters"])
                    if not isinstance(values,list):
                        raise MensageriaError("Parâmetros inválidos.")
                    variables.validate(values)
                except (ValueError,TypeError,MensageriaError):
                    reason="invalid_parameters"
        if reason:
            excluded[reason]+=1
        else:
            data=dict(row)
            rows.append(data)
            codes[str(row["error_code"])]+=1
    # Inclui versão da elegibilidade e dos eventos, além do escopo selecionado.
    token=hashlib.sha256(json.dumps([collection_id,code,source_set,fingerprint,
        [[r["id"],r["message_id"],r["event_id"],r["updated_at"],r["parameters"],r["phone"]]
         for r in rows]],ensure_ascii=False,separators=(",",":")).encode()).hexdigest()
    return {"parent":dict(parent),"sets":sets,"rows":rows,"excluded":dict(excluded),
            "codes":dict(codes),"total":len(rows),"token":token,"fingerprint":fingerprint}

def preview(collection_id,code="",source_set=None):
    conn=get_connection()
    try:
        conn.execute("BEGIN")
        result=_preview(conn,collection_id,code,source_set)
        result.pop("rows")
        return result
    finally:
        conn.close()

def create(collection_id,code,source_set,label,reason,expected,actor):
    label=validate_text(label,"Nome do conjunto",100)
    reason=validate_text(reason,"Justificativa",1000)
    conn=get_connection()
    try:
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("BEGIN IMMEDIATE")
        p=_preview(conn,collection_id,code,source_set)
        if p["token"]!=expected:
            raise MensageriaError("A seleção mudou. Execute a prévia novamente.")
        if not 0<p["total"]<=MAX_ROWS:
            raise MensageriaError("Selecione de 1 a 10.000 falhas elegíveis, filtrando por conjunto ou código.")
        if any(normalized(r[0])==normalized(label) for r in conn.execute(
            "SELECT label FROM campaign_collection_sets WHERE collection_id=?",(collection_id,))):
            raise MensageriaError("Já existe um conjunto com esse nome.")
        parent=p["parent"]; stamp=timestamp()
        cid=conn.execute("""INSERT INTO campaigns(name,description,template_name,language,status,created_by,created_at,updated_at)
            VALUES(?,?,?,?,'draft',?,?,?)""",(parent["name"]+" - "+label,reason,
            parent["template_name"],parent["language"],actor["username"],stamp,stamp)).lastrowid
        conn.execute("""INSERT INTO campaign_collection_sets(campaign_id,collection_id,label,linked_by,linked_at)
            VALUES(?,?,?,?,?)""",(cid,collection_id,label,actor["username"],stamp))
        conn.execute("INSERT INTO campaign_retry_sets VALUES(?,?,?,?,?)",(cid,collection_id,reason,actor["username"],stamp))
        for row in p["rows"]:
            rid=conn.execute("""INSERT INTO campaign_recipients(campaign_id,contact_id,parameters,status,created_at,updated_at)
                VALUES(?,?,?,'pending',?,?)""",(cid,row["contact_id"],row["parameters"],stamp,stamp)).lastrowid
            conn.execute("""INSERT INTO campaign_retry_links(recipient_id,source_recipient_id,source_message_id,
                source_error_code,source_error_event_id,source_phone,source_template_fingerprint,created_at)
                VALUES(?,?,?,?,?,?,?,?)""",(rid,row["id"],row["message_id"],str(row["error_code"]),row["event_id"],
                    row["phone"],p["fingerprint"],stamp))
        audit(conn,actor,"campaign_collection.retry_create",{"collection_id":collection_id,"campaign_id":cid,
              "codes":p["codes"],"total":p["total"],"reason":reason})
        conn.commit()
        return cid
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()

def draft_review(conn,campaign_id):
    from .retry_gate import retry_allowed,is_retry_set
    if not is_retry_set(conn,campaign_id):
        return None
    campaign=RecipientService._get_campaign(conn,campaign_id)
    if campaign["status"]!="draft":
        return None
    try:
        template=RecipientService._get_template(conn,campaign)
        fingerprint=CampaignValidationService._fingerprint(template) if template["status"]=="APPROVED" else None
    except MensageriaError:
        fingerprint=None
    rejected=[]
    for r in conn.execute("""SELECT r.id AS recipient_id,c.* FROM campaign_recipients r
        JOIN contacts c ON c.id=r.contact_id WHERE r.campaign_id=?
        AND r.status='pending' AND r.attempts=0 AND r.message_id IS NULL ORDER BY r.id""",(campaign_id,)):
        if (fingerprint is None or not retry_allowed(conn,r["recipient_id"],fingerprint)
            or not RecipientService.eligibility(conn,dict(r))[0]):
            rejected.append(r["recipient_id"])
    token=hashlib.sha256(json.dumps([campaign_id,rejected]).encode()).hexdigest()
    return {"ids":rejected,"count":len(rejected),"token":token}

def remove_invalid(campaign_id,expected,actor):
    conn=get_connection()
    try:
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("BEGIN IMMEDIATE")
        r=draft_review(conn,campaign_id)
        if not r or not r["count"] or r["token"]!=expected:
            raise MensageriaError("A seleção mudou. Atualize a página.")
        conn.executemany("""DELETE FROM campaign_recipients WHERE id=? AND campaign_id=?
            AND status='pending' AND attempts=0 AND message_id IS NULL""",
            [(i,campaign_id) for i in r["ids"]])
        conn.execute("""UPDATE campaigns SET updated_at=?,validated_at=NULL,
            template_fingerprint=NULL,validation_report=NULL WHERE id=?""",(timestamp(),campaign_id))
        audit(conn,actor,"campaign_collection.retry_remove_invalid",{"campaign_id":campaign_id,"ids":r["ids"]})
        conn.commit()
        return r["count"]
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
