
import phonenumbers

from ..exceptions import MensageriaError

from .identity import now
from .finance import FinanceService
from .collection_finance import assert_global_balance
from .contacts import ContactService
from .money import format_money


class FinancialBlockError(MensageriaError):

    pass


class FinancialReservationService:

    @classmethod
    def reserve(cls, conn, recipient, template):

        if not conn.in_transaction:

            raise MensageriaError(
                "Reserva exige transacao ativa."
            )

        recipient_id = recipient["recipient_id"]
        campaign_id = recipient["campaign_id"]

        category = template["category"]

        if template["status"] != "APPROVED":

            raise FinancialBlockError(
                "Template nao aprovado."
            )

        reference_date = FinanceService.today()
        month = reference_date[:7]

        phone = ContactService.normalize_phone(
            recipient["phone"]
        )

        number = phonenumbers.parse(
            "+" + phone.lstrip("+"),
            None
        )

        if number.country_code != 55:

            raise FinancialBlockError(
                "Pais ainda nao suportado "
                "pelo modulo financeiro."
            )

        existing = conn.execute("""
            SELECT id, status
            FROM financial_ledger
            WHERE recipient_id = ?
        """, (recipient_id,)).fetchone()

        if existing:

            raise FinancialBlockError(
                "Destinatario ja possui "
                "registro financeiro."
            )

        try:

            rate = FinanceService.get_rate(
                conn,
                category,
                reference_date
            )

        except MensageriaError as exc:

            raise FinancialBlockError(
                str(exc)
            ) from exc

        amount = rate["amount_micros"]

        monthly = conn.execute("""
            SELECT limit_micros
            FROM financial_monthly_budgets
            WHERE month = ?
              AND currency = 'BRL'
        """, (month,)).fetchone()

        if monthly is None:

            raise FinancialBlockError(
                "Orcamento mensal nao autorizado."
            )

        campaign = conn.execute("""
            SELECT limit_micros
            FROM financial_campaign_budgets
            WHERE campaign_id = ?
              AND currency = 'BRL'
        """, (campaign_id,)).fetchone()

        if campaign is None:

            raise FinancialBlockError(
                "Orcamento da campanha nao autorizado."
            )

        monthly_committed = FinanceService.committed(
            conn,
            month=month
        )

        campaign_committed = FinanceService.committed(
            conn,
            campaign_id=campaign_id
        )

        monthly_available = (
            monthly["limit_micros"]
            - monthly_committed
        )

        campaign_available = (
            campaign["limit_micros"]
            - campaign_committed
        )

        if amount > monthly_available:

            raise FinancialBlockError(
                "Orcamento mensal insuficiente."
            )

        if amount > campaign_available:

            raise FinancialBlockError(
                "Orcamento da campanha insuficiente."
            )

        try:
            assert_global_balance(conn,campaign_id,amount)
        except MensageriaError as exc:
            raise FinancialBlockError(str(exc)) from exc

        timestamp = now()

        cursor = conn.execute("""
            INSERT INTO financial_ledger (
                campaign_id,
                recipient_id,
                rate_id,
                category,
                country,
                currency,
                accounting_month,
                estimated_micros,
                status,
                reserved_at,
                updated_at
            )

            VALUES (
                ?, ?, ?, ?, 'BR', 'BRL',
                ?, ?, 'reserved', ?, ?
            )

        """, (
            campaign_id,
            recipient_id,
            rate["id"],
            category,
            month,
            amount,
            timestamp,
            timestamp
        ))

        return {
            "ledger_id": cursor.lastrowid,
            "recipient_id": recipient_id,
            "campaign_id": campaign_id,
            "category": category,
            "accounting_month": month,
            "estimated_micros": amount,
            "estimated_cost": format_money(amount),
            "monthly_available": (
                monthly_available - amount
            ),
            "campaign_available": (
                campaign_available - amount
            ),
            "status": "reserved"
        }

    @classmethod
    def settle(
        cls,
        conn,
        recipient_id,
        recipient_status,
        message_id=None,
        notes=None,
        required=False
    ):

        if not conn.in_transaction:

            raise MensageriaError(
                "Liquidacao exige transacao ativa."
            )

        row = conn.execute("""
            SELECT *
            FROM financial_ledger
            WHERE recipient_id = ?
        """, (recipient_id,)).fetchone()

        if row is None:

            if required:

                raise MensageriaError(
                    "Reserva financeira inexistente."
                )

            # Permite tratar registros anteriores
            # a implantacao do modulo financeiro.

            return None

        if row["status"] == "confirmed":

            raise MensageriaError(
                "Registro financeiro ja reconciliado."
            )

        if recipient_status in (
            "accepted",
            "sent",
            "delivered",
            "read",
            "failed"
        ):

            if message_id is None:

                raise MensageriaError(
                    "Mensagem obrigatoria para liquidacao."
                )

            new_status = "estimated"

        elif recipient_status == "uncertain":

            new_status = "uncertain"

        elif recipient_status == "skipped":

            if row["status"] != "reserved":

                raise MensageriaError(
                    "Reserva nao pode ser liberada "
                    "automaticamente."
                )

            new_status = "released"

        else:

            raise MensageriaError(
                "Status financeiro nao suportado."
            )

        if row["status"] not in (
            "reserved",
            "uncertain"
        ):

            raise MensageriaError(
                "Transicao financeira invalida."
            )

        if (
            row["message_id"] is not None
            and message_id is not None
            and row["message_id"] != message_id
        ):

            raise MensageriaError(
                "Mensagem financeira divergente."
            )

        conn.execute("""
            UPDATE financial_ledger

            SET
                status = ?,
                message_id = COALESCE(?, message_id),
                notes = ?,
                updated_at = ?

            WHERE id = ?

        """, (
            new_status,
            message_id,
            notes,
            now(),
            row["id"]
        ))

        return {
            "ledger_id": row["id"],
            "previous_status": row["status"],
            "status": new_status,
            "estimated_micros": row["estimated_micros"]
        }

    @classmethod
    def validate_reservation(cls, conn, recipient_id):

        row = conn.execute("""
            SELECT
                l.*,
                r.status AS recipient_status

            FROM financial_ledger l

            JOIN campaign_recipients r
                ON r.id = l.recipient_id

            WHERE l.recipient_id = ?

        """, (recipient_id,)).fetchone()

        if row is None:

            return False, "missing_financial_reservation"

        if row["status"] != "reserved":

            return False, "invalid_financial_reservation"

        if row["recipient_status"] != "processing":

            return False, "invalid_recipient_status"

        reference_date = FinanceService.today()

        if row["accounting_month"] != reference_date[:7]:

            return False, "accounting_month_changed"

        try:

            rate = FinanceService.get_rate(
                conn,
                row["category"],
                reference_date
            )

        except MensageriaError:

            return False, "missing_financial_rate"

        if rate["id"] != row["rate_id"]:

            return False, "financial_rate_changed"

        try:
            assert_global_balance(conn,row["campaign_id"],0)
        except MensageriaError:
            return False, "global_budget_block"

        return True, None

