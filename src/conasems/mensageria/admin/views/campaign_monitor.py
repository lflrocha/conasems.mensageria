import csv
import io
import math
import os
from datetime import datetime, timezone

from flask import abort, render_template, Response
from ...storage import get_connection
from ...services.finance import FinanceService
from ...services.money import format_brl
from ..permissions import permission_required


def snapshot(conn, campaign_id):
    campaign = conn.execute("SELECT * FROM campaigns WHERE id = ?", (campaign_id,)).fetchone()
    if campaign is None:
        abort(404)
    counts = {r["status"]: r["total"] for r in conn.execute(
        "SELECT status, COUNT(*) AS total FROM campaign_recipients WHERE campaign_id = ? GROUP BY status", (campaign_id,))}
    total = sum(counts.values())
    remaining = sum(counts.get(k, 0) for k in ("pending", "queued", "processing", "uncertain"))
    processed = total - remaining
    attempted = sum(counts.get(k, 0) for k in ("accepted", "sent", "delivered", "read", "failed"))
    delivered = counts.get("delivered", 0) + counts.get("read", 0)
    read = counts.get("read", 0)
    failed = counts.get("failed", 0)
    def pct(n, d):
        return round(100 * n / d, 2) if d else None
    budget = conn.execute("SELECT limit_micros FROM financial_campaign_budgets WHERE campaign_id = ? AND currency = 'BRL'", (campaign_id,)).fetchone()
    committed = FinanceService.committed(conn, campaign_id=campaign_id)
    confirmed = conn.execute("SELECT COALESCE(SUM(confirmed_micros), 0) FROM financial_ledger WHERE campaign_id = ? AND currency = 'BRL' AND status = 'confirmed'", (campaign_id,)).fetchone()[0]
    errors = [dict(r) for r in conn.execute("""SELECT status, error_code, error_message, COUNT(*) AS quantity
        FROM campaign_recipients WHERE campaign_id = ? AND status IN ('failed','skipped','uncertain')
        GROUP BY status, error_code, error_message ORDER BY quantity DESC LIMIT 30""", (campaign_id,))]
    history = [dict(r) for r in conn.execute("SELECT * FROM campaign_audit WHERE campaign_id = ? ORDER BY id DESC LIMIT 10", (campaign_id,))]
    enabled = os.getenv("MENSAGERIA_DISPATCHER_ENABLED", "false").strip().lower() == "true"
    eta = None
    try:
        rate = float(os.getenv("MENSAGERIA_DISPATCHER_RATE", "1"))
        if enabled and campaign["status"] == "running" and 0 < rate <= 1 and not counts.get("uncertain", 0):
            eta = math.ceil(counts.get("queued", 0) / rate / 60)
    except (ValueError, OverflowError):
        pass
    return dict(campaign=dict(campaign), counts=counts, total=total, processed=processed,
        delivered=delivered, read=read, failed=failed, attempted=attempted, remaining=remaining,
        progress=pct(processed,total), delivery_rate=pct(delivered,attempted), read_rate=pct(read,delivered),
        failure_rate=pct(failed,attempted), eta=eta, enabled=enabled,
        budget=format_brl(budget[0]) if budget else None, committed=format_brl(committed),
        confirmed=format_brl(confirmed), available=format_brl(budget[0]-committed) if budget else None,
        errors=errors, history=history, updated=datetime.now(timezone.utc).isoformat())


def csv_cell(value):
    # Protect spreadsheet consumers against formula injection.
    text = "" if value is None else str(value)
    if text.lstrip().startswith(("=", "+", "-", "@")) or text.startswith(("\t", "\r", "\n")):
        return "'" + text
    return text


def register_campaign_monitor(bp):
    @bp.get("/campanhas/<int:campaign_id>/acompanhar")
    @permission_required("campaigns.view")
    def campaign_monitor(campaign_id):
        conn = get_connection()
        try:
            conn.execute("BEGIN")
            data = snapshot(conn, campaign_id)
        finally:
            conn.rollback()
            conn.close()
        return render_template("campaigns/monitor.html", **data)

    @bp.get("/campanhas/<int:campaign_id>/resultados.csv")
    @permission_required("campaigns.view")
    def campaign_results_csv(campaign_id):
        conn = get_connection()
        try:
            conn.execute("BEGIN")
            if not conn.execute("SELECT 1 FROM campaigns WHERE id = ?", (campaign_id,)).fetchone():
                abort(404)
            output = io.StringIO(newline="")
            writer = csv.writer(output, delimiter=";")
            writer.writerow(["destinatario_id", "contato_id", "nome", "telefone", "situacao", "tentativas", "codigo_erro", "erro", "ultima_tentativa", "atualizado_em"])
            rows = conn.execute("""SELECT r.id, r.contact_id, c.name, c.phone, r.status, r.attempts,
                r.error_code, r.error_message, r.last_attempt_at, r.updated_at
                FROM campaign_recipients r JOIN contacts c ON c.id = r.contact_id
                WHERE r.campaign_id = ? ORDER BY r.id""", (campaign_id,))
            for row in rows:
                writer.writerow([csv_cell(v) for v in row])
            return Response("\ufeff" + output.getvalue(), mimetype="text/csv; charset=utf-8", headers={
                "Content-Disposition": f"attachment; filename=campanha-{campaign_id}-resultados.csv",
                "Cache-Control": "no-store"})
        finally:
            conn.rollback()
            conn.close()
