"""Exportações administrativas delimitadas, sem payloads nem segredos."""
import csv
import io
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
from .campaign_timing import BR, parse, display, attach_timing
from .collection_analytics import report, overview_report
from .campaign_pdf import report_ready

MAX_ROWS=100000
MAX_BYTES=32*1024*1024
MAX_COLLECTIONS=200
STATUS={"draft":"Rascunho","ready":"Preparada","scheduled":"Agendada","running":"Em andamento",
        "paused":"Pausada","completed":"Concluída","cancelled":"Cancelada","mixed":"Situações distintas",
        "accepted":"Aceita","sent":"Enviada","delivered":"Entregue","read":"Lida","failed":"Falha",
        "pending":"Pendente","queued":"Na fila","processing":"Processando","uncertain":"Resultado incerto",
        "skipped":"Ignorada","received":"Recebida"}

def bounds(start="",end=""):
    try:
        a=date.fromisoformat(start) if start else None
        b=date.fromisoformat(end) if end else None
        if a and b and a>b:
            raise ValueError
        return (datetime.combine(a,time.min,BR).astimezone(timezone.utc).isoformat() if a else None,
                datetime.combine(b+timedelta(days=1),time.min,BR).astimezone(timezone.utc).isoformat() if b else None)
    except (ValueError,OverflowError,TypeError):
        raise ValueError("Período inválido.")

def collection_arg(value):
    if not value:
        return None
    try:
        n=int(value)
        if not 0<n<2**63: raise ValueError
        return n
    except (ValueError,TypeError):
        raise ValueError("Campanha inválida.")

def date_filter(column,start,end):
    if column not in ("c.started_at", "c.created_at", "COALESCE(m.event_at,m.created_at)"):
        raise ValueError("Campo de data inválido.")
    lower,upper=bounds(start,end)
    clauses=[]; args=[]
    if lower:
        clauses.append(f"julianday({column})>=julianday(?)"); args.append(lower)
    if upper:
        clauses.append(f"julianday({column})<julianday(?)"); args.append(upper)
    return clauses,args

def selected_ids(conn,cid=None,start="",end=""):
    where=[]; args=[]
    if cid is not None:
        where.append("p.id=?"); args.append(cid)
    clauses, dates=date_filter("c.started_at",start,end)
    if clauses:
        where.append("EXISTS (SELECT 1 FROM campaign_collection_sets s JOIN campaigns c ON c.id=s.campaign_id WHERE s.collection_id=p.id AND "+" AND ".join(clauses)+")")
        args+=dates
    return [r[0] for r in conn.execute("SELECT p.id FROM campaign_collections p"+(" WHERE "+" AND ".join(where) if where else "")+" ORDER BY p.id DESC",args)]

def campaign_list(conn,cid=None,start="",end=""):
    ids=set(selected_ids(conn,cid,start,end))
    result=[]
    for x in overview_report(conn)["collections"]:
        if x["id"] in ids:
            attach_timing(conn,x)
            x["pdf_ready"]=report_ready(x)
            result.append(x)
    return result

def safe_cell(v):
    if v is None or v=="—":
        return ""
    if not isinstance(v,str):
        return v
    # Neutralise formula injection, including whitespace/control-prefixed values.
    if v.startswith(("\t","\r","\n")) or v.lstrip(" \t\r\n\v\f\x00\ufeff").startswith(("=","+","-","@")):
        return "'"+v
    return v

def csv_bytes(headers,rows):
    out=io.StringIO(newline="")
    writer=csv.writer(out,delimiter=";",lineterminator="\r\n")
    writer.writerow(headers)
    size=len(out.getvalue().encode("utf-8"))+3
    n=0
    for row in rows:
        n+=1
        if n>MAX_ROWS:
            raise ValueError("Exportação acima de 100.000 registros. Reduza o período ou selecione uma campanha.")
        scratch=io.StringIO(newline="")
        csv.writer(scratch,delimiter=";",lineterminator="\r\n").writerow([safe_cell(v) for v in row])
        line=scratch.getvalue()
        size+=len(line.encode("utf-8"))
        if size>MAX_BYTES:
            raise ValueError("Exportação acima de 32 MB. Reduza o período.")
        out.write(line)
    return out.getvalue().encode("utf-8-sig"),n

def brl(v):
    return f"{Decimal(v)/Decimal(1000000):.6f}".replace(".",",") if v is not None else ""

METRICS=("total","attempted","delivered","read","failed","awaiting","pending","skipped","cancelled","uncertain","delivery_rate","read_rate")
METRIC_LABELS=("Destinatários","Disparos tentados","Entregues (inclui lidas)","Lidas","Falhas","Aguardando confirmação","Pendentes","Ignorados","Cancelados","Incertos","Taxa de entrega","Taxa de leitura")
FINANCE=("committed_micros","apured_micros","confirmed_micros")

def campaign_csv(conn,*,cid=None,start="",end="",sets=False,finance=False):
    ids=selected_ids(conn,cid,start,end)
    if len(ids)>MAX_COLLECTIONS:
        raise ValueError("Selecione até 200 campanhas restringindo o período.")
    headers=["ID campanha","Campanha","Template","Idioma"]
    if sets: headers+=["ID conjunto","Conjunto"]
    headers+=["Situação","Início (Brasília)","Encerramento (Brasília)","Tempo decorrido"]
    if sets: headers+=["Agendamento (Brasília)","Média (msg/s)"]
    headers+=list(METRIC_LABELS)+["Mensagens recebidas (associação temporal)","Contatos que retornaram","Data da consulta (Brasília)"]
    if not sets: headers+=["Contatos distintos"]
    if finance: headers+=["Comprometido (BRL)","Apurado provisório (BRL)","Confirmado (BRL)"]
    def rows():
        for i in ids:
            p=report(conn,i,finance=finance)
            attach_timing(conn,p)
            for s in p["sets"] if sets else [p]:
                t=s.get("timing",{})
                row=[p["id"],p["name"],p["template_name"],p["language"]]
                if sets: row+=[s["id"],s["label"]]
                row+=[STATUS.get(s["status"],s["status"]),t.get("start"),t.get("end"),t.get("elapsed")]
                if sets: row += [t.get("scheduled"),t.get("rate")]
                row += [s["metrics"][k] for k in METRICS]+[s["inbound"],s["respondents"],display(parse(p["snapshot_at"]))]
                if not sets: row+=[p["distinct_contacts"]]
                if finance:
                    f=s["finance"] if sets else p["financial"]
                    row += [brl(f[k]) for k in FINANCE]
                yield row
    return csv_bytes(headers,rows())

def contacts_csv(conn,*,cid=None,start="",end="",consent=""):
    where,args=date_filter("c.created_at",start,end)
    if consent not in ("","0","1"): raise ValueError("Consentimento inválido.")
    if consent: where.append("c.opt_in=?"); args.append(int(consent))
    if cid is not None:
        where.append("EXISTS (SELECT 1 FROM campaign_recipients r JOIN campaign_collection_sets s ON s.campaign_id=r.campaign_id WHERE r.contact_id=c.id AND s.collection_id=?)")
        args.append(cid)
    query="SELECT c.id,c.name,COALESCE(c.phone,c.wa_id) AS phone,c.opt_in,c.created_at FROM contacts c"
    if where: query+=" WHERE "+" AND ".join(where)
    rows=conn.execute(query+" ORDER BY c.id LIMIT ?",args+[MAX_ROWS+1])
    return csv_bytes(["ID contato","Nome","Telefone","Consentimento atual","Cadastro (Brasília)"],
                     ([r["id"],r["name"],str(r["phone"]), "Sim" if r["opt_in"] else "Não",display(parse(r["created_at"]))] for r in rows))

def messages_csv(conn,*,cid=None,start="",end="",direction=""):
    where,args=date_filter("COALESCE(m.event_at,m.created_at)",start,end)
    if direction not in ("","inbound","outbound"): raise ValueError("Direção inválida.")
    if cid is not None:
        if direction=="inbound":
            raise ValueError("Mensagens recebidas não têm vínculo exclusivo com campanha. Remova o filtro de campanha.")
        where.append("m.direction='outbound' AND s.collection_id=?"); args.append(cid)
    elif direction:
        where.append("m.direction=?"); args.append(direction)
    query="""SELECT m.id,m.contact_id,c.name,COALESCE(c.phone,c.wa_id) AS phone,m.direction,
              m.message_type,m.template_name,m.body,m.status,COALESCE(m.event_at,m.created_at) AS stamp,
              p.name AS campaign,s.label
              FROM messages m JOIN contacts c ON c.id=m.contact_id
              LEFT JOIN campaign_recipients r ON r.message_id=m.id AND m.direction='outbound'
              LEFT JOIN campaign_collection_sets s ON s.campaign_id=r.campaign_id
              LEFT JOIN campaign_collections p ON p.id=s.collection_id"""
    if where: query+=" WHERE "+" AND ".join(where)
    rows=conn.execute(query+" ORDER BY m.id LIMIT ?",args+[MAX_ROWS+1])
    return csv_bytes(["ID mensagem","ID contato","Nome","Telefone","Direção","Tipo","Template","Mensagem","Situação","Data (Brasília)","Campanha vinculada","Conjunto vinculado"],
        ([r["id"],r["contact_id"],r["name"],r["phone"],"Recebida" if r["direction"]=="inbound" else "Enviada",
          r["message_type"],r["template_name"],r["body"],STATUS.get(r["status"],r["status"]),display(parse(r["stamp"])),r["campaign"],r["label"]] for r in rows))
