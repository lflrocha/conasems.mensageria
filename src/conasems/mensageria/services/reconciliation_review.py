"""Administrative reconciliation review: the ledger is changed only by explicit, itemized confirmation."""
import re
from decimal import Decimal
from ..storage import get_connection
from ..exceptions import MensageriaError
from .finance import FinanceService
from .financial_apuration import summarize
from .admin_overview import consolidate_apuration
from .financial_reconciliation import FinancialReconciliationService

PAGE_SIZE = 50
FINAL_RECIPIENTS = ("delivered", "read", "failed")
FINAL_CAMPAIGNS = ("completed", "cancelled")

FROM = """FROM financial_ledger l
JOIN campaigns c ON c.id=l.campaign_id
LEFT JOIN campaign_recipients r ON r.id=l.recipient_id
LEFT JOIN messages m ON m.id=l.message_id
LEFT JOIN campaign_collection_sets s ON s.campaign_id=c.id
LEFT JOIN campaign_collections p ON p.id=s.collection_id"""
SELECT = """SELECT l.*, c.name AS set_name, c.status AS campaign_status,
r.status AS recipient_status, m.wamid, p.id AS collection_id,
p.name AS collection_name, s.label AS set_label """ + FROM


def eligible(row):
    return (row["currency"] == "BRL"
            and row["status"] in ("estimated", "uncertain")
            and row["campaign_status"] in FINAL_CAMPAIGNS
            and row["recipient_status"] in FINAL_RECIPIENTS
            and bool(row["wamid"]))


def display_item(row):
    item = dict(row, eligible=eligible(row))
    for prefix in ("estimated", "confirmed"):
        v = item[prefix + "_micros"]
        item[prefix + "_amount"] = Decimal(v) / Decimal(1000000) if v is not None else None
    return item


def review(conn, month, scope="", state="pending", page=1):
    month = FinanceService.validate_month(month)
    if state not in ("pending", "confirmed", "all"):
        raise MensageriaError("Situação inválida.")
    if not isinstance(page, int) or not 1 <= page <= 1000000:
        raise MensageriaError("Página inválida.")
    conditions = ["l.currency='BRL'", "l.accounting_month=?"]
    params = [month]
    available = conn.execute("""SELECT DISTINCT c.id AS campaign_id,
        p.id AS collection_id, COALESCE(p.name,c.name) AS name """ + FROM +
        " WHERE l.currency='BRL' AND l.accounting_month=? ORDER BY name", (month,))
    choices = {}
    for row in available:
        key = ("c:" + str(row["collection_id"]) if row["collection_id"] is not None
               else "s:" + str(row["campaign_id"]))
        choices[key] = row["name"]
    if scope:
        if scope not in choices:
            raise MensageriaError("Campanha indisponível para o mês selecionado.")
        kind, value = scope.split(":")
        if kind == "c":
            conditions.append("p.id=?")
        else:
            conditions.append("p.id IS NULL AND c.id=?")
        params.append(int(value))

    report = summarize(conn, month=month)
    groups = consolidate_apuration(conn, report["groups"])
    if scope:
        groups = [g for g in groups if scope == (
            "c:" + str(g["collection_id"]) if g["collection_id"] is not None
            else "s:" + str(g["campaign_id"]))]
    totals = {k: sum(g[k] for g in groups) for k in
              ("records", "committed_micros", "apured_micros", "confirmed_micros", "unresolved")}
    if state == "pending":
        conditions.append("l.status IN ('estimated','uncertain')")
    elif state == "confirmed":
        conditions.append("l.status='confirmed'")
    where = " WHERE " + " AND ".join(conditions)
    count = conn.execute("SELECT COUNT(*) " + FROM + where, params).fetchone()[0]
    pages = max(1, (count + PAGE_SIZE - 1) // PAGE_SIZE)
    page = min(page, pages)
    records = [display_item(r) for r in conn.execute(SELECT + where +
        " ORDER BY l.id LIMIT ? OFFSET ?", (*params, PAGE_SIZE, (page-1)*PAGE_SIZE))]
    return dict(choices=choices, groups=groups, totals=totals, rows=records,
                count=count, pages=pages, page=page, month=month, scope=scope, state=state)


def get_review(month, scope="", state="pending", page=1):
    conn = get_connection()
    try:
        conn.execute("BEGIN")
        return review(conn, month, scope, state, page)
    finally:
        conn.rollback()
        conn.close()


def get_item(ledger_id):
    conn = get_connection()
    try:
        row = conn.execute(SELECT + " WHERE l.id=? AND l.currency='BRL'", (ledger_id,)).fetchone()
        return display_item(row) if row else None
    finally:
        conn.close()


def confirm_item(ledger_id, amount, reference, operator, reason, acknowledged):
    amount = amount.strip().replace(",", ".")
    if not re.fullmatch(r"[0-9]{1,10}(?:\.[0-9]{1,6})?", amount):
        raise MensageriaError("Informe um valor em reais, com até seis casas decimais, sem separador de milhares.")
    reference, reason = reference.strip(), reason.strip()
    if not reference or len(reference) > 250:
        raise MensageriaError("Informe a referência individualizada de cobrança (até 250 caracteres).")
    if not reason or len(reason) > 500:
        raise MensageriaError("Informe a justificativa (até 500 caracteres).")
    if not acknowledged:
        raise MensageriaError("Confirme que possui evidência do valor individual desta mensagem.")
    return FinancialReconciliationService().confirm(
        ledger_id, amount, reference, operator, reason, require_finalized=True)
