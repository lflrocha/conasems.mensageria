"""Telemetria somente de observação; nunca autoriza nem envia mensagens."""
import json
import logging
import math
import os
import subprocess
import tempfile
import time
from pathlib import Path
from datetime import datetime, timezone
from collections import deque

from ..storage import get_db_path

UNIT = "conasems-mensageria-dispatcher.service"
LOG = logging.getLogger(__name__)
RESULT_STATES = {"accepted","sent","delivered","read","failed","skipped"}


def iso(value):
    return datetime.fromtimestamp(value, timezone.utc).isoformat() if value is not None else None


def heartbeat_path():
    return get_db_path().parent / "dispatcher-heartbeat.json"


class Heartbeat:
    """Sinal do processo, escrito atomicamente e limitado a uma vez a cada 5s."""
    def __init__(self,config,path=None):
        self.config=config
        self.path=Path(path) if path is not None else heartbeat_path()
        self.last_state=None
        self.last_write=-math.inf
        self.last_warning=-math.inf

    def publish(self,state,wait=0):
        now=time.time()
        tick=time.monotonic()
        if state==self.last_state and tick-self.last_write<5:
            return
        tmp=None
        try:
            fd,tmp=tempfile.mkstemp(prefix=".dispatcher-",dir=self.path.parent)
            with os.fdopen(fd,"w",encoding="utf-8") as f:
                json.dump(dict(pid=os.getpid(),state=state,checked_at=now,
                               wait_seconds=max(0,float(wait)),
                               enabled=bool(self.config.enabled),
                               rate=float(self.config.rate),
                               interval=float(self.config.interval)),f)
            os.replace(tmp,self.path)
            self.last_state=state
            self.last_write=tick
        except Exception:
            # Nenhuma falha de telemetria pode interromper o envio.
            if tick-self.last_warning>=60:
                LOG.warning("Sinal do dispatcher indisponível; envio não alterado.")
                self.last_warning=tick
        finally:
            if tmp is not None:
                try: os.unlink(tmp)
                except OSError: pass


def systemd_state():
    try:
        result=subprocess.run(["/usr/bin/systemctl","show",UNIT,"--no-pager",
           "--property=LoadState,ActiveState,SubState,Result,MainPID"],
           capture_output=True,text=True,timeout=2,check=False)
        data=dict(line.split("=",1) for line in result.stdout.splitlines() if "=" in line)
        if result.returncode or data.get("LoadState")!="loaded" or "ActiveState" not in data:
            return None
        return data
    except (OSError,subprocess.SubprocessError):
        return None


def read_runtime(path=None,system=None,now=None):
    now=time.time() if now is None else now
    sys=systemd_state() if system is None else system
    hb=None
    try:
        p=Path(path) if path is not None else heartbeat_path()
        if p.stat().st_size<=8192:
            data=json.loads(p.read_text(encoding="utf-8"))
            if (isinstance(data,dict) and type(data.get("pid")) is int
                    and type(data.get("checked_at")) in (int,float)
                    and math.isfinite(data["checked_at"]) and 0<=data["checked_at"]<=now+60
                    and type(data.get("wait_seconds")) in (int,float)
                    and math.isfinite(data["wait_seconds"])
                    and 0<=data["wait_seconds"]<=300
                    and type(data.get("rate")) in (int,float)
                    and math.isfinite(data["rate"]) and 0<data["rate"]<=1):
                hb=data
    except (OSError,ValueError,TypeError,RecursionError):
        pass
    active=sys.get("ActiveState") if sys else None
    pid=str(sys.get("MainPID","")) if sys else ""
    age=now-hb["checked_at"] if hb else None
    fresh=bool(hb and 0<=age<=max(90,hb["wait_seconds"]+90))
    verified=bool(active=="active" and fresh and str(hb["pid"])==pid and pid!="0")
    state="unknown"; label="Estado não confirmado"; tone="warning"
    if active=="failed":
        state,label,tone="error","Falha no serviço","warning"
    elif active in ("inactive","deactivating"):
        state,label,tone="stopped",("Encerrando" if active=="deactivating" else "Desligado"),"warning"
    elif active=="activating":
        state,label="starting","Iniciando"
    elif active=="active":
        if not verified:
            state,label="unconfirmed","Serviço ativo; sinal não confirmado"
        else:
            observed=hb.get("state")
            if observed in RESULT_STATES:
                state,label,tone="sending","Em execução","positive"
            elif observed=="idle":
                state,label,tone="idle","Disponível","positive"
            elif observed=="quota_wait":
                state,label="quota_wait","Aguardando capacidade"
            elif observed=="busy":
                state,label="busy","Aguardando lock"
            elif observed=="financial_block":
                state,label="financial_block","Bloqueio financeiro"
            elif observed=="uncertain":
                state,label="error","Resultado incerto"
            elif observed in ("error","safety_error"):
                state,label="error","Interrompido por segurança"
            elif observed in ("disabled","stopped"):
                state,label="stopping","Encerrando"
            else:
                state,label="starting","Inicializando"
    elif fresh:
        label="Sinal recente; serviço não confirmado"
    return dict(state=state,label=label,tone=tone,systemd=active,
                verified=verified,fresh=fresh,last_signal=iso(hb["checked_at"]) if hb else None,
                rate=hb["rate"] if verified else None,
                enabled=hb.get("enabled") if verified else None)


def observed_rate(conn,business,now):
    row=conn.execute("""SELECT COUNT(*) AS n,MIN(occurred_at) AS first,MAX(occurred_at) AS last
        FROM messaging_quota_events WHERE business_id=? AND source='campaign_http_attempt'
        AND occurred_at>? AND occurred_at<=?""",(business,now-600,now)).fetchone()
    n,first,last=row["n"],row["first"],row["last"]
    if n<5 or last-first<10 or now-last>90:
        return None
    return min(1.0,(n-1)/(last-first))


def queued_campaigns(conn, now):
    rows=conn.execute("""SELECT c.id,c.name,c.status,c.scheduled_at,
        COUNT(r.id) AS total,
        SUM(CASE WHEN r.status='queued' THEN 1 ELSE 0 END) AS queued,
        SUM(CASE WHEN r.status='processing' THEN 1 ELSE 0 END) AS processing,
        SUM(CASE WHEN r.status='pending' THEN 1 ELSE 0 END) AS pending,
        SUM(CASE WHEN r.status IN ('queued','processing','pending','uncertain') THEN 0 ELSE 1 END) AS processed,
        SUM(CASE WHEN r.status='uncertain' THEN 1 ELSE 0 END) AS uncertain,
        SUM(CASE WHEN r.status='queued' AND (r.attempts<>0 OR r.message_id IS NOT NULL
            OR julianday(r.next_attempt_at) IS NULL) THEN 1 ELSE 0 END) AS blocked,
        MIN(CASE WHEN r.status='queued' THEN julianday(r.next_attempt_at) END) AS min_due,
        MAX(CASE WHEN r.status='queued' THEN julianday(r.next_attempt_at) END) AS max_due,
        julianday(c.scheduled_at) AS campaign_due
        FROM campaigns c JOIN campaign_recipients r ON r.campaign_id=c.id
        WHERE c.status IN ('scheduled','running','paused')
        GROUP BY c.id HAVING queued>0 OR processing>0 OR pending>0 OR uncertain>0
        ORDER BY CASE c.status WHEN 'running' THEN 0 WHEN 'scheduled' THEN 1 ELSE 2 END,
          julianday(c.scheduled_at), c.id""").fetchall()
    result=[]
    for r in rows:
        item=dict(r,eta=None,eta_reason=None)
        for key in ("min_due","max_due","campaign_due"):
            v=item[key]
            item[key]=math.ceil((v-2440587.5)*86400-0.001) if v is not None else None
        item["remaining"]=item["queued"]+item["processing"]
        item["percent"]=round(100*item["processed"]/item["total"],1) if item["total"] else 0
        result.append(item)
    return result


def estimate(campaigns, runtime, *, now, capacity, nominal, expirations,
             observed, processing, uncertain, quota_reason):
    """Simulação condicional de uma unidade por tentativa e janela móvel de 24h."""
    active=[c for c in campaigns if c["status"] in ("scheduled","running")]
    total=sum(c["remaining"] for c in active)
    waiting=sum(c["remaining"] for c in campaigns if c["status"]=="paused")
    model=dict(campaigns=campaigns,remaining=total,paused=waiting,
               rate=None,rate_source=None,eta=None,reason=None)
    for c in campaigns:
        if c["status"]=="paused":
            c["eta_reason"]="Campanha pausada"
    def blocked(reason):
        model["reason"]=reason
        for c in active:
            c["eta_reason"]=reason
        return model
    if not total:
        return blocked("Sem disparos na fila ativa.")
    if not runtime["verified"] or runtime["state"] not in ("sending","idle","quota_wait"):
        return blocked("Dispatcher indisponível ou aguardando verificação.")
    if uncertain or processing>1:
        return blocked("Existe processamento pendente de verificação ou resultado incerto.")
    if capacity is None or nominal is None or nominal<=0:
        return blocked(quota_reason or "Capacidade operacional não confirmada.")
    if total>250000:
        return blocked("Fila acima do limite de cálculo desta previsão.")
    for c in active:
        if c["blocked"] or c["uncertain"] or c["pending"] or c["campaign_due"] is None:
            return blocked("Há destinatários ou agendamentos que precisam de revisão.")
        if c["queued"]:
            if c["min_due"] is None or c["max_due"] is None:
                return blocked("Agendamento de destinatários incompleto.")
            # Se houver horários heterogêneos futuros, não presumir a ordem do dispatcher.
            if max(now,c["campaign_due"],c["min_due"]) != max(now,c["campaign_due"],c["max_due"]):
                return blocked("Destinatários possuem horários futuros diferentes.")
    rate=min(runtime["rate"],observed) if observed else runtime["rate"]
    if not rate or rate<=0:
        return blocked("Velocidade indisponível.")
    model["rate"]=rate
    model["rate_source"]="observed" if observed else "configured"
    step=1/rate
    # A reserva do envio em processamento já integra a janela; não reservar duas vezes.
    t=float(now)+step*processing
    events=deque((float(r["occurred_at"])+86400,int(r["units"])) for r in expirations)
    used=sum(n for _,n in events)
    pending=[c for c in active if c["queued"]]
    while pending:
        def due(c): return max(c["campaign_due"],c["max_due"])
        available=[c for c in pending if due(c)<=t]
        if not available:
            t=max(t,min(due(c) for c in pending))
            available=[c for c in pending if due(c)<=t]
        c=min(available,key=lambda c:(c["status"]!="running",c["campaign_due"],c["id"]))
        pending.remove(c)
        for _ in range(c["queued"]):
            # Eventos são cronológicos; cada nova tentativa expira em 24h.
            while events and events[0][0]<=t:
                used-=events.popleft()[1]
            while used>=nominal:
                if not events:
                    return blocked("Inconsistência na janela de capacidade.")
                t=max(t,events[0][0])
                while events and events[0][0]<=t:
                    used-=events.popleft()[1]
            used+=1
            events.append((t+86400,1))
            t+=step
        c["eta"]=iso(math.ceil(t))
    for c in active:
        if not c["queued"] and c["processing"]:
            c["eta"]=iso(math.ceil(now+step*processing))
    model["eta"]=max((c["eta"] for c in active if c["eta"]),default=None)
    return model
