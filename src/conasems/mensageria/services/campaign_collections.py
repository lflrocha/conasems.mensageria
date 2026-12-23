"""Consolidação somente de leitura e associação histórica explícita."""
from datetime import datetime, timezone
from decimal import Decimal
from ..campaign_collections_schema import create_schema
from .collection_gate import collection_state
from .retry_gate import is_retry_set

HISTORY = (
    ("insulinoterapia-2026-12-17-nao-iniciaram",
     "Insulinoterapia - Não iniciaram", "matricula_aulas_nao_iniciadas",
     "pt_BR", "nao_iniciaram", (
         (7, "manha", "envio hoje", 500),
         (9, "tarde", "envio hoje", 450),
         (3, "manha", "reserva", 1794),
         (4, "tarde", "reserva", 1844),
     )),
    ("insulinoterapia-2026-12-17-inativos",
     "Insulinoterapia - Inativos", "notificacao_pendencias_academicas",
     "en", "inativos", (
         (8, "manha", "envio hoje", 550),
         (10, "tarde", "envio hoje", 400),
         (5, "manha", "reserva", 2248),
         (6, "tarde", "reserva", 2398),
     )),
)


def migrate_history(conn, *, operator, confirm=False):
    """A associação é idempotente e atômica, inclusive na primeira migração."""
    operator = operator.strip()
    if not operator:
        raise ValueError("Operador obrigatório.")
    if conn.in_transaction:
        raise ValueError("A migração requer conexão sem transação aberta.")
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("BEGIN IMMEDIATE")
    try:
        create_schema(conn)
        stamp = datetime.now(timezone.utc).isoformat()
        report = []
        for key, name, template, lang, audience, sets in HISTORY:
            ids = [s[0] for s in sets]
            placeholders = ",".join("?" for _ in ids)
            row = conn.execute(
                "SELECT * FROM campaign_collections WHERE collection_key=?", (key,)
            ).fetchone()
            if row and (row["name"], row["template_name"], row["language"]) != (name, template, lang):
                raise ValueError(f"Campanha consolidada divergente: {key}.")
            if not row:
                collection_id = conn.execute(
                    """INSERT INTO campaign_collections
                       (collection_key,name,template_name,language,created_by,created_at)
                       VALUES (?,?,?,?,?,?)""",
                    (key,name,template,lang,operator,stamp)
                ).lastrowid
            else:
                collection_id = row["id"]
            attached = {r[0] for r in conn.execute(
                "SELECT campaign_id FROM campaign_collection_sets WHERE collection_id=?",
                (collection_id,)
            )}
            if attached - set(ids):
                raise ValueError(f"Conjuntos inesperados em {key}.")
            duplicate = conn.execute(f"""
                SELECT 1 FROM campaign_recipients
                WHERE campaign_id IN ({placeholders})
                GROUP BY contact_id HAVING COUNT(*) > 1 LIMIT 1
            """, ids).fetchone()
            if duplicate:
                raise ValueError(f"Contatos duplicados em {key}.")
            new = 0
            for cid, period, lot, expected in sets:
                source = conn.execute("""
                    SELECT c.*, (SELECT COUNT(*) FROM campaign_recipients r
                    WHERE r.campaign_id=c.id) AS total
                    FROM campaigns c WHERE c.id=?
                """, (cid,)).fetchone()
                expected_name = f"Insulinoterapia 2026-12-17 - {audience} - {period} - {lot}"
                if not source or (
                    source["name"], source["template_name"], source["language"],
                    source["status"], source["total"]
                ) != (expected_name, template, lang, "completed", expected):
                    raise ValueError(f"Campanha original {cid} não corresponde ao histórico esperado.")
                label = ("Manhã" if period == "manha" else "Tarde") + (
                    " - lote inicial" if lot == "envio hoje" else " - lote complementar"
                )
                member = conn.execute(
                    "SELECT * FROM campaign_collection_sets WHERE campaign_id=?", (cid,)
                ).fetchone()
                if member:
                    if (member["collection_id"], member["label"]) != (collection_id, label):
                        raise ValueError(f"Vínculo divergente para campanha {cid}.")
                else:
                    conn.execute("""INSERT INTO campaign_collection_sets
                        (campaign_id,collection_id,label,linked_by,linked_at)
                        VALUES (?,?,?,?,?)""", (cid,collection_id,label,operator,stamp))
                    new += 1
            report.append({"id": collection_id, "campanha": name, "conjuntos": ids,
                           "destinatarios": sum(s[3] for s in sets), "novos_vinculos": new})
        if confirm:
            conn.commit()
        else:
            conn.rollback()
        return {"modo": "aplicado" if confirm else "simulacao",
                "campanhas": report, "total_destinatarios": sum(r["destinatarios"] for r in report)}
    except BaseException:
        conn.rollback()
        raise


def consolidated_status(states):
    if not states:
        return "draft"
    if len(set(states)) == 1:
        return states[0]
    if "running" in states:
        return "running"
    if "paused" in states:
        return "paused"
    if "scheduled" in states:
        return "scheduled"
    return "mixed"


def money(micros):
    value = Decimal(micros) / Decimal(1000000)
    return "R$ " + f"{value:,.2f}".translate(str.maketrans(",.", ".,"))


def summarize(conn, collection_id=None, *, finance=False):
    """O chamador mantém uma transação de leitura para snapshot consistente."""
    query = "SELECT * FROM campaign_collections"
    params = ()
    if collection_id is not None:
        query += " WHERE id=?"
        params = (collection_id,)
    parents = [dict(row) for row in conn.execute(query+" ORDER BY id DESC", params)]
    for parent in parents:
        pid = parent["id"]
        members = [dict(r) for r in conn.execute("""
            SELECT c.id,c.name,c.status,c.template_name,c.language,s.label
            FROM campaign_collection_sets s JOIN campaigns c ON c.id=s.campaign_id
            WHERE s.collection_id=? ORDER BY s.campaign_id
        """, (pid,))]
        by_id = {m["id"]: m for m in members}
        for member in members:
            member["counts"] = {}
            member["retry_set"] = is_retry_set(conn,member["id"])
        for row in conn.execute("""
            SELECT r.campaign_id,r.status,COUNT(*) AS n
            FROM campaign_collection_sets s JOIN campaign_recipients r
            ON r.campaign_id=s.campaign_id WHERE s.collection_id=?
            GROUP BY r.campaign_id,r.status
        """, (pid,)):
            by_id[row["campaign_id"]]["counts"][row["status"]] = row["n"]
        for member in members:
            counters = member["counts"]
            member["total"] = sum(counters.values())
            member["delivered"] = counters.get("delivered",0)+counters.get("read",0)
            member["read"] = counters.get("read",0)
            member["failed"] = counters.get("failed",0)
        parent["sets"] = members
        parent["retry_sets"] = sum(m["retry_set"] for m in members)
        parent["control_state"] = collection_state(conn,pid)
        parent["status"] = (consolidated_status([m["status"] for m in members])
                            if parent["control_state"] == "open" else parent["control_state"])
        for field in ("total","delivered","read","failed"):
            parent[field] = sum(m[field] for m in members)
        parent["distinct_contacts"] = conn.execute("""
            SELECT COUNT(DISTINCT r.contact_id)
            FROM campaign_collection_sets s JOIN campaign_recipients r
            ON r.campaign_id=s.campaign_id WHERE s.collection_id=?
        """, (pid,)).fetchone()[0]
        parent["template_consistent"] = all(
            (m["template_name"],m["language"]) == (parent["template_name"],parent["language"])
            for m in members
        )
        if finance:
            limits = conn.execute("""
                SELECT COUNT(b.id),COALESCE(SUM(b.limit_micros),0)
                FROM campaign_collection_sets s
                LEFT JOIN financial_campaign_budgets b
                ON b.campaign_id=s.campaign_id AND b.currency='BRL'
                WHERE s.collection_id=?
            """, (pid,)).fetchone()
            committed = conn.execute("""
                SELECT COALESCE(SUM(CASE
                    WHEN l.status='confirmed' THEN COALESCE(l.confirmed_micros,l.estimated_micros)
                    WHEN l.status IN ('reserved','estimated','uncertain') THEN l.estimated_micros
                    ELSE 0 END),0)
                FROM campaign_collection_sets s JOIN financial_ledger l
                ON s.campaign_id=l.campaign_id
                WHERE s.collection_id=? AND l.currency='BRL'
            """, (pid,)).fetchone()[0]
            parent["finance"] = {"sum_limits": money(limits[1]),
                                 "authorized_sets": limits[0], "committed": money(committed)}
    return parents
