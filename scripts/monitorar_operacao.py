#!/usr/bin/env python3
"""Sondagens operacionais somente de leitura; alertas em estado independente."""
import argparse
from dataclasses import asdict
from datetime import datetime, timezone
import http.client
import json
import os
from pathlib import Path
import shutil
import sqlite3
import ssl
import subprocess
import sys
import time
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

from dotenv import load_dotenv
from conasems.mensageria.storage import get_db_path
from conasems.mensageria.services.dispatch_monitor import read_runtime
from conasems.mensageria.services.operational_alerts import Observation, cycle, report
from conasems.mensageria.services.smtp_service import mailbox, EmailError, SMTPService
from conasems.mensageria.services import recovery_hold, package_updates
from conasems.mensageria.services.alert_catalog import LABELS, SCHEDULES
import backup_mensageria as backup
import backup_externo as external

STATE=Path("/var/lib/conasems-mensageria-monitor/monitor.sqlite")
DEFAULT_URL="https://mensageria.beat-ti.com.br/health"
UNITS=tuple(SCHEDULES)


def check(key, label, severity, fn, out):
    try:
        state,detail=fn()
    except Exception:
        state,detail="unknown","Não foi possível consultar esta verificação."
    out.append(Observation(key,LABELS.get(key,label),severity,state,detail))


def result(problem, good, bad):
    return ("problem",bad) if problem else ("ok",good)


def health(url):
    u=urlsplit(url)
    if (u.scheme!="https" or not u.hostname or u.port not in (None,443) or
            u.username or u.password or u.query or u.fragment or u.path!="/health"):
        raise ValueError("URL de saúde inválida.")
    context=ssl.create_default_context()
    context.minimum_version=ssl.TLSVersion.TLSv1_2
    c=http.client.HTTPSConnection(u.hostname,443,timeout=5,context=context)
    try:
        c.request("GET","/health",headers={"Accept":"application/json"})
        r=c.getresponse()
        body=r.read(4097)
        if r.status!=200 or len(body)>4096:
            return "problem","O endereço público não respondeu corretamente à verificação HTTPS."
        return result(json.loads(body)!={"status":"ok"},"Aplicação acessível por HTTPS.","A resposta de saúde da aplicação não é a esperada.")
    except (OSError,http.client.HTTPException,ValueError):
        return "problem","O endereço público não respondeu corretamente à verificação HTTPS."
    finally:
        c.close()


def unit(name):
    command=["/usr/bin/systemctl","show",name,"--no-pager","--property=LoadState,ActiveState,SubState,Result,MainPID"]
    p=subprocess.run(command,capture_output=True,text=True,timeout=3,check=False)
    if p.returncode:
        raise ValueError
    values=dict(line.split("=",1) for line in p.stdout.splitlines() if "=" in line)
    if values.get("LoadState")!="loaded":
        return {"ActiveState":"missing"}
    return values


def service(name):
    state=unit(name).get("ActiveState")
    return result(state!="active","Serviço da aplicação em execução.","Serviço da aplicação não está em execução.")


def dispatcher():
    if os.getenv("MENSAGERIA_DISPATCHER_ENABLED","false").lower().strip()!="true":
        return "ignored","Envio automático desabilitado na configuração."
    system=unit("conasems-mensageria-dispatcher.service")
    runtime=read_runtime(system=system)
    ok=runtime["verified"] and runtime["state"] in ("idle","sending","busy","quota_wait")
    if runtime["verified"] and runtime["state"]=="financial_block":
        return "problem","Envios interrompidos por bloqueio financeiro."
    return result(not ok,"Processo ativo, com sinal recente.","Processo de envio parado, em falha ou sem sinal recente.")


def schedules():
    """Um incidente de rotina, com o resultado individual de cada agendamento."""
    lines=[]
    states=[]
    for name,(label,_) in SCHEDULES.items():
        if name=="password-reset" and os.getenv("MENSAGERIA_PASSWORD_RESET_ENABLED","false").strip().lower()!="true":
            continue
        try:
            timer=unit("conasems-mensageria-"+name+".timer")
            job=unit("conasems-mensageria-"+name+".service")
            if name=="updates" and unit("conasems-mensageria-updates.path").get("ActiveState")!="active":
                state,detail="problem","Acionamento manual da consulta não está ativo."
            elif timer.get("ActiveState")!="active":
                state,detail="problem","Agendamento não está ativo."
            elif job.get("ActiveState")=="missing":
                state,detail="problem","Serviço não instalado."
            elif job.get("ActiveState")=="failed":
                state,detail="problem","Última execução falhou."
            elif job.get("ActiveState") in ("active","activating"):
                state,detail="ok","Agendamento ativo; serviço em execução."
            elif job.get("ActiveState")=="inactive" and job.get("Result")=="success":
                state,detail="ok","Agendamento ativo; sem falha registrada."
                if name=="apt-update":
                    stamp=package_updates.apt_stamp()
                    age=time.time()-stamp if stamp is not None else None
                    if age is None or not -300<=age<=package_updates.APT_STALE_SECONDS:
                        state,detail="problem","Não há registro válido de atualização das listas APT nas últimas 48 horas."
                    else:
                        detail=f"Listas APT atualizadas há {max(0,age)/3600:.1f} h."
            elif job.get("ActiveState")=="inactive" and job.get("Result") not in (None,"success"):
                state,detail="problem","Última execução não foi bem-sucedida."
            else:
                state,detail="unknown","Não foi possível confirmar o resultado do serviço."
        except Exception:
            state,detail="unknown","Não foi possível consultar o agendamento ou o serviço."
        states.append(state)
        status={"ok":"OK","problem":"Problema","unknown":"Não verificado"}[state]
        lines.append(f"{label}: {status} — {detail}")
    overall="problem" if "problem" in states else ("unknown" if "unknown" in states else "ok")
    return overall,"\n".join(lines)


def backup_time(name):
    if not backup.NAME.fullmatch(name):
        raise ValueError
    return datetime.strptime(name[7:23],"%Y%m%dT%H%M%SZ").replace(tzinfo=timezone.utc).timestamp()


def local_backup(now):
    paths=external.directories(backup.ROOT)
    if not paths:
        return "problem","Nenhum backup local publicado."
    latest=paths[0]
    # A publicação do diretório é atômica pelo gerador. Aqui apenas presença,
    # estrutura e idade (sem recalcular todo o arquivo cifrado a cada cinco minutos).
    backup.private_dir(latest)
    if {p.name for p in latest.iterdir()}!={*backup.FILES,"manifesto.json"}:
        return "problem","Conjunto de backup local incompleto."
    for name in (*backup.FILES,"manifesto.json"):
        if backup.regular(latest/name).st_size<=0:
            return "problem","Conjunto de backup local inválido."
    age=now-backup_time(latest.name)
    detail=f"Último backup publicado há {max(0,age)/3600:.1f} h."
    return result(not -300<=age<=8*3600,detail,detail+" Horário inválido ou cópia fora do limite de 8 horas.")


def remote_backup(now):
    try:
        info=external.status(backup.ROOT,external.STATE)
    except (external.TransferError, backup.BackupError, OSError, ValueError):
        return "problem","Não foi possível consultar os comprovantes de upload; rodízio local protegido."
    retained=info.get("retencao_sem_confirmacao",0)
    if retained:
        return "problem",f"Backups com mais de 14 dias sem comprovante externo válido e recente: {retained}. Preservados pelo rodízio."
    if info["alerta"]:
        return "problem","Cópia externa sem confirmação recente ou com erros registrados."
    # Não alertar enquanto um backup novo aguarda a próxima janela de upload.
    late=0
    for path in external.directories(backup.ROOT):
        rec=external.receipt(external.STATE,path.name)
        if not external.confirmed(path,rec) and now-backup_time(path.name)>45*60:
            late+=1
    return result(bool(late),"Comprovante de upload recente; nenhuma cópia aguardando há mais de 45 minutos.",
                  f"Backups aguardando upload há mais de 45 minutos: {late}.")


def disk(path):
    usage=shutil.disk_usage(path)
    if usage.total<=0:
        raise ValueError
    percent=100*usage.free/usage.total
    return result(percent<10 or usage.free<1024**3,
                  f"Espaço livre: {percent:.1f}%.",f"Espaço em disco insuficiente: {percent:.1f}% livre.")


def readonly_db(path):
    path=Path(path).resolve(strict=True)
    conn=sqlite3.connect(path.as_uri()+"?mode=ro",uri=True,timeout=3)
    try:
        conn.row_factory=sqlite3.Row
        conn.execute("PRAGMA query_only=ON")
        return conn
    except BaseException:
        conn.close()
        raise


def database_error(exc):
    """Causas operacionais seguras; não expor texto SQL, caminhos ou dados."""
    if isinstance(exc,FileNotFoundError):
        return "Arquivo do banco não encontrado."
    if isinstance(exc,PermissionError):
        return "O serviço não tem permissão para acessar o banco."
    code=getattr(exc,"sqlite_errorname","") or ""
    if code in ("SQLITE_READONLY_DIRECTORY","SQLITE_READONLY_CANTINIT","SQLITE_READONLY_CANTLOCK","SQLITE_IOERR_SHMOPEN","SQLITE_IOERR_SHMLOCK","SQLITE_IOERR_SHMMAP"):
        return "SQLite não conseguiu acessar ou inicializar os arquivos auxiliares do modo WAL ("+code+")."
    if code.startswith(("SQLITE_BUSY","SQLITE_LOCKED")):
        return "Banco temporariamente ocupado."
    if code.startswith("SQLITE_CANTOPEN"):
        return "SQLite não conseguiu abrir o banco ou seus arquivos auxiliares."
    if code.startswith(("SQLITE_CORRUPT","SQLITE_NOTADB")):
        return "SQLite indicou problema de integridade; requer diagnóstico administrativo."
    return "Não foi possível consultar o banco. Verifique a configuração e o acesso do monitor."


def aggregate(conn, out, now):
    stamp=datetime.fromtimestamp(now,timezone.utc)
    local=stamp.astimezone(ZoneInfo("America/Sao_Paulo"))
    def n(sql,args=()):
        return conn.execute(sql,args).fetchone()[0]
    def uncertain():
        count=n("SELECT COUNT(*) FROM campaign_recipients WHERE status='uncertain'")+n("SELECT COUNT(*) FROM inbox_replies WHERE status='uncertain'")
        timeout=max(300,int(os.getenv("MENSAGERIA_DISPATCHER_RECOVERY_TIMEOUT","300")))
        overdue=n("""SELECT COUNT(*) FROM campaign_recipients WHERE status='processing'
                     AND (julianday(last_attempt_at) IS NULL OR julianday(last_attempt_at)<julianday(?)-?/86400.0)""",
                  (stamp.isoformat(),timeout))
        overdue+=n("""SELECT COUNT(*) FROM inbox_replies WHERE status='sending'
                       AND (julianday(updated_at) IS NULL OR julianday(updated_at)<julianday(?)-?/86400.0)""",
                   (stamp.isoformat(),timeout))
        detail=f"Envios ou respostas com resultado desconhecido: {count}; em processamento além de {timeout} s: {overdue}."
        return result(count+overdue>0,detail,detail+" Consulte as ocorrências antes de tentar reenviar.")
    def webhook():
        count=n("""SELECT COUNT(*) FROM webhook_events WHERE processed_at IS NULL
                   AND (julianday(received_at) IS NULL OR julianday(received_at)<julianday(?)-5.0/1440)""",(stamp.isoformat(),))
        return result(count>0,"Nenhum evento recebido ficou pendente por mais de 5 minutos.",f"Webhooks não processados há mais de cinco minutos: {count}.")
    def login():
        count=n("""SELECT COUNT(*) FROM admin_audit WHERE action IN ('login','login_password','mfa')
                AND outcome IN ('failed','blocked') AND julianday(created_at)>julianday(?)-15.0/1440
                AND julianday(created_at)<=julianday(?)""",(stamp.isoformat(),stamp.isoformat()))
        locks=n("""SELECT COUNT(*) FROM admin_audit WHERE action IN ('login_lock','mfa_lock')
                AND julianday(created_at)>julianday(?)-15.0/1440 AND julianday(created_at)<=julianday(?)""",(stamp.isoformat(),stamp.isoformat()))
        detail=f"Últimos 15 min: {count} falhas ou tentativas bloqueadas; {locks} novos bloqueios de acesso."
        return result(count>=10 or locks>0,detail,detail+" Verifique a auditoria administrativa.")
    def meta_row():
        scope=tuple(os.getenv(k,"") for k in ("META_BUSINESS_ID","META_WABA_ID","META_PHONE_NUMBER_ID"))
        if not all(scope):
            raise ValueError
        row=conn.execute("""SELECT checked_at,state,quality,limit_count FROM messaging_limit_snapshots
                       WHERE business_id=? AND waba_id=? AND phone_id=? ORDER BY id DESC LIMIT 1""",scope).fetchone()
        if row is None:
            return None,scope,"Nenhuma consulta de limites registrada para a conta configurada."
        age=now-datetime.fromisoformat(row["checked_at"]).timestamp()
        if row["state"]!="ok":
            return None,scope,"A última sincronização de limites não foi bem-sucedida."
        if not 0<=age<=int(os.getenv("MENSAGERIA_LIMITS_MAX_AGE","900")):
            return None,scope,"A consulta de limites está desatualizada."
        return row,scope,None
    def quality():
        row,_,error=meta_row()
        if error:
            return "problem",error
        levels={"GREEN":"Verde","YELLOW":"Amarela","RED":"Vermelha"}
        quality=levels.get(row["quality"],"Não confirmada")
        return result(row["quality"]!="GREEN","Qualidade verde; consulta de limites recente.",
                      f"Qualidade da conta na Meta: {quality}.")
    def capacity():
        row,scope,error=meta_row()
        if row is None or row["quality"]!="GREEN":
            return "unknown","Capacidade não calculada: consulte a qualidade e os limites da Meta."
        if not row["limit_count"]:
            return "ignored","A Meta não informou um limite finito para calcular o percentual de uso."
        nominal=max(0,row["limit_count"]-int(os.getenv("MENSAGERIA_LIMITS_SAFETY_MARGIN","100")))
        if not nominal or not n("SELECT COUNT(*) FROM messaging_quota_bootstrap WHERE business_id=?",(scope[0],)):
            return "problem","Capacidade nominal ou histórico local indisponível."
        used=n("SELECT COALESCE(SUM(units),0) FROM messaging_quota_events WHERE business_id=? AND occurred_at>?",(scope[0],int(now)-86400))
        pct=100*used/nominal
        detail=f"Utilização em 24 h: {used} de {nominal} unidades ({pct:.1f}%)."
        return result(pct>=90,detail,detail+" Limite de alerta atingido.")
    def budget():
        month=local.strftime("%Y-%m")
        limit=n("SELECT COALESCE(MAX(limit_micros),-1) FROM financial_monthly_budgets WHERE month=? AND currency='BRL'",(month,))
        if limit<0:
            return "ignored","Sem orçamento mensal cadastrado."
        used=n("""SELECT COALESCE(SUM(CASE WHEN status='confirmed' THEN confirmed_micros ELSE estimated_micros END),0)
                FROM financial_ledger WHERE currency='BRL' AND accounting_month=?
                AND status IN ('reserved','estimated','confirmed','uncertain')""",(month,))
        if limit==0:
            return result(used>0,"Orçamento zero sem comprometimento.","Orçamento zero com valor comprometido.")
        pct=100*used/limit
        def money(micros):
            from decimal import Decimal
            return "R$ "+f"{Decimal(micros)/1000000:,.2f}".translate(str.maketrans(",.",".,"))
        detail=f"Comprometido: {money(used)} de {money(limit)} ({pct:.1f}%)."
        return result(pct>=90,detail,detail+" Limite de alerta atingido.")
    for key,label,level,fn in (
            ("uncertain","Resultados incertos","alta",uncertain),
            ("webhook","Processamento dos webhooks","alta",webhook),
            ("login","Autenticação suspeita","alta",login),
            ("meta","Qualidade e limites Meta","alta",quality),
            ("capacity","Capacidade operacional","informativa",capacity),
            ("budget","Orçamento mensal","informativa",budget)):
        check(key,label,level,fn,out)


def collect(now=None):
    now=time.time() if now is None else now
    out=[]
    for key,label,level,fn in (
            ("https","HTTPS da aplicação","critica",lambda:health(os.getenv("MENSAGERIA_ALERTS_HEALTH_URL",DEFAULT_URL))),
            ("web_service","Serviço web","critica",lambda:service("conasems-mensageria.service")),
            ("dispatcher","Dispatcher","alta",dispatcher),
            ("timers","Serviços periódicos","alta",schedules),
            ("backup_local","Backup local","critica",lambda:local_backup(now)),
            ("backup_cloud","Backup externo","alta",lambda:remote_backup(now)),
            ("disk_data","Espaço em disco — dados","critica",lambda:disk(get_db_path().parent)),
            ("disk_backup","Espaço em disco — backups","critica",lambda:disk(backup.ROOT))):
        check(key,label,level,fn,out)
    blocked=False
    conn=None
    stage="abertura do banco"
    try:
        conn=readonly_db(get_db_path())
        stage="leitura do catálogo SQLite"
        conn.execute("BEGIN")
        conn.execute("SELECT COUNT(*) FROM sqlite_master").fetchone()
        stage="consulta do bloqueio de recuperação"
        blocked=recovery_hold.active(conn)
        stage="consultas operacionais"
        aggregate(conn,out,now)
        out.append(Observation("database",LABELS["database"],"critica","ok","Consulta ao banco realizada em modo somente leitura."))
    except (OSError,sqlite3.Error,ValueError,KeyError) as exc:
        out.append(Observation("database",LABELS["database"],"critica","problem",database_error(exc)+" Etapa: "+stage+"."))
        keys={o.key for o in out}
        for key,label,level in (("uncertain","Resultados incertos","alta"),("webhook","Processamento dos webhooks","alta"),
                                ("login","Autenticação suspeita","alta"),("meta","Qualidade e limites Meta","alta"),
                                ("capacity","Capacidade operacional","informativa"),("budget","Orçamento mensal","informativa")):
            if key not in keys:
                out.append(Observation(key,LABELS.get(key,label),level,"unknown","Consulta não executada: monitor sem acesso ao banco."))
    finally:
        if conn is not None:
            conn.close()
    unknown=[o.label for o in out if o.state=="unknown"]
    out.append(Observation("monitor_checks",LABELS["monitor_checks"],"alta",
                           "problem" if unknown else "ok",
                           ("Não foi possível concluir: "+"; ".join(unknown)+".") if unknown else
                           "Todas as consultas previstas foram executadas."))
    return out,blocked


def main():
    os.umask(0o077)
    load_dotenv()
    p=argparse.ArgumentParser(description=__doc__)
    sub=p.add_subparsers(dest="cmd",required=True)
    sub.add_parser("verificar",help="Sondagens sem escrita e sem e-mail.")
    sub.add_parser("status",help="Estado persistido e histórico, somente leitura.")
    run=sub.add_parser("executar",help="Atualiza histórico e envia resumo de transições.")
    run.add_argument("--confirmar",action="store_true")
    sub.add_parser("testar-alerta",help="Envia uma mensagem sintética ao destinatário configurado.")
    a=p.parse_args()
    try:
        if a.cmd=="status":
            data=report(STATE)
        elif a.cmd=="verificar" or (a.cmd=="executar" and not a.confirmar):
            observations,blocked=collect()
            data={"modo":"somente_leitura","recuperacao_bloqueada":blocked,
                  "verificacoes":[asdict(o) for o in observations]}
        else:
            if os.getenv("MENSAGERIA_ALERTS_ENABLED","false").strip().lower()!="true":
                print(json.dumps({"estado":"desabilitado"}))
                return 0
            recipient=mailbox(os.getenv("MENSAGERIA_ALERTS_TO","").strip())
            observations,blocked=collect()
            if a.cmd=="testar-alerta":
                if blocked:
                    raise EmailError("bloqueado","Teste SMTP bloqueado na base de recuperação.")
                data=SMTPService().send(recipient,"Conasems Mensageria — teste do monitor",
                       "Teste sintético do monitor operacional. Nenhum incidente real foi criado.")
            else:
                data=cycle(STATE,observations,recipient=recipient,now=int(time.time()),blocked=blocked)
        print(json.dumps(data,ensure_ascii=False,indent=2))
        # systemd assinala erros de notificação (não problemas já reportados).
        return 2 if data.get("estado") in ("pending","uncertain") else 0
    except EmailError as exc:
        print(json.dumps({"erro":exc.code,"incerto":exc.uncertain},ensure_ascii=False),file=sys.stderr)
        return 2
    except Exception as exc:
        print("Falha do monitor: "+type(exc).__name__,file=sys.stderr)
        return 2


if __name__=="__main__":
    raise SystemExit(main())
