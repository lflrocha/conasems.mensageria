from flask import (
    request,
    render_template,
    redirect,
    url_for,
    flash,
    abort
)

from flask_login import current_user

from ...storage import get_connection
from ...exceptions import MensageriaError
from ...services.operation_notes import operation_note

from ...services.finance import FinanceService, CAMPAIGN_BUDGET_EDITABLE_STATES
from ...services.rate_sources import (
    get_source_rate, correct_source, RateSourceConflict
)
from ...services.financial_apuration import summarize
from ...services.reconciliation_review import get_review, get_item
from ...services.monthly_billing import get_preview, record_month, parse_brl, round_cents
from ...services.admin_overview import consolidate_apuration

from ...services.money import (
    format_brl,
    format_money
)

from ..permissions import permission_required

from .campaigns import get_campaign


def get_monthly_summary(month):

    conn = get_connection()

    try:

        conn.execute("BEGIN")

        budget = conn.execute("""
            SELECT *

            FROM financial_monthly_budgets

            WHERE month = ?
              AND currency = 'BRL'

        """, (month,)).fetchone()

        committed = FinanceService.committed(
            conn,
            month=month
        )

        confirmed = conn.execute("""
            SELECT COALESCE(
                SUM(confirmed_micros), 0
            )

            FROM financial_ledger

            WHERE accounting_month = ?
              AND currency = 'BRL'
              AND status = 'confirmed'

        """, (month,)).fetchone()[0]

        rows = conn.execute("""
            SELECT

                category,
                status,
                COUNT(*) AS quantity,

                COALESCE(SUM(
                    CASE
                        WHEN status = 'confirmed'
                        THEN confirmed_micros
                        ELSE estimated_micros
                    END
                ), 0) AS amount

            FROM financial_ledger

            WHERE accounting_month = ?
              AND currency = 'BRL'

            GROUP BY category, status

            ORDER BY category, status

        """, (month,)).fetchall()

        limit = (
            budget["limit_micros"]
            if budget else None
        )

        distribution = []

        for row in rows:

            item = dict(row)

            item["formatted_amount"] = format_brl(
                item["amount"]
            )

            distribution.append(item)

        apuration = summarize(conn, month=month)
        campaign_groups = consolidate_apuration(conn, apuration["groups"])

        return {
            "month": month,

            "budget": (
                format_brl(limit)
                if limit is not None else None
            ),

            "committed": format_brl(committed),

            "confirmed": format_brl(confirmed),

            "available": (
                format_brl(limit - committed)
                if limit is not None else None
            ),

            "limit_micros": limit,

            "committed_micros": committed,

            "over_budget": (
                limit is not None
                and committed > limit
            ),

            "distribution": distribution,
            "apuration": apuration,
            "campaign_groups": campaign_groups,
            "confirmed_micros": confirmed,

            "approved_by": (
                budget["approved_by"]
                if budget else None
            )
        }

    finally:

        conn.rollback()
        conn.close()


def get_active_rates():

    conn = get_connection()

    try:

        conn.execute("BEGIN")

        rates = []

        for category in FinanceService.CATEGORIES:

            try:

                rate = FinanceService.get_rate(
                    conn,
                    category,
                    FinanceService.today()
                )

                rate["amount"] = format_money(
                    rate["amount_micros"]
                )

                rates.append(rate)

            except MensageriaError:

                rates.append({
                    "category": category,
                    "amount": None
                })

        return rates

    finally:

        conn.rollback()
        conn.close()


def register_finance(bp):

    @bp.get("/financeiro")
    @permission_required("finance.view")
    def finance():

        month = request.args.get(
            "month",
            FinanceService.today()[:7]
        )

        try:

            month = FinanceService.validate_month(
                month
            )

        except MensageriaError:

            flash(
                "Mes de referencia invalido.",
                "danger"
            )

            month = FinanceService.today()[:7]

        summary = get_monthly_summary(month)

        return render_template(
            "finance/index.html",
            summary=summary,
            rates=get_active_rates(),
            month=month
        )

    @bp.get("/financeiro/conciliacao")
    @permission_required("finance.view")
    def finance_reconciliation():
        month = request.args.get("month", FinanceService.today()[:7])
        try:
            month = FinanceService.validate_month(month)
        except MensageriaError:
            flash("Mês inválido.", "danger")
            return redirect(url_for("admin.finance_reconciliation"))
        try:
            result = get_review(
                month, request.args.get("scope", ""),
                request.args.get("state", "all"),
                request.args.get("page", 1, type=int)
            )
        except MensageriaError as exc:
            flash(str(exc), "danger")
            return redirect(url_for("admin.finance_reconciliation", month=month))
        return render_template("finance/reconciliation.html", result=result,
                               billing=get_preview(month))

    @bp.route("/financeiro/conciliacao/fechamento", methods=["GET", "POST"])
    @permission_required("finance.view")
    @permission_required("finance.reconcile")
    def finance_reconciliation_month():
        month = request.args.get("month", FinanceService.today()[:7])
        try:
            billing = get_preview(month)
        except MensageriaError as exc:
            flash(str(exc), "danger")
            return redirect(url_for("admin.finance_reconciliation"))
        record = billing["record"]
        values = {
            "billed": format_brl(record["billed_micros"]).replace("R$ ", "").replace(".", "") if record else "",
            "reference": record["reference"] if record else "",
            "reason": ""
        }
        comparison = None
        if request.method == "POST":
            values = {key: request.form.get(key, "") for key in values}
            try:
                if request.form.get("action") == "preview":
                    if not billing["closed"]:
                        raise MensageriaError("O mês ainda está em andamento.")
                    micros = parse_brl(values["billed"])
                    if (not values["reference"].strip()
                            or len(values["reference"]) > 1000 or len(values["reason"]) > 1000):
                        raise MensageriaError("Informe as referências (até 1.000 caracteres); a observação também deve ter até 1.000 caracteres.")
                    comparison = {"billed": micros,
                                  "difference": micros - round_cents(billing["live"]["apured_micros"])}
                    return render_template("finance/reconciliation_month.html", billing=billing,
                                           values=values, comparison=comparison)
                if request.form.get("action") != "save":
                    raise MensageriaError("Operação inválida.")
                changed = record_month(
                    month, values["billed"], values["reference"], values["reason"],
                    current_user.username, request.form.get("token",""),
                    request.form.get("confirm") == "yes"
                )
            except MensageriaError as exc:
                flash(str(exc), "danger")
                return redirect(url_for("admin.finance_reconciliation_month", month=month))
            else:
                flash("Fechamento registrado." if changed else "Nenhuma alteração.", "success")
                return redirect(url_for("admin.finance_reconciliation", month=month))
        return render_template("finance/reconciliation_month.html", billing=billing,
                               values=values, comparison=comparison)

    @bp.get("/financeiro/conciliacao/<int:ledger_id>")
    @permission_required("finance.view")
    @permission_required("finance.reconcile")
    def finance_reconciliation_item(ledger_id):
        item = get_item(ledger_id)
        if item is None:
            abort(404)
        return render_template("finance/reconciliation_item.html", item=item)


    @bp.get("/financeiro/tarifas")
    @permission_required("finance.view")
    def finance_rates():

        return render_template(
            "finance/rates.html",
            rates=FinanceService().list_rates(),
            active_rates=get_active_rates()
        )

    @bp.route(
        "/financeiro/tarifas/<int:rate_id>/fonte",
        methods=["GET", "POST"]
    )
    @permission_required("finance.view")
    @permission_required("finance.manage_rates")
    def finance_rate_source(rate_id):
        rate = get_source_rate(rate_id)
        if rate is None:
            abort(404)

        values = {"source": rate["source"], "reason": ""}
        if request.method == "POST":
            values = {
                "source": request.form.get("source", ""),
                "reason": request.form.get("reason", "")
            }
            try:
                changed = correct_source(
                    rate_id, values["source"],
                    request.form.get("source_token", ""),
                    current_user.username, values["reason"]
                )
            except RateSourceConflict as exc:
                flash(str(exc), "warning")
                return redirect(
                    url_for("admin.finance_rate_source", rate_id=rate_id)
                )
            except MensageriaError as exc:
                flash(str(exc), "danger")
                # Não renovar o token de uma edição submetida com erro:
                # evita sobrescrever uma fonte atualizada em outra sessão.
                rate["source_token"] = request.form.get("source_token", "")
            else:
                flash(
                    "Fonte corrigida com sucesso." if changed
                    else "Nenhuma alteração na fonte.",
                    "success" if changed else "info"
                )
                return redirect(url_for("admin.finance_rates"))

        return render_template(
            "finance/rate_source_form.html", rate=rate, values=values
        )


    @bp.route(
        "/financeiro/tarifas/nova",
        methods=["GET", "POST"]
    )
    @permission_required("finance.manage_rates")
    def finance_rate_create():

        values = {
            "category": "UTILITY",
            "amount": "",
            "effective_from": FinanceService.today(),
            "source": ""
        }

        if request.method == "POST":

            values = {
                key: request.form.get(
                    key, ""
                ).strip()

                for key in values
            }

            try:

                if request.form.get("confirm") != "yes":

                    raise MensageriaError(
                        "Confirme o cadastro da tarifa."
                    )

                if len(values["amount"]) > 30:

                    raise MensageriaError(
                        "Valor monetario invalido."
                    )

                if len(values["source"]) > 1000:

                    raise MensageriaError(
                        "Fonte excede 1000 caracteres."
                    )

                FinanceService().create_rate(
                    category=values["category"],
                    amount=values["amount"],
                    effective_from=values["effective_from"],
                    source=values["source"],
                    operator=current_user.username
                )

                flash(
                    "Tarifa cadastrada com sucesso.",
                    "success"
                )

                return redirect(
                    url_for("admin.finance_rates")
                )

            except MensageriaError as exc:

                flash(str(exc), "danger")

        return render_template(
            "finance/rate_form.html",
            categories=FinanceService.CATEGORIES,
            values=values
        )

    @bp.get("/financeiro/orcamentos")
    @permission_required("finance.view")
    def finance_budgets():

        budgets = FinanceService().list_budgets()

        return render_template(
            "finance/budgets.html",
            budgets=budgets
        )

    @bp.route(
        "/financeiro/orcamentos/mensal",
        methods=["GET", "POST"]
    )
    @permission_required("finance.approve_budget")
    def finance_monthly_budget():

        values = {
            "month": request.args.get(
                "month",
                FinanceService.today()[:7]
            ),
            "amount": "",
            "reason": ""
        }

        if request.method == "GET":

            try:

                FinanceService.validate_month(
                    values["month"]
                )

            except MensageriaError:

                abort(400)

            budgets = FinanceService().list_budgets()

            budget = next(
                (
                    item for item in budgets["monthly"]

                    if item["month"] == values["month"]
                    and item["currency"] == "BRL"
                ),
                None
            )

            if budget:

                values["amount"] = format_money(
                    budget["limit_micros"]
                )

        if request.method == "POST":

            values = {
                key: request.form.get(
                    key, ""
                ).strip()

                for key in values
            }

            try:

                if request.form.get("confirm") != "yes":

                    raise MensageriaError(
                        "Confirme a autorizacao."
                    )

                if len(values["amount"]) > 30:

                    raise MensageriaError(
                        "Valor monetario invalido."
                    )

                if len(values["reason"]) > 2000:

                    raise MensageriaError(
                        "Justificativa excede 2000 caracteres."
                    )

                FinanceService().set_monthly_budget(
                    month=values["month"],
                    amount=values["amount"],
                    operator=current_user.username,
                    reason=values["reason"]
                )

                flash(
                    "Orcamento mensal atualizado.",
                    "success"
                )

                return redirect(
                    url_for("admin.finance_budgets")
                )

            except MensageriaError as exc:

                flash(str(exc), "danger")

        return render_template(
            "finance/monthly_budget.html",
            values=values
        )

    @bp.route(
        "/campanhas/<int:campaign_id>/orcamento",
        methods=["GET", "POST"]
    )
    @permission_required("finance.approve_budget")
    def finance_campaign_budget(campaign_id):

        campaign = get_campaign(campaign_id)

        editable = campaign["status"] in CAMPAIGN_BUDGET_EDITABLE_STATES
        blocked_post = request.method == "POST" and not editable
        if blocked_post:
            flash("O orçamento não pode ser alterado no estado atual da campanha.", "warning")

        service = FinanceService()

        values = {
            "amount": "",
            "reason": ""
        }

        budgets = service.list_budgets()

        budget = next(
            (
                item for item in budgets["campaigns"]

                if item["campaign_id"] == campaign_id
                and item["currency"] == "BRL"
            ),
            None
        )

        estimate = None
        estimate_error = None

        # Uma estimativa calculada hoje não representa o custo histórico de
        # uma campanha concluída. No modo consulta, exiba o orçamento registrado.
        if editable:
            try:
                estimate = service.estimate(campaign_id)
            except MensageriaError as exc:
                estimate_error = str(exc)

        if request.method == "GET":

            if budget:

                values["amount"] = format_money(
                    budget["limit_micros"]
                )

            elif estimate:

                values["amount"] = format_money(
                    estimate["estimated_micros"]
                )

        if request.method == "POST" and editable:

            values = {
                key: request.form.get(
                    key, ""
                ).strip()

                for key in values
            }

            try:

                if request.form.get("confirm") != "yes":

                    raise MensageriaError(
                        "Confirme a autorizacao."
                    )

                if len(values["amount"]) > 30:

                    raise MensageriaError(
                        "Valor monetario invalido."
                    )

                if len(values["reason"]) > 2000:

                    raise MensageriaError(
                        "Justificativa excede 2000 caracteres."
                    )

                service.set_campaign_budget(
                    campaign_id=campaign_id,
                    amount=values["amount"],
                    operator=current_user.username,
                    reason=operation_note(values["reason"], "Revisão de orçamento do conjunto." if budget else "Distribuição de orçamento ao conjunto."),
                    require_editable=True
                )

                flash(
                    "Orcamento da campanha atualizado.",
                    "success"
                )

                return redirect(
                    url_for(
                        "admin.campaign_detail",
                        campaign_id=campaign_id
                    )
                )

            except MensageriaError as exc:

                flash(str(exc), "danger")
                if get_campaign(campaign_id)["status"] not in CAMPAIGN_BUDGET_EDITABLE_STATES:
                    return redirect(url_for("admin.finance_campaign_budget", campaign_id=campaign_id), code=303)

        return render_template(
            "finance/campaign_budget.html",
            campaign=campaign,
            budget=budget,
            estimate=estimate,
            estimate_error=estimate_error,
            values=values,
            editable=editable
        ), 409 if blocked_post else 200

    @bp.get("/financeiro/historico")
    @permission_required("finance.audit")
    def finance_history():

        return render_template(
            "finance/history.html",
            history=FinanceService().history(
                limit=200
            )
        )
