"""Contabilidade conservadora local e reserva de capacidade."""
import math
from contextvars import ContextVar
from contextlib import contextmanager
from ..exceptions import MensageriaError
from .contact_delivery import assert_campaign_allowed
from .retry_gate import assert_retry_allowed
from . import recovery_hold
from datetime import datetime, timezone
from ..storage import get_connection
from .messaging_limits import MessagingLimitsService

DDL = '''CREATE TABLE IF NOT EXISTS messaging_quota_events (
 id INTEGER PRIMARY KEY AUTOINCREMENT,
 business_id TEXT NOT NULL, source_key TEXT NOT NULL,
 contact_id INTEGER, occurred_at INTEGER NOT NULL,
 units INTEGER NOT NULL CHECK(units > 0),
 source TEXT NOT NULL,
 UNIQUE(business_id, source_key))'''
BOOT = '''CREATE TABLE IF NOT EXISTS messaging_quota_bootstrap (
 business_id TEXT PRIMARY KEY, initialized_at INTEGER NOT NULL,
 legacy_buffer INTEGER NOT NULL CHECK(legacy_buffer >= 0))'''

def migrate():
    conn = get_connection()
    try:
        conn.execute('BEGIN IMMEDIATE')
        conn.execute(DDL)
        conn.execute(BOOT)
        conn.execute('CREATE INDEX IF NOT EXISTS idx_quota_window ON messaging_quota_events(business_id,occurred_at)')
        conn.commit()
    finally:
        conn.close()

def epoch(value):
    stamp = datetime.fromisoformat(value)
    if stamp.tzinfo is None:
        raise ValueError('Timestamp sem fuso horario')
    return math.ceil(stamp.timestamp())

class MessagingQuotaService:
    def __init__(self, limits=None):
        self.limits = limits or MessagingLimitsService()
        self.business = self.limits.scope[0]

    def bootstrap(self, legacy_buffer, confirm=False):
        if type(legacy_buffer) is not int or not 0 <= legacy_buffer <= 1000000:
            raise ValueError('Reserva historica invalida')
        conn = get_connection()
        try:
            conn.execute('BEGIN IMMEDIATE')
            now = math.ceil(self.limits.clock().timestamp())
            if conn.execute('SELECT 1 FROM messaging_quota_bootstrap WHERE business_id=?',(self.business,)).fetchone():
                raise ValueError('Historico ja inicializado para este portfolio')
            if conn.execute("SELECT 1 FROM campaign_recipients WHERE status='processing' LIMIT 1").fetchone():
                raise ValueError('Existe tentativa em processamento')
            if conn.execute('SELECT 1 FROM messaging_quota_events LIMIT 1').fetchone() or conn.execute('SELECT 1 FROM messaging_quota_bootstrap LIMIT 1').fetchone():
                raise ValueError('Banco ja possui historico de outro escopo; revisao necessaria')
            rows = conn.execute('''SELECT r.id,r.contact_id,r.attempts,r.last_attempt_at,r.status,m.created_at AS message_created
                FROM campaign_recipients r LEFT JOIN messages m ON m.id=r.message_id
                WHERE r.attempts>0 OR r.message_id IS NOT NULL''').fetchall()
            counts = {'campaign_attempt_units':0,'unlinked_outbound_units':0,'legacy_buffer':legacy_buffer}
            def add(key,contact,stamp,units,source):
                if stamp > now:
                    raise ValueError('Timestamp futuro; verificar relogio')
                conn.execute('INSERT INTO messaging_quota_events(business_id,source_key,contact_id,occurred_at,units,source) VALUES(?,?,?,?,?,?)',(self.business,key,contact,stamp,units,source))
            for row in rows:
                stamps = [epoch(x) for x in (row['last_attempt_at'],row['message_created']) if x]
                stamp = max(stamps) if stamps else now
                units = max(1,row['attempts'])
                add('recipient:'+str(row['id']),row['contact_id'],stamp,units,'campaign_history')
                counts['campaign_attempt_units'] += units
            for row in conn.execute('''SELECT m.id,m.contact_id,m.created_at FROM messages m
                WHERE m.direction='outbound' AND NOT EXISTS(SELECT 1 FROM campaign_recipients r WHERE r.message_id=m.id)'''):
                add('message:'+str(row['id']),row['contact_id'],epoch(row['created_at']),1,'unlinked_outbound')
                counts['unlinked_outbound_units'] += 1
            if legacy_buffer:
                add('legacy_buffer',None,now,legacy_buffer,'deleted_or_untracked_history')
            conn.execute('INSERT INTO messaging_quota_bootstrap VALUES(?,?,?)',(self.business,now,legacy_buffer))
            result = self._window(conn,now)
            if confirm: conn.commit()
            else: conn.rollback()
            return {'mode':'confirmed' if confirm else 'simulation',**counts,**result}
        finally:
            conn.close()

    def _window(self,conn,now):
        boot=conn.execute('SELECT 1 FROM messaging_quota_bootstrap WHERE business_id=?',(self.business,)).fetchone()
        row=conn.execute('''SELECT COALESCE(SUM(units),0) AS units,COUNT(DISTINCT contact_id) AS contacts,
            MIN(occurred_at) AS oldest FROM messaging_quota_events WHERE business_id=? AND occurred_at>?''', (self.business,now-86400)).fetchone()
        oldest=row['oldest']
        return {'initialized':bool(boot),'window_units':row['units'],'known_distinct_contacts':row['contacts'],
                'next_expiration_utc':datetime.fromtimestamp(oldest+86400,timezone.utc).isoformat() if oldest is not None else None}

    def status(self):
        limits=self.limits.status()
        conn=get_connection()
        try:
            window=self._window(conn,math.floor(self.limits.clock().timestamp()))
            held=recovery_hold.active(conn)
        finally:
            conn.close()
        nominal=limits['nominal_operational_limit']
        capacity=max(0,nominal-window['window_units']) if window['initialized'] and limits['quality_gate_ok'] and nominal is not None else None
        return {**window,'nominal_operational_limit':nominal,'local_capacity_estimate':capacity,
                'dispatch_control_installed':True,'capacity_gate_ok':bool(not held and capacity is not None and capacity > 0),
                **({'recovery_hold': True} if held else {}),
                'limits_fresh':limits['fresh'],'quality_gate_ok':limits['quality_gate_ok']}


class QuotaBlockError(MensageriaError):
    pass


def quota_check(conn, service, reserved_key=None):
    """Read current snapshot and quota inside the caller's transaction."""
    if not conn.in_transaction:
        raise MensageriaError('Controle de capacidade exige transacao ativa.')
    if recovery_hold.active(conn):
        raise QuotaBlockError(recovery_hold.REASON)
    now = math.floor(service.limits.clock().timestamp())
    window = service._window(conn, now)
    if not window['initialized']:
        raise QuotaBlockError('Historico de capacidade nao inicializado.')
    row = conn.execute("""SELECT * FROM messaging_limit_snapshots
        WHERE business_id=? AND waba_id=? AND phone_id=? ORDER BY id DESC LIMIT 1""", service.limits.scope).fetchone()
    if row is None or row['state'] != 'ok' or row['quality'] != 'GREEN':
        raise QuotaBlockError('Limite ou qualidade Meta indisponivel.')
    age = service.limits.clock().timestamp() - datetime.fromisoformat(row['checked_at']).timestamp()
    if not 0 <= age <= service.limits.max_age:
        raise QuotaBlockError('Consulta de limites vencida.')
    limit = row['limit_count']
    if type(limit) is not int or limit <= 0:
        raise QuotaBlockError('Limite finito nao confirmado; revisao necessaria.')
    nominal = max(0, limit-service.limits.margin)
    units = window['window_units']
    if reserved_key is not None:
        event = conn.execute('SELECT * FROM messaging_quota_events WHERE business_id=? AND source_key=?', (service.business,reserved_key)).fetchone()
        if event is None or event['source'] != 'campaign_reservation' or event['occurred_at'] <= now-86400:
            raise QuotaBlockError('Reserva operacional ausente ou vencida.')
        units -= event['units']
    if units >= nominal:
        raise QuotaBlockError('Capacidade operacional esgotada.')
    return nominal-units


def reserve_campaign(conn, service, recipient):
    quota_check(conn, service)
    key = 'recipient:' + str(recipient['recipient_id'])
    conn.execute('INSERT INTO messaging_quota_events(business_id,source_key,contact_id,occurred_at,units,source) VALUES(?,?,?,?,1,?)',
                 (service.business,key,recipient['contact_id'],math.ceil(service.limits.clock().timestamp()),'campaign_reservation'))


_send_context = ContextVar('mensageria_quota_send', default=None)

@contextmanager
def quota_send_context(recipient):
    if _send_context.get() is not None:
        raise MensageriaError('Contexto de envio ja ativo.')
    token = _send_context.set({'recipient_id':recipient['recipient_id'], 'phone':str(recipient['phone']),
                              'template':recipient['template_name'], 'language':recipient['language'], 'used':False})
    try:
        yield
    finally:
        _send_context.reset(token)


@contextmanager
def inbox_reply_context(token_id):
    if _send_context.get() is not None:
        raise MensageriaError('Contexto de envio ja ativo.')
    token = _send_context.set({'reply_token':token_id, 'used':False})
    try:
        yield _send_context.get()
    finally:
        _send_context.reset(token)


def require_send_context():
    state = _send_context.get()
    if state is None or state['used']:
        raise QuotaBlockError('Envio direto bloqueado. Utilize campanha autorizada.')
    return state


def authorize_http_send(endpoint, payload):
    """One use only; refresh the durable event immediately before HTTP POST."""
    state = require_send_context()
    service = MessagingQuotaService()
    if endpoint.strip('/') != service.limits.scope[2]+'/messages':
        raise QuotaBlockError('Escopo de envio divergente.')
    if 'reply_token' in state:
        from .inbox_replies import authorize_reply
        conn = get_connection()
        try:
            conn.execute('BEGIN IMMEDIATE')
            authorize_reply(conn,state,payload,service)
            conn.commit()
            state['used']=True
        finally:
            conn.close()
        return
    template = payload.get('template') or {}
    if (payload.get('type') != 'template' or str(payload.get('to')) != state['phone']
        or template.get('name') != state['template'] or (template.get('language') or {}).get('code') != state['language']):
        raise QuotaBlockError('Mensagem divergente da reserva.')
    conn = get_connection()
    try:
        conn.execute('BEGIN IMMEDIATE')
        key = 'recipient:'+str(state['recipient_id'])
        quota_check(conn,service,key)
        row = conn.execute('SELECT r.status,r.contact_id,c.status AS campaign_status FROM campaign_recipients r JOIN campaigns c ON c.id=r.campaign_id WHERE r.id=?', (state['recipient_id'],)).fetchone()
        if row is None or row['status'] != 'processing' or row['campaign_status'] != 'running':
            raise QuotaBlockError('Campanha ou destinatario fora do estado autorizado.')
        assert_campaign_allowed(conn,row['contact_id'])
        assert_retry_allowed(conn,state['recipient_id'])
        cur=conn.execute('UPDATE messaging_quota_events SET occurred_at=MAX(occurred_at,?),source=? WHERE business_id=? AND source_key=? AND source=?',
                     (math.ceil(service.limits.clock().timestamp()),'campaign_http_attempt',service.business,key,'campaign_reservation'))
        if cur.rowcount != 1:
            raise QuotaBlockError('Reserva operacional ja utilizada.')
        conn.commit()
        state['used']=True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
