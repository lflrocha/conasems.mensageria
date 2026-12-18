"""Apuracao provisoria, somente leitura; nao altera compromissos financeiros."""
from collections import Counter
from datetime import datetime
from zoneinfo import ZoneInfo
from ..storage import get_connection
from .finance import FinanceService
from .money import format_brl

LABELS = {
    'billable': 'Tarifável', 'free': 'Gratuita', 'failed': 'Falha de entrega',
    'pending': 'Aguardando tarifação', 'conflict': 'Divergência nos eventos',
    'category_mismatch': 'Categoria divergente', 'missing_rate': 'Tarifa indisponível',
    'uncertain': 'Resultado incerto', 'released': 'Reserva liberada',
    'reserved': 'Reserva em processamento', 'unsupported': 'Modelo ou dados não suportados',
}

def classify(row, events, rates):
    if row['status'] == 'released' and not events:
        return 'released', None
    if row['status'] == 'reserved':
        return 'reserved', None
    if row['status'] == 'uncertain' or row['recipient_status'] == 'uncertain':
        return 'uncertain', None
    if not events:
        return ('failed' if row['message_status'] == 'failed' else 'pending'), None
    values = {e['billable'] for e in events if e['billable'] is not None}
    cats = {str(e['category']).upper() for e in events if e['category']}
    if len(values) > 1 or len(cats) > 1:
        return 'conflict', None
    if not values:
        return 'pending', None
    if row['status'] == 'released' or row['message_status'] not in ('delivered','read'):
        return 'conflict', None
    if values == {0}:
        return 'free', 0
    if cats != {row['category']}:
        return 'category_mismatch', None
    if row['country'] != 'BR' or row['currency'] != 'BRL' or any(e['pricing_model'] != 'PMP' for e in events):
        return 'unsupported', None
    # Use the delivery date in Brasilia; a late read must not move the tariff date.
    try:
        stamps = [datetime.fromisoformat(e['event_at']) for e in events]
        if any(t.tzinfo is None for t in stamps):
            return 'unsupported', None
        date = min(stamps).astimezone(ZoneInfo('America/Sao_Paulo')).date().isoformat()
    except (ValueError, TypeError):
        return 'unsupported', None
    # Do not silently apply a different rate or accounting month to an existing reservation.
    rate = next((r for r in rates if r['category'] == row['category'] and r['country'] == row['country'] and r['currency'] == row['currency'] and r['effective_from'] <= date), None)
    if rate is None:
        return 'missing_rate', None
    if date[:7] != row['accounting_month'] or rate['id'] != row['rate_id'] or rate['amount_micros'] != row['estimated_micros']:
        return 'conflict', None
    return 'billable', rate['amount_micros']


def summarize(conn, month=None, campaign_id=None):
    """Use a single read snapshot supplied by caller. One row per ledger record."""
    where = "l.currency='BRL'"
    params = []
    if month is not None:
        where += ' AND l.accounting_month=?'
        params.append(FinanceService.validate_month(month))
    if campaign_id is not None:
        where += ' AND l.campaign_id=?'
        params.append(campaign_id)
    rows = conn.execute("""SELECT l.*, r.status AS recipient_status, m.status AS message_status,
        c.name AS campaign_name FROM financial_ledger l
        LEFT JOIN campaign_recipients r ON r.id=l.recipient_id
        LEFT JOIN messages m ON m.id=l.message_id
        LEFT JOIN campaigns c ON c.id=l.campaign_id WHERE """ + where, params).fetchall()
    events = {}
    for e in conn.execute("""SELECT p.* FROM message_pricing p
        JOIN message_status s ON s.id=p.message_status_id AND s.message_id=p.message_id
        JOIN financial_ledger l ON l.message_id=p.message_id
        WHERE s.status IN ('delivered','read') AND """ + where, params):
        events.setdefault(e['message_id'], []).append(e)
    rates = conn.execute('SELECT * FROM financial_rates ORDER BY effective_from DESC,id DESC').fetchall()
    counts = Counter()
    groups = {}
    total = 0
    unresolved = 0
    for row in rows:
        kind, amount = classify(row, events.get(row['message_id'], []), rates)
        counts[kind] += 1
        key = (row['campaign_id'], row['category'])
        group = groups.setdefault(key, {'campaign_id':key[0], 'campaign_name':row['campaign_name'], 'category':key[1], 'records':0,'billable':0,'free':0,'unresolved':0,'apured_micros':0,'committed_micros':0,'confirmed_micros':0})
        group['records'] += 1
        if row['status'] != 'released':
            group['committed_micros'] += row['confirmed_micros'] if row['status']=='confirmed' else row['estimated_micros']
        if row['status']=='confirmed':
            group['confirmed_micros'] += row['confirmed_micros']
        if amount is not None:
            total += amount
            group['apured_micros'] += amount
            group[kind] += 1
        elif kind != 'released':
            unresolved += 1
            group['unresolved'] += 1
    for group in groups.values():
        for field in ('apured','committed','confirmed'):
            group[field] = format_brl(group[field+'_micros'])
    return {'month':month,'campaign_id':campaign_id,'records':len(rows), 'counts':dict(counts),
            'classifications':[{'label':label,'quantity':counts[key]} for key,label in LABELS.items()],
            'apured_micros':total,'apured':format_brl(total),'unresolved':unresolved,
            'groups':sorted(groups.values(),key=lambda g:(g['campaign_id'],g['category'])),
            'budget_changed':False}


def report(month=None,campaign_id=None):
    conn=get_connection()
    try:
        conn.execute('BEGIN')
        return summarize(conn,month,campaign_id)
    finally:
        conn.rollback()
        conn.close()
