"""Criação de campanhas e conjuntos sem acionar envio."""
import json
import unicodedata
from datetime import datetime, timezone
from uuid import uuid4
from ..exceptions import MensageriaError
from .collection_gate import assert_collection_open


def normalized(value):
    return unicodedata.normalize("NFKC", str(value or "").strip()).casefold()


def validate_text(value, field, maximum, required=True):
    value = str(value or "").strip()
    if (required and not value) or len(value) > maximum:
        raise MensageriaError(f"{field}: informe até {maximum} caracteres.")
    return value


def timestamp():
    return datetime.now(timezone.utc).isoformat()


def audit(conn, actor, action, details):
    conn.execute("""
        INSERT INTO admin_audit(user_id,username,action,outcome,details,created_at)
        VALUES(?,?,?,'success',?,?)
    """, (actor["id"], actor["username"], action,
          json.dumps(details, ensure_ascii=False), timestamp()))


def approved_templates(conn):
    # A escolha segue a mesma regra usada pela validação de campanhas:
    # registro mais recente do par nome/idioma.
    return [dict(r) for r in conn.execute("""
        SELECT t.id,t.name,t.language,t.category FROM templates t
        WHERE t.status='APPROVED' AND t.language IS NOT NULL
        AND t.id=(SELECT k.id FROM templates k
                  WHERE k.name=t.name AND k.language=t.language
                  ORDER BY k.updated_at DESC,k.id DESC LIMIT 1)
        ORDER BY t.name,t.language
    """)]


def create_collection(conn, *, name, template_id, actor):
    name = validate_text(name, "Nome da campanha", 200)
    if conn.in_transaction:
        raise MensageriaError("Transação já iniciada.")
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("BEGIN IMMEDIATE")
    try:
        selected = next((t for t in approved_templates(conn)
                         if str(t["id"]) == str(template_id)), None)
        if not selected:
            raise MensageriaError("Selecione um template aprovado e sincronizado.")
        if any(normalized(r[0]) == normalized(name) for r in conn.execute(
            "SELECT name FROM campaign_collections"
        )):
            raise MensageriaError("Já existe uma campanha com esse nome.")
        cid = conn.execute("""
            INSERT INTO campaign_collections
            (collection_key,name,template_name,language,created_by,created_at)
            VALUES(?,?,?,?,?,?)
        """, ("campaign-"+uuid4().hex, name, selected["name"], selected["language"],
              actor["username"],timestamp())).lastrowid
        audit(conn,actor,"campaign_collection.create",
              {"collection_id":cid,"name":name,"template":selected["name"],
               "language":selected["language"]})
        conn.commit()
        return cid
    except BaseException:
        conn.rollback()
        raise


def create_set(conn, *, collection_id, label, description="", actor):
    label = validate_text(label, "Nome do conjunto", 100)
    description = validate_text(description, "Descrição", 2000, required=False)
    if conn.in_transaction:
        raise MensageriaError("Transação já iniciada.")
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("BEGIN IMMEDIATE")
    try:
        parent = conn.execute("SELECT * FROM campaign_collections WHERE id=?",
                              (collection_id,)).fetchone()
        if parent is None:
            raise MensageriaError("Campanha não encontrada.")
        assert_collection_open(conn, collection_id)
        template = conn.execute("""
            SELECT status FROM templates WHERE name=? AND language=?
            ORDER BY updated_at DESC,id DESC LIMIT 1
        """, (parent["template_name"], parent["language"])).fetchone()
        if not template or template["status"] != "APPROVED":
            raise MensageriaError("O template da campanha não está aprovado.")
        if any(normalized(r[0]) == normalized(label) for r in conn.execute("""
            SELECT label FROM campaign_collection_sets WHERE collection_id=?
        """, (collection_id,))):
            raise MensageriaError("Já existe um conjunto com esse nome nesta campanha.")
        now = timestamp()
        cid = conn.execute("""
            INSERT INTO campaigns(name,description,template_name,language,status,
                created_by,created_at,updated_at)
            VALUES(?,?,?,?,'draft',?,?,?)
        """, (parent["name"]+" - "+label,description,parent["template_name"],
              parent["language"],actor["username"],now,now)).lastrowid
        conn.execute("""
            INSERT INTO campaign_collection_sets(campaign_id,collection_id,label,linked_by,linked_at)
            VALUES(?,?,?,?,?)
        """, (cid,collection_id,label,actor["username"],now))
        audit(conn,actor,"campaign_collection.set_create",
              {"collection_id":collection_id,"campaign_id":cid,"label":label})
        conn.commit()
        return cid
    except BaseException:
        conn.rollback()
        raise


def collection_for_set(conn, campaign_id):
    # Bases antigas, ainda sem agrupamentos, não têm conjuntos vinculados.
    if not conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='campaign_collection_sets'").fetchone():
        return None
    return conn.execute("""
        SELECT p.id,p.name,p.template_name,p.language
        FROM campaign_collection_sets s JOIN campaign_collections p ON p.id=s.collection_id
        WHERE s.campaign_id=?
    """, (campaign_id,)).fetchone()


def cross_set_duplicate(conn, collection_id, campaign_id, contact_id):
    if collection_id is None:
        return False
    return conn.execute("""
        SELECT 1 FROM campaign_collection_sets s
        JOIN campaign_recipients r ON r.campaign_id=s.campaign_id
        WHERE s.collection_id=? AND s.campaign_id<>? AND r.contact_id=?
        LIMIT 1
    """, (collection_id,campaign_id,contact_id)).fetchone() is not None
