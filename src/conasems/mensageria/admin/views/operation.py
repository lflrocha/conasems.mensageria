import math
import os
from datetime import datetime, timezone
from flask import render_template, current_app
from ...storage import get_connection
from ...services.messaging_quota import MessagingQuotaService, quota_check, QuotaBlockError
from ...services.messaging_limits import TIERS
from ...services.dispatch_monitor import read_runtime, observed_rate, queued_campaigns, estimate
from ..permissions import permission_required

def release_time(events, units, nominal):
    if nominal is None or nominal <= 0 or units < nominal:
        return None
    for row in events:
        units -= row['units']
        if units < nominal:
            return datetime.fromtimestamp(row['occurred_at'] + 86400, timezone.utc).isoformat()
    return None

def get_operation():
    service = MessagingQuotaService()
    limits = service.limits
    conn = get_connection()
    try:
        conn.execute('BEGIN')
        now = math.floor(limits.clock().timestamp())
        history = [dict(r) for r in conn.execute('''SELECT checked_at,state,tier,limit_count,quality
            FROM messaging_limit_snapshots WHERE business_id=? AND waba_id=? AND phone_id=?
            ORDER BY id DESC LIMIT 30''', limits.scope)]
        snapshot = history[0] if history else None
        age = limits.clock().timestamp() - datetime.fromisoformat(snapshot['checked_at']).timestamp() if snapshot else None
        fresh = age is not None and 0 <= age <= limits.max_age
        limit = snapshot['limit_count'] if snapshot and snapshot['state']=='ok' else None
        nominal = max(0, limit-limits.margin) if type(limit) is int and limit > 0 else None
        window = service._window(conn, now)
        groups = [dict(r) for r in conn.execute('''SELECT source,SUM(units) AS units FROM messaging_quota_events
            WHERE business_id=? AND occurred_at>? GROUP BY source ORDER BY source''', (service.business,now-86400))]
        expirations = conn.execute('''SELECT occurred_at,SUM(units) AS units FROM messaging_quota_events
            WHERE business_id=? AND occurred_at>? GROUP BY occurred_at ORDER BY occurred_at''',(service.business,now-86400)).fetchall()
        reason = None
        capacity = None
        try:
            capacity = quota_check(conn, service)
        except QuotaBlockError as exc:
            reason = str(exc)
            if reason == 'Capacidade operacional esgotada.':
                capacity = 0
        counts = {r['status']:r['n'] for r in conn.execute('SELECT status,COUNT(*) AS n FROM campaign_recipients GROUP BY status')}
        campaigns = {r['status']:r['n'] for r in conn.execute('SELECT status,COUNT(*) AS n FROM campaigns GROUP BY status')}
        processing = counts.get('processing',0)
        uncertain = conn.execute("SELECT COUNT(*) FROM campaign_recipients r JOIN campaigns c ON c.id=r.campaign_id WHERE r.status='uncertain' AND c.status IN ('scheduled','running')").fetchone()[0]
        runtime=read_runtime()
        queue=estimate(queued_campaigns(conn,now),runtime,now=now,capacity=capacity,nominal=nominal,
                       expirations=expirations,observed=observed_rate(conn,service.business,now),
                       processing=processing,uncertain=uncertain,quota_reason=reason)
        return dict(snapshot=snapshot, history=history, fresh=fresh, age=age, limit=limit, nominal=nominal,
            margin=limits.margin, max_age=limits.max_age, window=window, groups=groups, capacity=capacity,
            reason=reason, next_release=release_time(expirations,window['window_units'],nominal) if window['initialized'] else None,
            counts=counts,campaigns=campaigns,processing=processing,uncertain=uncertain,
            runtime=runtime, queue=queue,
            updated=datetime.fromtimestamp(now,timezone.utc).isoformat())
    finally:
        conn.rollback()
        conn.close()

def register_operation(bp):
    @bp.get('/operacao')
    @permission_required('operation.view')
    def operation():
        try:
            data = get_operation()
        except Exception:
            current_app.logger.exception('Falha na consulta operacional')
            return render_template('operation/index.html', data=None), 503
        return render_template('operation/index.html', data=data)
