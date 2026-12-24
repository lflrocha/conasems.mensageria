"""Exclusão de conjuntos nunca disparados, preservando a auditoria."""
import hashlib
import json
import sqlite3

from ..exceptions import MensageriaError
from ..storage import get_connection
from .campaign_collection_creation import audit, validate_text
from .dispatch_lock import dispatch_lock
from .finance import FinanceService


def _rows(conn, sql, params=()):
    return [dict(row) for row in conn.execute(sql, params)]


def _one(conn, sql, params=()):
    row = conn.execute(sql, params).fetchone()
    return dict(row) if row is not None else None


def _exists(conn, sql, params=()):
    return conn.execute(sql, params).fetchone() is not None


def _table(conn, name):
    return _exists(conn, "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,))


def _set_review(conn, cid):
    c = _one(conn, "SELECT * FROM campaigns WHERE id=?", (cid,))
    if c is None:
        raise MensageriaError("Conjunto não encontrado.")
    member = _one(conn, "SELECT * FROM campaign_collection_sets WHERE campaign_id=?", (cid,))
    reasons = []
    if c["status"] in ("scheduled", "running", "paused"):
        reasons.append("Cancele o agendamento ou a execução antes de excluir.")
    if c["started_at"] is not None:
        reasons.append("Existe registro de início da execução.")
    # Evita percorrer lotes grandes já sabidamente inelegíveis.
    if reasons:
        count=conn.execute("SELECT COUNT(*) FROM campaign_recipients WHERE campaign_id=?",(cid,)).fetchone()[0]
        return {"campaign":c,"member":member,"reasons":reasons,"count":count,
                "budget":None,"events":[],"retry":None,"recipient_digest":None}
    # Status, tentativa, mensagem e horário são evidências independentes.
    if _exists(conn, """SELECT 1 FROM campaign_recipients WHERE campaign_id=?
        AND (attempts<>0 OR message_id IS NOT NULL OR last_attempt_at IS NOT NULL
             OR status NOT IN ('pending','cancelled')) LIMIT 1""", (cid,)):
        reasons.append("Existem registros fora de rascunho/cancelamento ou tentativas de disparo.")
    if _exists(conn, """SELECT 1 FROM financial_ledger l WHERE l.campaign_id=?
        OR l.recipient_id IN (SELECT id FROM campaign_recipients WHERE campaign_id=?) LIMIT 1""", (cid,cid)):
        reasons.append("Existe histórico de reserva ou lançamento financeiro.")
    if _exists(conn, """SELECT 1 FROM dispatch_audit a WHERE a.campaign_id=?
        OR a.recipient_id IN (SELECT id FROM campaign_recipients WHERE campaign_id=?) LIMIT 1""", (cid,cid)):
        reasons.append("Existe histórico de recuperação ou tentativa de disparo.")
    if _table(conn,"messaging_quota_events") and _exists(conn, """SELECT 1 FROM campaign_recipients r
        JOIN messaging_quota_events q ON q.source_key='recipient:'||r.id WHERE r.campaign_id=? LIMIT 1""", (cid,)):
        reasons.append("Existe histórico de consumo ou reserva de capacidade.")
    if _table(conn,"occurrence_reviews") and _exists(conn, """SELECT 1 FROM occurrence_reviews o
        JOIN campaign_recipients r ON r.id=o.recipient_id WHERE r.campaign_id=? LIMIT 1""",(cid,)):
        reasons.append("Existe histórico de análise de ocorrências.")
    if _exists(conn, """SELECT 1 FROM campaign_retry_links l JOIN campaign_recipients r
        ON r.id=l.source_recipient_id WHERE r.campaign_id=? LIMIT 1""",(cid,)):
        reasons.append("O conjunto é origem de um reprocessamento.")
    if _exists(conn,"SELECT 1 FROM campaign_collection_paused_sets WHERE campaign_id=?",(cid,)):
        reasons.append("O conjunto está vinculado à pausa geral.")
    budget = _one(conn,"SELECT * FROM financial_campaign_budgets WHERE campaign_id=?",(cid,))
    events = _rows(conn,"SELECT * FROM campaign_audit WHERE campaign_id=? ORDER BY id",(cid,))
    if any(e["previous_status"]=="running" or e["new_status"]=="running" for e in events):
        reasons.append("Existe histórico de execução nos eventos de auditoria.")
    retry = _one(conn,"SELECT * FROM campaign_retry_sets WHERE campaign_id=?",(cid,))
    # A impressão digital previne excluir uma seleção que mudou depois da confirmação.
    digest=hashlib.sha256()
    count=0
    for row in conn.execute("SELECT * FROM campaign_recipients WHERE campaign_id=? ORDER BY id",(cid,)):
        digest.update(json.dumps(dict(row),sort_keys=True,ensure_ascii=False).encode())
        count+=1
    return {"campaign":c,"member":member,"reasons":reasons,"count":count,
            "budget":budget,"events":events,"retry":retry,"recipient_digest":digest.hexdigest()}


def _assert_known_references(conn):
    """Impede cascatas novas/desconhecidas sobre as tabelas a excluir."""
    allowed={
        "campaigns":{"campaign_recipients","dispatch_audit","campaign_audit","financial_campaign_budgets",
                     "financial_ledger","campaign_collection_sets","campaign_retry_sets"},
        "campaign_recipients":{"dispatch_audit","financial_ledger","campaign_retry_links","occurrence_reviews"},
        "campaign_collections":{"campaign_collection_sets","financial_collection_budgets",
            "campaign_collection_control","campaign_collection_paused_sets","campaign_collection_audit","campaign_retry_sets"},
        "campaign_collection_sets":{"campaign_collection_paused_sets"},
        "campaign_retry_sets":set(),
        "campaign_retry_links":set(),
        "financial_campaign_budgets":set(),
        "financial_collection_budgets":set(),
        "campaign_audit":set(),
        "campaign_collection_audit":set(),
        "campaign_collection_control":set(),
    }
    # A lista de tabelas e FKs vem exclusivamente do esquema SQLite.
    for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'"):
        name=row[0]
        quoted='"'+name.replace('"','""')+'"'
        for fk in conn.execute("PRAGMA foreign_key_list("+quoted+")"):
            target=fk["table"]
            if target in allowed and name not in allowed[target] and fk["on_delete"].upper() not in ("NO ACTION","RESTRICT"):
                raise MensageriaError("Existe uma dependência não prevista no esquema. Exclusão bloqueada para revisão.")

def review(conn, kind, entity_id):
    if kind not in ("collection","set"):
        raise MensageriaError("Tipo de exclusão inválido.")
    parent=None
    control=None
    budget=None
    events=[]
    if kind=="collection":
        parent=_one(conn,"SELECT * FROM campaign_collections WHERE id=?",(entity_id,))
        if parent is None:
            raise MensageriaError("Campanha não encontrada.")
        ids=[r[0] for r in conn.execute("SELECT campaign_id FROM campaign_collection_sets WHERE collection_id=? ORDER BY campaign_id",(entity_id,))]
        control=_one(conn,"SELECT * FROM campaign_collection_control WHERE collection_id=?",(entity_id,))
        budget=_one(conn,"SELECT * FROM financial_collection_budgets WHERE collection_id=?",(entity_id,))
        events=_rows(conn,"SELECT * FROM campaign_collection_audit WHERE collection_id=? ORDER BY id",(entity_id,))
    else:
        ids=[entity_id]
    sets=[_set_review(conn,cid) for cid in ids]
    reasons=[]
    for item in sets:
        label=item["member"]["label"] if item["member"] else item["campaign"]["name"]
        reasons.extend(f"{label}: {reason}" for reason in item["reasons"])
    if control and control["state"]=="paused":
        reasons.append("Encerre ou cancele a pausa geral antes da exclusão.")
    if kind=="collection" and _exists(conn,"SELECT 1 FROM campaign_collection_paused_sets WHERE collection_id=?",(entity_id,)):
        reasons.append("Existem vínculos de pausa geral.")
    data={"kind":kind,"id":entity_id,"parent":parent,"control":control,"budget":budget,
          "events":events,"sets":sets,"reasons":reasons}
    token=hashlib.sha256(json.dumps(data,sort_keys=True,ensure_ascii=False).encode()).hexdigest()
    return {**data,"token":token,"allowed":not reasons,
            "name":parent["name"] if parent else sets[0]["campaign"]["name"],
            "count":sum(s["count"] for s in sets),
            "allocated":sum(s["budget"]["limit_micros"] for s in sets if s["budget"]),
            "return_collection":sets[0]["member"]["collection_id"] if kind=="set" and sets[0]["member"] else None}


def preview(kind,entity_id):
    conn=get_connection()
    try:
        conn.execute("PRAGMA query_only=ON")
        conn.execute("BEGIN")
        return review(conn,kind,entity_id)
    finally:
        conn.close()


def delete(kind,entity_id,expected,reason,actor):
    reason=validate_text(reason,"Justificativa",1000)
    with dispatch_lock():
        conn=get_connection()
        try:
            conn.execute("PRAGMA foreign_keys=ON")
            conn.execute("BEGIN IMMEDIATE")
            identity=_one(conn,"SELECT id,username,role,active FROM admin_users WHERE id=?",(actor.get("id"),))
            if not identity or identity["role"]!="admin" or not identity["active"] or identity["username"]!=actor.get("username"):
                raise MensageriaError("Somente administradores ativos podem excluir campanhas.")
            _assert_known_references(conn)
            p=review(conn,kind,entity_id)
            if not p["allowed"]:
                raise MensageriaError("Exclusão bloqueada: "+"; ".join(p["reasons"]))
            if not expected or p["token"]!=expected:
                raise MensageriaError("Os registros mudaram. Revise a confirmação novamente.")
            # Preservar as auditorias antes de remover vínculos com FK. Não copiar contatos
            # nem parâmetros para a auditoria; apenas metadados e eventos preexistentes.
            snapshot={"kind":kind,"id":entity_id,"name":p["name"],"reason":reason,
                      "collection":p["parent"],"collection_control":p["control"],
                      "collection_budget":p["budget"],"collection_events":p["events"],
                      "sets":[{k:v for k,v in s.items() if k not in ("recipient_digest","reasons")} for s in p["sets"]],
                      "recipient_count":p["count"]}
            audit(conn,actor,"campaign.delete",snapshot)
            for s in p["sets"]:
                cid=s["campaign"]["id"]
                if s["budget"]:
                    FinanceService.audit(conn,"delete_budget","campaign_budget",s["budget"]["id"],
                        s["budget"],None,actor["username"],reason)
                conn.execute("DELETE FROM financial_campaign_budgets WHERE campaign_id=?",(cid,))
                # Vínculos de retry de rascunho são removidos por CASCADE; origem é preservada.
                conn.execute("DELETE FROM campaign_retry_sets WHERE campaign_id=?",(cid,))
                conn.execute("DELETE FROM campaign_recipients WHERE campaign_id=?",(cid,))
                conn.execute("DELETE FROM campaign_audit WHERE campaign_id=?",(cid,))
                conn.execute("DELETE FROM campaign_collection_sets WHERE campaign_id=?",(cid,))
                if conn.execute("DELETE FROM campaigns WHERE id=?",(cid,)).rowcount!=1:
                    raise MensageriaError("Conjunto alterado durante a exclusão.")
            if kind=="collection":
                if p["budget"]:
                    FinanceService.audit(conn,"delete_budget","collection_budget",entity_id,
                        p["budget"],None,actor["username"],reason)
                conn.execute("DELETE FROM financial_collection_budgets WHERE collection_id=?",(entity_id,))
                conn.execute("DELETE FROM campaign_collection_control WHERE collection_id=?",(entity_id,))
                conn.execute("DELETE FROM campaign_collection_audit WHERE collection_id=?",(entity_id,))
                if conn.execute("DELETE FROM campaign_collections WHERE id=?",(entity_id,)).rowcount!=1:
                    raise MensageriaError("Campanha alterada durante a exclusão.")
            conn.commit()
            return p
        except sqlite3.IntegrityError as exc:
            conn.rollback()
            raise MensageriaError("Exclusão bloqueada por vínculo existente. Nenhum registro foi alterado.") from exc
        except BaseException:
            conn.rollback()
            raise
        finally:
            conn.close()
