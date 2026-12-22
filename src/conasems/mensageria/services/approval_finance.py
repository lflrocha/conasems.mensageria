from datetime import datetime

from ..exceptions import MensageriaError
from .finance import FinanceService
from .collection_finance import assert_global_balance
from .recipients import RecipientService
from .money import MAX_SQLITE_INTEGER, format_brl
from .identity import now


def assert_finance(conn, campaign, template, reference_date, status):
    """Called inside the transaction that changes the campaign state."""
    reference_date = FinanceService.validate_date(reference_date)
    local = RecipientService._get_template(conn, campaign)
    if local["status"] != "APPROVED" or local["category"] != template["category"]:
        raise MensageriaError("Categoria ou status local diverge da Meta. Sincronize os templates.")
    rows = conn.execute("""
        SELECT c.phone FROM campaign_recipients r
        JOIN contacts c ON c.id = r.contact_id
        WHERE r.campaign_id = ? AND r.status = ?
    """, (campaign["id"], status)).fetchall()
    if not rows or any(not (r["phone"] or "").startswith("55") for r in rows):
        raise MensageriaError("Sem destinatarios ou pais nao suportado pelo controle financeiro.")
    rate = FinanceService.get_rate(conn, template["category"], reference_date)
    cost = len(rows) * rate["amount_micros"]
    if cost > MAX_SQLITE_INTEGER:
        raise MensageriaError("Estimativa excede limite monetario.")
    month = reference_date[:7]
    monthly = conn.execute("""SELECT limit_micros FROM financial_monthly_budgets
        WHERE month = ? AND currency = 'BRL'""", (month,)).fetchone()
    budget = conn.execute("""SELECT limit_micros FROM financial_campaign_budgets
        WHERE campaign_id = ? AND currency = 'BRL'""", (campaign["id"],)).fetchone()
    if monthly is None or budget is None:
        raise MensageriaError("Orcamento mensal ou da campanha nao autorizado.")
    if cost > monthly["limit_micros"] - FinanceService.committed(conn, month=month):
        raise MensageriaError("Saldo mensal insuficiente para a data prevista.")
    if cost > budget["limit_micros"] - FinanceService.committed(conn, campaign_id=campaign["id"]):
        raise MensageriaError("Saldo da campanha insuficiente.")
    assert_global_balance(conn, campaign["id"], cost)
    return {"reference_date": reference_date, "rate_id": rate["id"],
            "recipients": len(rows), "estimated_micros": cost,
            "estimated_cost": format_brl(cost)}


def audit_transition(conn, campaign, action, status, operator, reason, details=None):
    # Local import avoids a cycle with campaign_validation.
    from .campaign_control import CampaignControlService
    CampaignControlService._validate_operator(operator, reason)
    CampaignControlService._audit(conn, campaign, action, status, operator, reason, details)


def schedule_date(value):
    local = datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(FinanceService.TIMEZONE)
    return max(local.date().isoformat(), FinanceService.today())
