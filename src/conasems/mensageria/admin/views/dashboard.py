
import os

from flask import render_template, current_app
from flask_login import current_user
from ...services.dispatch_monitor import read_runtime
from .operation import get_operation

from ...storage import get_connection

from ...services.finance import FinanceService
from ...services.money import format_brl

from ..permissions import permission_required, has_permission


def register_dashboard(bp):

    @bp.get("/")
    @permission_required("dashboard.view")
    def dashboard():

        conn = get_connection()

        try:

            conn.execute("BEGIN")

            counters = conn.execute("""

                SELECT

                    (
                        SELECT COUNT(*)
                        FROM messages
                        WHERE direction = 'outbound'
                    ) AS sent,

                    (
                        SELECT COUNT(*)
                        FROM messages
                        WHERE direction = 'outbound'
                          AND status IN (
                              'delivered',
                              'read'
                          )
                    ) AS delivered,

                    (
                        SELECT COUNT(*)
                        FROM messages
                        WHERE direction = 'outbound'
                          AND status = 'read'
                    ) AS read_count,

                    (
                        SELECT COUNT(*)
                        FROM messages
                        WHERE direction = 'outbound'
                          AND status = 'failed'
                    ) AS failed,

                    (
                        SELECT COUNT(*)
                        FROM contacts
                    ) AS contacts,

                    (
                        SELECT COUNT(*)
                        FROM campaigns
                        WHERE status IN (
                            'scheduled',
                            'running'
                        )
                    ) AS active_campaigns,

                    (
                        SELECT COUNT(*)
                        FROM webhook_events
                        WHERE processing_error
                            IS NOT NULL
                    ) AS event_errors

            """).fetchone()

            month = FinanceService.today()[:7]

            committed = (
                FinanceService.committed(
                    conn,
                    month=month
                )
            )

            campaigns = conn.execute("""
                SELECT
                    c.id,
                    c.name,
                    c.status,
                    COUNT(r.id) AS recipients

                FROM campaigns c

                LEFT JOIN campaign_recipients r
                    ON r.campaign_id = c.id

                GROUP BY c.id

                ORDER BY c.id DESC

                LIMIT 10

            """).fetchall()

            runtime=read_runtime()
            queue=None
            if has_permission(current_user,"operation.view"):
                try:
                    operation=get_operation()
                    runtime=operation["runtime"]
                    queue=operation["queue"]
                except Exception:
                    current_app.logger.exception("Falha ao obter previsão de fila")
            return render_template(
                "dashboard/index.html",
                counters=dict(counters),
                campaigns=[
                    dict(row)
                    for row in campaigns
                ],
                committed=format_brl(committed),
                dispatcher_runtime=runtime,
                dispatch_queue=queue
            )

        finally:

            conn.rollback()
            conn.close()

