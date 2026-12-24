"""Conciliação documental mensal em BRL; não rateia faturas nem altera o razão."""
from decimal import Decimal, ROUND_HALF_EVEN
import hashlib
import json
import re

from ..storage import get_connection
from ..exceptions import MensageriaError
from .operation_notes import billing_note
from .identity import now
from .finance import FinanceService
from .financial_apuration import summarize


def snapshot(conn, month):
    report = summarize(conn, month=month)
    return {
        "apured_micros": report["apured_micros"],
        "records": report["records"],
        "unresolved": report["unresolved"],
        "counts": report["counts"],
        "committed_micros": sum(g["committed_micros"] for g in report["groups"]),
        "confirmed_micros": sum(g["confirmed_micros"] for g in report["groups"]),
    }


def round_cents(micros):
    return int((Decimal(micros) / 10000).quantize(Decimal("1"), rounding=ROUND_HALF_EVEN)) * 10000


def current_record(conn, month):
    row = conn.execute(
        "SELECT * FROM financial_monthly_reconciliations WHERE month=?", (month,)
    ).fetchone()
    return dict(row) if row else None


def preview(conn, month):
    FinanceService.validate_month(month)
    live = snapshot(conn, month)
    record = current_record(conn, month)
    revision = record["revision"] if record else 0
    token = hashlib.sha256(json.dumps(
        [month, revision, live], ensure_ascii=False, sort_keys=True
    ).encode("utf-8")).hexdigest()
    saved = json.loads(record["snapshot"]) if record else None
    return {
        "month": month, "closed": month < FinanceService.today()[:7],
        "record": record, "live": live, "saved": saved, "token": token,
        "changed_since_record": saved is not None and saved != live,
        "current_difference": (record["billed_micros"] - round_cents(live["apured_micros"])) if record else None,
        "saved_difference": (record["billed_micros"] - round_cents(saved["apured_micros"])) if record else None,
    }


def get_preview(month):
    conn = get_connection()
    try:
        conn.execute("BEGIN")
        return preview(conn, month)
    finally:
        conn.rollback()
        conn.close()


def parse_brl(value):
    # Sem separador de milhares; ponto ou vírgula decimal.
    value = value.strip().replace(",", ".")
    if not re.fullmatch(r"[0-9]{1,10}(?:\.[0-9]{1,2})?", value):
        raise MensageriaError("Informe o total em reais, sem separador de milhares, com até duas casas decimais.")
    return int(Decimal(value) * 1000000)


def record_month(month, billed, reference, reason, operator, token, acknowledged):
    month = FinanceService.validate_month(month)
    if month >= FinanceService.today()[:7]:
        raise MensageriaError("Somente meses já encerrados podem receber fechamento consolidado.")
    micros = parse_brl(billed)
    reference, reason = reference.strip(), reason.strip()
    if not reference or len(reference) > 1000 or len(reason) > 1000:
        raise MensageriaError("Informe as referências (até 1.000 caracteres); a observação também deve ter até 1.000 caracteres.")
    if not acknowledged:
        raise MensageriaError("Confirme a abrangência do demonstrativo e a comprovação do valor.")
    conn = get_connection()
    try:
        conn.execute("BEGIN IMMEDIATE")
        view = preview(conn, month)
        if token != view["token"]:
            raise MensageriaError("A apuração ou o fechamento mudou. Recarregue a página e confira os dados antes de confirmar.")
        previous = view["record"]
        reason = billing_note(reason, micros - round_cents(view["live"]["apured_micros"]), previous is not None)
        FinanceService.validate_operator(operator, reason)
        serialized = json.dumps(view["live"], sort_keys=True, ensure_ascii=False)
        if previous and all(previous[k] == v for k, v in (
            ("billed_micros", micros), ("reference", reference), ("reason", reason), ("snapshot", serialized)
        )):
            conn.rollback()
            return False
        revision = previous["revision"] + 1 if previous else 1
        stamp = now()
        conn.execute("""
            INSERT INTO financial_monthly_reconciliations
            (month,billed_micros,reference,reason,snapshot,revision,operator,recorded_at)
            VALUES(?,?,?,?,?,?,?,?)
            ON CONFLICT(month) DO UPDATE SET
              billed_micros=excluded.billed_micros,reference=excluded.reference,
              reason=excluded.reason,snapshot=excluded.snapshot,revision=excluded.revision,
              operator=excluded.operator,recorded_at=excluded.recorded_at
        """, (month,micros,reference,reason,serialized,revision,operator,stamp))
        updated = current_record(conn, month)
        FinanceService.audit(conn, "record_monthly_billing", "monthly_reconciliation",
                             updated["id"], previous, updated, operator, reason)
        conn.commit()
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
