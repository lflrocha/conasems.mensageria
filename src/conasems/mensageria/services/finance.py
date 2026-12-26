
import json

from datetime import date, datetime
from zoneinfo import ZoneInfo

from ..storage import get_connection
from ..exceptions import MensageriaError

from .identity import now
from .recipients import RecipientService
from .collection_finance import assert_allocation, collection_overview_for_set

from .money import (
    to_micros,
    format_money,
    format_brl,
    MAX_SQLITE_INTEGER
)


CAMPAIGN_BUDGET_EDITABLE_STATES = ("draft", "ready", "paused")


class FinanceService:

    CATEGORIES = (
        "UTILITY",
        "MARKETING",
        "AUTHENTICATION"
    )

    CURRENCY = "BRL"
    COUNTRY = "BR"

    TIMEZONE = ZoneInfo("America/Sao_Paulo")

    @classmethod
    def today(cls):

        return datetime.now(
            cls.TIMEZONE
        ).date().isoformat()

    @staticmethod
    def validate_date(value):

        try:

            parsed = date.fromisoformat(value)

            if parsed.isoformat() != value:

                raise ValueError()

            return parsed.isoformat()

        except (ValueError, TypeError) as exc:

            raise MensageriaError(
                "Data invalida. Utilize AAAA-MM-DD."
            ) from exc

    @classmethod
    def validate_month(cls, month):

        if not isinstance(month, str) or len(month) != 7:

            raise MensageriaError(
                "Mes invalido. Utilize AAAA-MM."
            )

        cls.validate_date(month + "-01")

        return month

    @staticmethod
    def validate_operator(operator, reason):

        if not operator or not operator.strip():

            raise MensageriaError(
                "Operador obrigatorio."
            )

        if not reason or not reason.strip():

            raise MensageriaError(
                "Justificativa obrigatoria."
            )

    @staticmethod
    def audit(
        conn,
        action,
        entity_type,
        entity_id,
        previous_value,
        new_value,
        operator,
        reason
    ):

        conn.execute("""
            INSERT INTO financial_audit (
                action,
                entity_type,
                entity_id,
                previous_value,
                new_value,
                operator,
                reason,
                created_at
            )

            VALUES (?, ?, ?, ?, ?, ?, ?, ?)

        """, (
            action,
            entity_type,
            entity_id,
            json.dumps(
                previous_value,
                ensure_ascii=False
            ),
            json.dumps(
                new_value,
                ensure_ascii=False
            ),
            operator,
            reason,
            now()
        ))

    def create_rate(
        self,
        category,
        amount,
        effective_from,
        source,
        operator
    ):

        category = category.upper()

        if category not in self.CATEGORIES:

            raise MensageriaError(
                "Categoria invalida."
            )

        self.validate_operator(
            operator,
            source
        )

        effective_from = self.validate_date(
            effective_from
        )

        amount_micros = to_micros(amount)

        conn = get_connection()

        try:

            conn.execute("BEGIN IMMEDIATE")

            existing = conn.execute("""
                SELECT id
                FROM financial_rates

                WHERE category = ?
                  AND country = ?
                  AND currency = ?
                  AND effective_from = ?

            """, (
                category,
                self.COUNTRY,
                self.CURRENCY,
                effective_from
            )).fetchone()

            if existing:

                raise MensageriaError(
                    "Ja existe uma tarifa para "
                    "essa categoria e vigencia."
                )

            cursor = conn.execute("""
                INSERT INTO financial_rates (
                    category,
                    country,
                    currency,
                    amount_micros,
                    effective_from,
                    source,
                    created_by,
                    created_at
                )

                VALUES (?, ?, ?, ?, ?, ?, ?, ?)

            """, (
                category,
                self.COUNTRY,
                self.CURRENCY,
                amount_micros,
                effective_from,
                source,
                operator,
                now()
            ))

            rate_id = cursor.lastrowid

            result = {
                "id": rate_id,
                "category": category,
                "country": self.COUNTRY,
                "currency": self.CURRENCY,
                "amount_micros": amount_micros,
                "amount": format_money(amount_micros),
                "effective_from": effective_from
            }

            self.audit(
                conn,
                "create_rate",
                "rate",
                rate_id,
                None,
                result,
                operator,
                source
            )

            conn.commit()

            return result

        except Exception:

            conn.rollback()
            raise

        finally:

            conn.close()

    @classmethod
    def get_rate(cls, conn, category, reference_date):

        row = conn.execute("""
            SELECT *
            FROM financial_rates

            WHERE category = ?
              AND country = ?
              AND currency = ?
              AND effective_from <= ?

            ORDER BY
                effective_from DESC,
                id DESC

            LIMIT 1

        """, (
            category,
            cls.COUNTRY,
            cls.CURRENCY,
            reference_date
        )).fetchone()

        if not row:

            raise MensageriaError(
                f"Nenhuma tarifa vigente para "
                f"{category} em {reference_date}."
            )

        return dict(row)

    def list_rates(self):

        conn = get_connection()

        try:

            rows = conn.execute("""
                SELECT *
                FROM financial_rates
                ORDER BY
                    category,
                    effective_from DESC
            """).fetchall()

            result = []

            for row in rows:

                item = dict(row)

                item["amount"] = format_money(
                    item["amount_micros"]
                )

                result.append(item)

            return result

        finally:

            conn.close()

    @classmethod
    def committed(
        cls,
        conn,
        campaign_id=None,
        month=None
    ):

        query = """
            SELECT COALESCE(
                SUM(
                    CASE

                        WHEN status = 'confirmed'
                        THEN confirmed_micros

                        ELSE estimated_micros

                    END
                ),
                0
            ) AS total

            FROM financial_ledger

            WHERE currency = ?

              AND status IN (
                  'reserved',
                  'estimated',
                  'confirmed',
                  'uncertain'
              )
        """

        parameters = [cls.CURRENCY]

        if campaign_id is not None:

            query += " AND campaign_id = ?"

            parameters.append(campaign_id)

        if month is not None:

            query += " AND accounting_month = ?"

            parameters.append(month)

        return conn.execute(
            query,
            parameters
        ).fetchone()["total"]

    def set_monthly_budget(
        self,
        month,
        amount,
        operator,
        reason
    ):

        month = self.validate_month(month)

        return self._set_budget(
            entity_type="monthly_budget",
            key=month,
            amount=amount,
            operator=operator,
            reason=reason
        )

    def set_campaign_budget(
        self,
        campaign_id,
        amount,
        operator,
        reason,
        *,
        require_editable=False
    ):

        return self._set_budget(
            entity_type="campaign_budget",
            key=campaign_id,
            amount=amount,
            operator=operator,
            reason=reason,
            require_editable=require_editable
        )

    def _set_budget(
        self,
        entity_type,
        key,
        amount,
        operator,
        reason,
        *,
        require_editable=False
    ):

        self.validate_operator(
            operator,
            reason
        )

        limit_micros = to_micros(amount)

        monthly = entity_type == "monthly_budget"

        if monthly:

            table = "financial_monthly_budgets"
            field = "month"

        else:

            table = "financial_campaign_budgets"
            field = "campaign_id"

        conn = get_connection()

        try:

            conn.execute("PRAGMA foreign_keys = ON")
            conn.execute("BEGIN IMMEDIATE")

            if monthly:

                committed = self.committed(
                    conn,
                    month=key
                )

            else:

                campaign = RecipientService._get_campaign(
                    conn,
                    key
                )

                # Revalida o estado dentro da transação de escrita para o fluxo web.
                if require_editable and campaign["status"] not in CAMPAIGN_BUDGET_EDITABLE_STATES:
                    raise MensageriaError("O orçamento não pode ser alterado no estado atual da campanha.")

                committed = self.committed(
                    conn,
                    campaign_id=key
                )

            if limit_micros < committed:

                raise MensageriaError(
                    "Orcamento inferior ao valor "
                    "ja comprometido."
                )

            if not monthly:
                assert_allocation(conn,key,limit_micros)

            existing = conn.execute(
                f"""
                SELECT *
                FROM {table}
                WHERE {field} = ?
                  AND currency = ?
                """,
                (key, self.CURRENCY)
            ).fetchone()

            timestamp = now()

            if existing:

                entity_id = existing["id"]

                conn.execute(
                    f"""
                    UPDATE {table}
                    SET
                        limit_micros = ?,
                        approved_by = ?,
                        reason = ?,
                        updated_at = ?
                    WHERE id = ?
                    """,
                    (
                        limit_micros,
                        operator,
                        reason,
                        timestamp,
                        entity_id
                    )
                )

            else:

                cursor = conn.execute(
                    f"""
                    INSERT INTO {table} (
                        {field},
                        currency,
                        limit_micros,
                        approved_by,
                        reason,
                        created_at,
                        updated_at
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        key,
                        self.CURRENCY,
                        limit_micros,
                        operator,
                        reason,
                        timestamp,
                        timestamp
                    )
                )

                entity_id = cursor.lastrowid

            result = {
                "id": entity_id,
                field: key,
                "currency": self.CURRENCY,
                "limit_micros": limit_micros,
                "limit": format_brl(limit_micros),
                "committed": format_brl(committed),
                "available": format_brl(
                    limit_micros - committed
                )
            }

            self.audit(
                conn,
                "set_budget",
                entity_type,
                entity_id,
                dict(existing) if existing else None,
                result,
                operator,
                reason
            )

            conn.commit()

            return result

        except Exception:

            conn.rollback()
            raise

        finally:

            conn.close()

    def estimate(
        self,
        campaign_id,
        reference_date=None
    ):

        reference_date = self.validate_date(
            reference_date or self.today()
        )

        month = reference_date[:7]

        conn = get_connection()

        try:

            conn.execute("BEGIN")

            campaign = RecipientService._get_campaign(
                conn,
                campaign_id
            )

            template = RecipientService._get_template(
                conn,
                campaign
            )

            category = template["category"]

            rate = self.get_rate(
                conn,
                category,
                reference_date
            )

            rows = conn.execute("""
                SELECT
                    r.id AS recipient_id,
                    c.id,
                    c.phone,
                    c.opt_in

                FROM campaign_recipients r

                JOIN contacts c
                    ON c.id = r.contact_id

                WHERE r.campaign_id = ?

                  AND r.status IN (
                      'pending',
                      'queued'
                  )

                  AND r.attempts = 0
                  AND r.message_id IS NULL

            """, (campaign_id,)).fetchall()

            eligible = 0
            ineligible = 0
            unsupported_country = 0

            for row in rows:

                contact = dict(row)

                valid, reason = (
                    RecipientService.eligibility(
                        conn,
                        contact
                    )
                )

                if not valid:

                    ineligible += 1
                    continue

                if not contact["phone"].startswith("55"):

                    unsupported_country += 1
                    continue

                eligible += 1

            rate_amount = rate["amount_micros"]

            estimated = eligible * rate_amount

            maximum = len(rows) * rate_amount

            if maximum > MAX_SQLITE_INTEGER:

                raise MensageriaError(
                    "Estimativa excede limite monetario."
                )

            monthly_budget = conn.execute("""
                SELECT limit_micros
                FROM financial_monthly_budgets
                WHERE month = ?
                  AND currency = ?

            """, (
                month,
                self.CURRENCY
            )).fetchone()

            campaign_budget = conn.execute("""
                SELECT limit_micros
                FROM financial_campaign_budgets
                WHERE campaign_id = ?
                  AND currency = ?

            """, (
                campaign_id,
                self.CURRENCY
            )).fetchone()

            monthly_committed = self.committed(
                conn,
                month=month
            )

            campaign_committed = self.committed(
                conn,
                campaign_id=campaign_id
            )

            monthly_available = (
                monthly_budget["limit_micros"]
                - monthly_committed
                if monthly_budget else None
            )

            campaign_available = (
                campaign_budget["limit_micros"]
                - campaign_committed
                if campaign_budget else None
            )

            global_state = collection_overview_for_set(conn,campaign_id)
            global_ok = (
                global_state is None or (
                    global_state["available_micros"] is not None
                    and not global_state["overallocated"]
                    and estimated <= global_state["available_micros"]
                )
            )

            within_budget = (
                global_ok
                and eligible > 0
                and unsupported_country == 0
                and monthly_available is not None
                and campaign_available is not None
                and estimated <= monthly_available
                and estimated <= campaign_available
            )

            return {
                "campaign_id": campaign_id,
                "campaign_name": campaign["name"],
                "campaign_status": campaign["status"],
                "template": template["name"],
                "template_status": template["status"],
                "category": category,
                "reference_date": reference_date,
                "accounting_month": month,
                "currency": self.CURRENCY,

                "remaining_recipients": len(rows),
                "eligible": eligible,
                "ineligible": ineligible,
                "unsupported_country": unsupported_country,

                "rate_id": rate["id"],
                "unit_rate": format_money(rate_amount),

                "estimated_micros": estimated,
                "estimated_cost": format_brl(estimated),

                "maximum_pending_cost_br": format_brl(
                    maximum
                ),

                "monthly_committed": format_brl(
                    monthly_committed
                ),

                "campaign_committed": format_brl(
                    campaign_committed
                ),

                "monthly_available": (
                    format_brl(monthly_available)
                    if monthly_available is not None
                    else None
                ),

                "campaign_available": (
                    format_brl(campaign_available)
                    if campaign_available is not None
                    else None
                ),

                "global_budget_required": global_state is not None,
                "global_available": global_state["available"] if global_state else None,
                "global_budget_ok": global_ok,
                "within_budget": within_budget
            }

        finally:

            conn.rollback()
            conn.close()

    def list_budgets(self):

        conn = get_connection()

        try:

            conn.execute("BEGIN")

            monthly = conn.execute("""
                SELECT *
                FROM financial_monthly_budgets
                ORDER BY month DESC
            """).fetchall()

            campaigns = conn.execute("""
                SELECT
                    b.*,
                    c.name AS campaign_name

                FROM financial_campaign_budgets b

                JOIN campaigns c
                    ON c.id = b.campaign_id

                ORDER BY b.campaign_id DESC
            """).fetchall()

            result = {
                "monthly": [],
                "campaigns": []
            }

            for row in monthly:

                item = dict(row)

                committed = self.committed(
                    conn,
                    month=item["month"]
                )

                item["limit"] = format_brl(
                    item["limit_micros"]
                )

                item["committed"] = format_brl(
                    committed
                )

                item["available"] = format_brl(
                    item["limit_micros"] - committed
                )

                result["monthly"].append(item)

            for row in campaigns:

                item = dict(row)

                committed = self.committed(
                    conn,
                    campaign_id=item["campaign_id"]
                )

                item["limit"] = format_brl(
                    item["limit_micros"]
                )

                item["committed"] = format_brl(
                    committed
                )

                item["available"] = format_brl(
                    item["limit_micros"] - committed
                )

                result["campaigns"].append(item)

            return result

        finally:

            conn.rollback()
            conn.close()

    def history(self, limit=100):

        conn = get_connection()

        try:

            rows = conn.execute("""
                SELECT *
                FROM financial_audit
                ORDER BY id DESC
                LIMIT ?
            """, (max(1, limit),)).fetchall()

            return [dict(row) for row in rows]

        finally:

            conn.close()

