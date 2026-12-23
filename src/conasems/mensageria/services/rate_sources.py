"""Correção documental de tarifas, sem alteração de condições financeiras."""
import hashlib

from ..exceptions import MensageriaError
from ..storage import get_connection
from .finance import FinanceService
from .money import format_money


class RateSourceConflict(MensageriaError):
    pass


def source_token(source):
    return hashlib.sha256(source.encode("utf-8")).hexdigest()


def get_source_rate(rate_id):
    conn = get_connection()
    try:
        row = conn.execute(
            "SELECT * FROM financial_rates WHERE id = ?", (rate_id,)
        ).fetchone()
        if row is None:
            return None
        rate = dict(row)
        rate["amount"] = format_money(rate["amount_micros"])
        rate["source_token"] = source_token(rate["source"])
        return rate
    finally:
        conn.close()


def correct_source(rate_id, source, expected_token, operator, reason):
    source = source.strip()
    reason = reason.strip()
    FinanceService.validate_operator(operator, reason)
    if not source or len(source) > 1000:
        raise MensageriaError("Informe uma fonte de até 1.000 caracteres.")
    if any(ord(c) < 32 or ord(c) == 127 for c in source):
        raise MensageriaError("A fonte deve estar em uma única linha.")
    if len(reason) > 500:
        raise MensageriaError("A justificativa deve ter até 500 caracteres.")

    conn = get_connection()
    try:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute(
            "SELECT source FROM financial_rates WHERE id = ?", (rate_id,)
        ).fetchone()
        if row is None:
            raise MensageriaError("Tarifa não encontrada.")
        previous = row["source"]
        if expected_token != source_token(previous):
            raise RateSourceConflict(
                "A fonte mudou desde a abertura da página. Confira a versão atual."
            )
        if source == previous:
            conn.rollback()
            return False
        conn.execute(
            "UPDATE financial_rates SET source = ? WHERE id = ?",
            (source, rate_id),
        )
        FinanceService.audit(
            conn, "correct_rate_source", "rate", rate_id,
            {"source": previous}, {"source": source}, operator, reason,
        )
        conn.commit()
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
