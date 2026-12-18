"""Meta daily analytics; UTC buckets, not campaign attribution."""
import json, os, fcntl
from datetime import datetime, timezone, timedelta, date
from collections import defaultdict
from ..storage import get_connection, get_db_path
from ..config import Config
from ..whatsapp import WhatsApp

METRICS=('sent','delivered','read','clicks','unique_clicks')
def utcnow(): return datetime.now(timezone.utc)
def period(start,end):
    a=date.fromisoformat(start); b=date.fromisoformat(end)
    if not 0 <= (b-a).days <= 90 or b>utcnow().date(): raise ValueError('Periodo invalido (maximo 91 dias UTC).')
    return a,b

def count(value):
    if type(value) is not int or not 0<=value<=2**53-1: raise ValueError('Contagem invalida')
    return value

def parse(data, ident, start, end):
    if not isinstance(data,dict) or not isinstance(data.get('data'),list) or data.get('paging',{}).get('next'):
        raise ValueError('Resposta incompleta ou paginada')
    result={}
    for item in data['data']:
        if not isinstance(item.get('data_points'),list) or item.get('paging',{}).get('next'):
            raise ValueError('Pontos incompletos')
        for p in item['data_points']:
            if str(p['template_id'])!=ident: raise ValueError('Template divergente')
            stamp=p['start']; stop=p['end']
            if type(stamp) is not int or type(stop) is not int or stamp%86400 or stop-stamp!=86400: raise ValueError('Janela diaria UTC inesperada')
            day=datetime.fromtimestamp(stamp,timezone.utc).date().isoformat()
            if not start<=day<=end or day in result: raise ValueError('Dia divergente ou duplicado')
            values=[count(p[k]) if k in p and p[k] is not None else None for k in METRICS[:3]]
            buttons=p.get('clicked'); totals={'url_button':None,'unique_url_button':None}; seen=set()
            if buttons is not None:
                if not isinstance(buttons,list): raise ValueError('Cliques invalidos')
                for button in buttons:
                    kind=button['type']; label=button['button_content']; n=count(button['count'])
                    if not isinstance(label,str) or (kind,label) in seen: raise ValueError('Botao invalido ou duplicado')
                    seen.add((kind,label))
                    if kind in totals: totals[kind]=(totals[kind] or 0)+n
            result[day]=(*values,totals['url_button'],totals['unique_url_button'],json.dumps(buttons,ensure_ascii=False))
    return result

def sync(start,end,api=None,waba=None):
    a,b=period(start,end); waba=waba or Config.WABA_ID
    if not waba: raise ValueError('WABA ausente')
    fd=os.open(str(get_db_path().parent/'analytics-sync.lock'),os.O_CREAT|os.O_RDWR,0o600)
    try:
        fcntl.flock(fd,fcntl.LOCK_EX)
        return sync_locked(a,b,api or WhatsApp(),waba)
    finally: os.close(fd)

def sync_locked(a,b,api,waba):
    c=get_connection()
    try: templates=[str(r[0]) for r in c.execute("SELECT meta_id FROM templates WHERE status='APPROVED' ORDER BY meta_id")]
    finally: c.close()
    result={'templates':len(templates),'updated_days':0,'errors':0,'empty':0,'details':[]}
    for ident in templates:
        checked=utcnow().isoformat()
        try:
            start=int(datetime.combine(a,datetime.min.time(),tzinfo=timezone.utc).timestamp())
            end=min(int(datetime.combine(b+timedelta(days=1),datetime.min.time(),tzinfo=timezone.utc).timestamp()),int(utcnow().timestamp()))
            data=api._request('GET',f'{waba}/template_analytics',params={'start':start,'end':end,'granularity':'DAILY','metric_types':json.dumps(['SENT','DELIVERED','READ','CLICKED']),'template_ids':json.dumps([ident])})
            points=parse(data,ident,a.isoformat(),b.isoformat()); state='ok' if points else 'empty'; detail=f'{len(points)} dias retornados'
        except Exception as exc:
            points={}; state='error'; detail=type(exc).__name__; result['errors']+=1
        c=get_connection()
        try:
            c.execute('BEGIN IMMEDIATE')
            for day,values in points.items():
                c.execute('INSERT INTO template_analytics_daily VALUES(?,?,?,?,?,?,?,?,?,?) ON CONFLICT(waba_id,template_id,day) DO UPDATE SET sent=excluded.sent,delivered=excluded.delivered,read=excluded.read,clicks=excluded.clicks,unique_clicks=excluded.unique_clicks,buttons=excluded.buttons,fetched_at=excluded.fetched_at',(waba,ident,day,*values,checked))
            c.execute('INSERT INTO template_analytics_sync VALUES(?,?,?,?,?) ON CONFLICT(waba_id,template_id) DO UPDATE SET checked_at=excluded.checked_at,state=excluded.state,detail=excluded.detail',(waba,ident,checked,state,detail)); c.commit()
        finally: c.close()
        result['updated_days']+=len(points); result['empty']+=state=='empty'; result['details'].append(dict(template_id=ident,state=state,detail=detail))
    return result

def report(start,end,template='',category='',waba=None):
    period(start,end); waba=waba or Config.WABA_ID
    c=get_connection()
    try:
        c.execute('BEGIN')
        choices=[dict(r) for r in c.execute('SELECT meta_id,name,language,category,status FROM templates ORDER BY name,language')]
        rows=[dict(r) for r in c.execute("SELECT a.*,t.name,t.language,t.category,t.status FROM template_analytics_daily a LEFT JOIN templates t ON t.meta_id=a.template_id WHERE a.waba_id=? AND day BETWEEN ? AND ? ORDER BY day,template_id",(waba,start,end)) if (not template or r['template_id']==template) and (not category or r['category']==category)]
        status=[dict(r) for r in c.execute('SELECT s.*,t.name FROM template_analytics_sync s LEFT JOIN templates t ON t.meta_id=s.template_id WHERE s.waba_id=? ORDER BY t.name',(waba,))]
    finally: c.close()
    def aggregate(items):
        values={k:sum(x[k] for x in items if x[k] is not None) if any(x[k] is not None for x in items) else None for k in METRICS}
        values['partial']=[k for k in METRICS if any(x[k] is None for x in items)]
        def ratio(n,d): return round(values[n]*100/values[d],2) if values[n] is not None and values[d] and n not in values['partial'] and d not in values['partial'] else None
        values.update(delivery_rate=ratio('delivered','sent'),read_rate=ratio('read','delivered'),click_rate=ratio('unique_clicks','delivered')); return values
    groups=defaultdict(list); days=defaultdict(list)
    for r in rows: groups[r['template_id']].append(r); days[r['day']].append(r)
    return dict(start=start,end=end,template=template,category=category,choices=choices,rows=rows,status=status,totals=aggregate(rows),groups=[dict(template_id=k,name=v[0]['name'],language=v[0]['language'],category=v[0]['category'],**aggregate(v)) for k,v in groups.items()],days=[dict(day=k,**aggregate(v)) for k,v in days.items()])
