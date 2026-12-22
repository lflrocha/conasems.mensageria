"""Relatório por destinatário e conjunto, com evidências de entrega e leitura."""
from .report_exports import csv_bytes, STATUS
from .campaign_timing import parse, display

FILTERS = {
    "": "Todas as situações",
    "entregues": "Entregues (inclui lidas)",
    "lidas": "Leitura confirmada",
    "entregues_sem_leitura": "Entregues sem confirmação de leitura",
    "sem_entrega": "Sem confirmação de entrega (inclui falhas e pendentes)",
    "failed": "Falhas",
    "accepted": "Aceitas pela Meta",
    "sent": "Enviadas",
    "pending": "Pendentes",
    "queued": "Na fila",
    "processing": "Em processamento",
    "skipped": "Ignoradas",
    "cancelled": "Canceladas",
    "uncertain": "Resultado incerto",
}

HEADERS = [
    "ID campanha", "Campanha", "ID conjunto", "Conjunto", "ID destinatário",
    "ID contato", "Nome", "Telefone", "Situação atual", "Entrega", "Leitura",
    "Tentativas", "Última tentativa (Brasília)", "Envio confirmado (Brasília)",
    "Entrega confirmada (Brasília)", "Leitura confirmada (Brasília)",
    "Código do erro atual", "Descrição do erro atual",
]

def campaign_info(conn, collection_id):
    row = conn.execute("SELECT id,name FROM campaign_collections WHERE id=?", (collection_id,)).fetchone()
    if row is None:
        return None
    data = dict(row)
    data["sets"] = [dict(r) for r in conn.execute("""
        SELECT s.campaign_id AS id,s.label
        FROM campaign_collection_sets s WHERE s.collection_id=?
        ORDER BY s.campaign_id
    """, (collection_id,))]
    return data

def evidence(row):
    status = row["status"]
    # A read receipt confirms delivery, even if the delivery event itself
    # is missing. Keep the date fields distinct; never infer timestamps.
    read = status == "read" or bool(row["read_at"])
    delivered = read or status == "delivered" or bool(row["delivered_at"])
    attempted = bool(row["attempts"] or row["message_id"] or
                     status in ("accepted", "sent", "delivered", "read", "failed", "uncertain"))
    if delivered:
        delivery = "Sim"
    elif status == "failed":
        delivery = "Falha"
    elif not attempted and status in ("pending", "queued", "skipped", "cancelled"):
        delivery = "Não enviada"
    else:
        delivery = "Não confirmada"
    return delivered, read, delivery, "Sim" if read else "Não confirmada"

def matches(filter_key,row,delivered,read):
    if not filter_key:
        return True
    if filter_key == "entregues":
        return delivered
    if filter_key == "lidas":
        return read
    if filter_key == "entregues_sem_leitura":
        return delivered and not read
    if filter_key == "sem_entrega":
        return not delivered
    return row["status"] == filter_key

def recipients_csv(conn, collection_id, *, set_id=None, status_filter=""):
    if status_filter not in FILTERS:
        raise ValueError("Situação inválida.")
    campaign = campaign_info(conn, collection_id)
    if campaign is None:
        raise ValueError("Campanha não encontrada.")
    if set_id is not None and set_id not in {s["id"] for s in campaign["sets"]}:
        raise ValueError("Conjunto não pertence à campanha selecionada.")
    where = "s.collection_id=?"
    args = [collection_id]
    if set_id is not None:
        where += " AND s.campaign_id=?"
        args.append(set_id)

    # Reuse the indexed message_id linkage, and never associate events
    # from a different contact or a different outbound message.
    query = """
        SELECT s.campaign_id,s.label,r.id,r.contact_id,c.name,
               COALESCE(NULLIF(c.phone,''),c.wa_id) AS phone,
               r.status,r.attempts,r.message_id,r.last_attempt_at,
               r.error_code,r.error_message,
               (SELECT e.event_at FROM message_status e
                 WHERE e.message_id=m.id AND e.status='sent' AND julianday(e.event_at) IS NOT NULL
                 ORDER BY julianday(e.event_at),e.id LIMIT 1) AS sent_at,
               (SELECT e.event_at FROM message_status e
                 WHERE e.message_id=m.id AND e.status='delivered' AND julianday(e.event_at) IS NOT NULL
                 ORDER BY julianday(e.event_at),e.id LIMIT 1) AS delivered_at,
               (SELECT e.event_at FROM message_status e
                 WHERE e.message_id=m.id AND e.status='read' AND julianday(e.event_at) IS NOT NULL
                 ORDER BY julianday(e.event_at),e.id LIMIT 1) AS read_at,
               f.error_code AS event_error_code,f.error_message AS event_error_message
        FROM campaign_collection_sets s
        JOIN campaign_recipients r ON r.campaign_id=s.campaign_id
        JOIN contacts c ON c.id=r.contact_id
        LEFT JOIN messages m ON m.id=r.message_id AND m.contact_id=r.contact_id AND m.direction='outbound'
        LEFT JOIN message_status f ON r.status='failed' AND f.id=(
            SELECT x.id FROM message_status x WHERE x.message_id=m.id AND x.status='failed'
            ORDER BY julianday(x.event_at) DESC,x.id DESC LIMIT 1)
        WHERE """ + where + " ORDER BY s.campaign_id,r.id"

    def rows():
        for row in conn.execute(query,args):
            delivered,read,delivery,reading = evidence(row)
            if not matches(status_filter,row,delivered,read):
                continue
            error_code = row["error_code"]
            error_message = row["error_message"]
            if row["status"] == "failed":
                error_code = error_code or row["event_error_code"]
                error_message = error_message or row["event_error_message"]
            yield [
                campaign["id"],campaign["name"],row["campaign_id"],row["label"],
                row["id"],row["contact_id"],row["name"],row["phone"],
                STATUS.get(row["status"],row["status"]),delivery,reading,row["attempts"],
                *[display(parse(row[k])) for k in ("last_attempt_at","sent_at","delivered_at","read_at")],
                error_code,error_message
            ]
    return csv_bytes(HEADERS,rows())
