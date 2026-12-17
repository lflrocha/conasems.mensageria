"""Consulta e histórico de limites. Não autoriza nem realiza disparos."""
import json
import os
from datetime import datetime, timezone
from ..config import Config
from ..storage import get_connection
from ..whatsapp import WhatsApp

FIELD = 'whatsapp_business_manager_messaging_limit'
TIERS = {'TIER_50': 50, 'TIER_250': 250, 'TIER_2K': 2000,
         'TIER_10K': 10000, 'TIER_100K': 100000, 'TIER_UNLIMITED': None}
QUALITIES = {'GREEN','YELLOW','RED','UNKNOWN'}

def setting(name, default, low, high):
    value = int(os.getenv(name, str(default)))
    if not low <= value <= high:
        raise ValueError('Configuracao fora da faixa: ' + name)
    return value

class MessagingLimitsService:
    def __init__(self, api=None, scope=None, clock=None):
        self.api = api
        self.scope = tuple(scope or (Config.BUSINESS_ID, Config.WABA_ID, Config.PHONE_NUMBER_ID))
        if len(self.scope) != 3 or not all(isinstance(x,str) and x.strip() for x in self.scope):
            raise ValueError('Configure business, WABA e telefone.')
        self.clock = clock or (lambda: datetime.now(timezone.utc))
        self.max_age = setting('MENSAGERIA_LIMITS_MAX_AGE',900,60,86400)
        self.margin = setting('MENSAGERIA_LIMITS_SAFETY_MARGIN',100,0,1000000)

    def sync(self):
        # Serializa consultas para impedir que uma resposta antiga sobrescreva outra.
        import fcntl
        from ..storage import get_db_path
        path = get_db_path().parent / 'messaging-limits.lock'
        fd = os.open(str(path), os.O_CREAT | os.O_RDWR, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            return self._sync_locked()
        finally:
            os.close(fd)

    def _sync_locked(self):
        checked = self.clock().isoformat()
        details = {}
        values = {}
        quality = None
        try:
            api = self.api if self.api is not None else WhatsApp()
            for name, ident, fields in (
                ('phone', self.scope[2], 'id,quality_rating,'+FIELD),
                ('waba', self.scope[1], 'id,'+FIELD)):
                try:
                    data = api._request('GET', ident, params={'fields': fields})
                    if str(data.get('id')) != ident:
                        raise ValueError('Identidade inesperada')
                    tier = data.get(FIELD)
                    if not isinstance(tier,str) or tier not in TIERS:
                        raise ValueError('Tier desconhecido')
                    values[name] = tier
                    if name == 'phone':
                        quality = data.get('quality_rating')
                    details[name] = {'state':'ok','tier':tier}
                except Exception as exc:
                    details[name] = {'state':'error','type':type(exc).__name__}
        except Exception as exc:
            details['client'] = {'state':'error','type':type(exc).__name__}
        valid = len(values)==2 and len(set(values.values()))==1 and isinstance(quality,str) and quality in QUALITIES
        tier = values.get('phone') if valid else None
        state = 'ok' if valid else 'error'
        conn = get_connection()
        try:
            conn.execute('BEGIN IMMEDIATE')
            conn.execute('''INSERT INTO messaging_limit_snapshots
                (business_id,waba_id,phone_id,checked_at,state,tier,limit_count,quality,details)
                VALUES (?,?,?,?,?,?,?,?,?)''', (*self.scope, checked,state,tier,TIERS.get(tier),
                    quality if isinstance(quality,str) and quality in QUALITIES else None,
                    json.dumps(details,ensure_ascii=False)))
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()
        return self.status()

    def history(self, limit=20):
        if not 1 <= limit <= 1000:
            raise ValueError('Limite de historico invalido')
        conn = get_connection()
        try:
            rows = conn.execute('''SELECT * FROM messaging_limit_snapshots
                WHERE business_id=? AND waba_id=? AND phone_id=? ORDER BY id DESC LIMIT ?''', (*self.scope,limit)).fetchall()
            return [dict(r, details=json.loads(r['details'])) for r in rows]
        finally:
            conn.close()

    def status(self):
        rows = self.history(1)
        row = rows[0] if rows else None
        age = (self.clock()-datetime.fromisoformat(row['checked_at'])).total_seconds() if row else None
        fresh = age is not None and 0 <= age <= self.max_age
        ready = bool(row and row['state']=='ok' and fresh and row['quality']=='GREEN')
        finite = row['limit_count'] if row and row['state']=='ok' else None
        return {'snapshot':row,'age_seconds':age,'fresh':fresh,'quality_gate_ok':ready,
                'safety_margin':self.margin,'max_age_seconds':self.max_age,
                'nominal_operational_limit':max(0,finite-self.margin) if ready and finite is not None else None,
                'unlimited_reported':bool(row and row['state']=='ok' and row['tier']=='TIER_UNLIMITED'),
                'dispatch_control_installed':False}
