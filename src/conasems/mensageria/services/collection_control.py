"""Controle atômico de todos os conjuntos, sem envio de mensagens."""
import json
from ..storage import get_connection
from ..exceptions import MensageriaError
from .identity import now
from .dispatch_lock import dispatch_lock
from .campaign_control import CampaignControlService
from .collection_gate import collection_state

TERMINAL = ("completed", "cancelled")
ACTIONS = {
    "pause": ("Pausar campanha", "campaigns.pause"),
    "resume": ("Retomar campanha", "campaigns.resume"),
    "cancel": ("Cancelar campanha", "campaigns.cancel"),
    "finish": ("Encerrar campanha", "campaigns.finish"),
}


def members(conn, collection_id):
    return conn.execute("""
        SELECT c.* FROM campaigns c JOIN campaign_collection_sets s ON s.campaign_id=c.id
        WHERE s.collection_id=? ORDER BY c.id
    """, (collection_id,)).fetchall()


def marked(conn, collection_id):
    return {row[0] for row in conn.execute("""
        SELECT campaign_id FROM campaign_collection_paused_sets WHERE collection_id=?
    """, (collection_id,))}


def history(conn, collection_id, limit=50):
    data = []
    for row in conn.execute("""
        SELECT * FROM campaign_collection_audit WHERE collection_id=?
        ORDER BY id DESC LIMIT ?
    """, (collection_id, limit)):
        item = dict(row)
        item["details"] = json.loads(item["details"])
        data.append(item)
    return data


class CollectionControlService:
    def execute(self, collection_id, action, operator, reason):
        control = CampaignControlService()
        control._validate_operator(operator, reason)
        if len(reason) > 2000 or action not in ACTIONS:
            raise MensageriaError("Operação ou justificativa inválida.")
        with dispatch_lock():
            conn = get_connection()
            try:
                conn.execute("PRAGMA foreign_keys=ON")
                # Consultas externas antes da transação de escrita; lock continua ativo.
                templates = {}
                if action == "resume":
                    ids = marked(conn, collection_id)
                    for row in members(conn, collection_id):
                        if row["id"] in ids and row["status"] == "paused":
                            templates[row["id"]] = control._live_template(row["id"])
                conn.execute("BEGIN IMMEDIATE")
                parent = conn.execute("SELECT * FROM campaign_collections WHERE id=?",
                                      (collection_id,)).fetchone()
                if not parent:
                    raise MensageriaError("Campanha consolidada não encontrada.")
                state = collection_state(conn, collection_id)
                permitted = {"open": ("pause", "cancel", "finish"),
                             "paused": ("resume", "cancel", "finish")}
                if action not in permitted.get(state, ()):
                    raise MensageriaError("Operação incompatível com a situação da campanha.")
                sets = members(conn, collection_id)
                ids = marked(conn, collection_id)
                changes = []
                if action == "finish" and not sets:
                    raise MensageriaError("Campanha sem conjuntos.")
                # Mesmo conjuntos terminais precisam estar livres de resultados incertos
                # antes de encerramento; nenhum dado enviado é removido.
                for row in sets:
                    cid, status = row["id"], row["status"]
                    control._assert_no_processing(conn, cid)
                    if action in ("cancel", "finish") and control._count(conn, cid, ("uncertain",)):
                        raise MensageriaError(f"Conjunto #{cid} possui resultado incerto.")
                    if action == "finish" and control._count(conn, cid, ("pending","queued")):
                        raise MensageriaError(f"Conjunto #{cid} possui destinatários pendentes.")
                    if action == "pause":
                        if status not in ("scheduled", "running"):
                            continue
                    elif action == "resume":
                        if cid not in ids or status in TERMINAL:
                            continue
                        if status != "paused" or cid not in templates:
                            raise MensageriaError(f"Conjunto #{cid} mudou durante a retomada.")
                        if (row["template_name"], row["language"]) != (parent["template_name"], parent["language"]):
                            raise MensageriaError(f"Conjunto #{cid} com template divergente.")
                    elif status in TERMINAL:
                        continue
                    try:
                        result = control._transition(
                            conn, cid, action, operator, reason,
                            templates.get(cid), False, True
                        )
                    except MensageriaError as exc:
                        raise MensageriaError(f"Conjunto #{cid}: {exc}") from exc
                    changes.append({"campaign_id":cid, "previous_status":result["previous_status"],
                                    "status":result["status"]})
                    if action == "pause":
                        conn.execute("""INSERT INTO campaign_collection_paused_sets
                            (collection_id,campaign_id) VALUES(?,?)""", (collection_id,cid))
                if action != "pause":
                    conn.execute("DELETE FROM campaign_collection_paused_sets WHERE collection_id=?",
                                 (collection_id,))
                new_state = {"pause":"paused","resume":"open","cancel":"cancelled","finish":"completed"}[action]
                conn.execute("""INSERT INTO campaign_collection_control(collection_id,state,updated_at)
                    VALUES(?,?,?) ON CONFLICT(collection_id) DO UPDATE SET
                    state=excluded.state,updated_at=excluded.updated_at""", (collection_id,new_state,now()))
                conn.execute("""INSERT INTO campaign_collection_audit
                    (collection_id,action,previous_state,new_state,operator,reason,details,created_at)
                    VALUES(?,?,?,?,?,?,?,?)""",
                    (collection_id,action,state,new_state,operator,reason,
                     json.dumps(changes,ensure_ascii=False),now()))
                conn.commit()
                return {"collection_id":collection_id,"state":new_state,"changed":changes}
            except BaseException:
                conn.rollback()
                raise
            finally:
                conn.close()
