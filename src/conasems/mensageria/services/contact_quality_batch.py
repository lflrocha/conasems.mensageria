"""Exportação para saneamento e aplicação atômica de correções validadas."""
import csv
import hashlib
import io
import json
import re
from datetime import datetime
from zoneinfo import ZoneInfo
from collections import Counter, defaultdict
from ..storage import get_connection
from ..exceptions import MensageriaError
from .contact_delivery import STATUS_SQL, STATUS_LABELS, refresh_contact
from .contact_corrections import apply_in_transaction
from .contacts import ContactService
from .identity import brazilian_candidates
from .admin_contacts import AdminContactService

MAX_ROWS=10000
MAX_BYTES=8*1024*1024
FIELDS=("id_contato","nome","telefone_atual","status","entregues","falhas",
        "falhas_entrega","falhas_consecutivas","ultima_falha","motivo_bloqueio",
        "referencia","acao","novo_telefone","justificativa")
ACTIONS={"CORRIGIR_TELEFONE":"replace_phone","NUMERO_VALIDADO":"reactivate",
         "BLOQUEAR":"block"}
FILTERS={"todos":"Todos os problemas atuais","uma":"Uma falha consecutiva",
         "duas":"Duas falhas consecutivas","erro":"Bloqueados por erro",
         "manual":"Bloqueados manualmente"}
BASE="""FROM contacts c JOIN contact_delivery_health h ON h.contact_id=c.id
    WHERE (h.consecutive_failures>0 OR h.block_kind IS NOT NULL)
    AND NOT (c.opt_in=0 AND c.opt_out_at IS NOT NULL)
    AND NOT EXISTS (SELECT 1 FROM contact_delivery_actions a WHERE a.contact_id=c.id
                    AND a.action='replace_phone')"""
SELECT="""SELECT c.id,c.name,c.phone,c.wa_id,c.opt_in,c.opt_out_at,
    h.delivered,h.failed,h.delivery_failures,h.consecutive_failures,h.last_failure_at,
    h.last_delivery_at,h.block_kind,h.block_reason,h.blocked_at,
    (SELECT COALESCE(MAX(a.id),0) FROM contact_delivery_actions a WHERE a.contact_id=c.id) AS last_action,
    """+STATUS_SQL+" AS operational_status "

def safe_cell(value):
    value="" if value is None else str(value)
    if value.lstrip().startswith(("=","+","-","@")) or value.startswith(("\t","\r")):
        return "'"+value
    return value

def csv_bytes(headers, rows):
    out=io.StringIO(newline="")
    writer=csv.writer(out,delimiter=";",lineterminator="\r\n")
    writer.writerow(headers)
    for row in rows:
        writer.writerow([safe_cell(v) for v in row])
    return out.getvalue().encode("utf-8-sig")

def reference(row):
    keys=("id","name","phone","wa_id","opt_in","opt_out_at","delivered","failed",
          "delivery_failures","consecutive_failures","last_failure_at","last_delivery_at",
          "block_kind","block_reason","blocked_at","last_action")
    return hashlib.sha256(json.dumps([row[k] for k in keys],ensure_ascii=False,
                                      separators=(",",":")).encode()).hexdigest()

def list_problems(filter_key="todos", limit=MAX_ROWS+1, offset=0):
    extra={"todos":"","uma":"AND h.block_kind IS NULL AND h.consecutive_failures=1",
           "duas":"AND h.block_kind IS NULL AND h.consecutive_failures=2",
           "erro":"AND h.block_kind='error'","manual":"AND h.block_kind='manual'"}
    if filter_key not in extra:
        raise MensageriaError("Filtro inválido.")
    conn=get_connection()
    try:
        rows=conn.execute(SELECT+BASE+" "+extra[filter_key]+" ORDER BY c.id LIMIT ? OFFSET ?",(limit,offset)).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()

def counts():
    conn=get_connection()
    try:
        return dict(conn.execute("""SELECT COUNT(*) AS todos,
            COUNT(CASE WHEN h.block_kind IS NULL AND h.consecutive_failures=1 THEN 1 END) AS uma,
            COUNT(CASE WHEN h.block_kind IS NULL AND h.consecutive_failures=2 THEN 1 END) AS duas,
            COUNT(CASE WHEN h.block_kind='error' THEN 1 END) AS erro,
            COUNT(CASE WHEN h.block_kind='manual' THEN 1 END) AS manual """+BASE).fetchone())
    finally:
        conn.close()

def local_date(value):
    if not value:
        return ""
    try:
        dt=datetime.fromisoformat(value)
        return dt.astimezone(ZoneInfo("America/Sao_Paulo")).strftime("%d/%m/%Y %H:%M:%S") if dt.tzinfo else value
    except ValueError:
        return value

def export_csv(filter_key="todos", batch=1):
    if not isinstance(batch,int) or not 1<=batch<=100000:
        raise MensageriaError("Lote inválido.")
    rows=list_problems(filter_key,MAX_ROWS,(batch-1)*MAX_ROWS)
    return csv_bytes(FIELDS,((r["id"],r["name"],r["phone"] or r["wa_id"],
        STATUS_LABELS[r["operational_status"]],r["delivered"],r["failed"],
        r["delivery_failures"],r["consecutive_failures"],local_date(r["last_failure_at"]),
        r["block_reason"],reference(r),"","","") for r in rows))

def read_csv(data):
    if not data or len(data)>MAX_BYTES:
        raise MensageriaError("Arquivo vazio ou superior a 8 MB.")
    try:
        reader=csv.DictReader(io.StringIO(data.decode("utf-8-sig"),newline=""),delimiter=";",strict=True)
        headers=reader.fieldnames or []
        if len(headers)!=len(set(headers)) or not set(FIELDS).issubset(headers):
            raise MensageriaError("Use o CSV exportado pelo sistema, com separador ponto e vírgula e codificação UTF-8.")
        rows=[]
        ignored=0
        for i,row in enumerate(reader,2):
            if i>MAX_ROWS+1:
                raise MensageriaError("O arquivo deve conter até 10.000 registros.")
            if None in row or any(row[k] is None for k in FIELDS):
                raise MensageriaError(f"Linha {i}: número de colunas inválido.")
            action=row["acao"].strip().upper()
            if not action or action=="SEM_ALTERACAO":
                ignored+=1
                continue
            rows.append({"line":i,"id":row["id_contato"].strip(),"old_phone":row["telefone_atual"].strip().removeprefix("'"),
                "reference":row["referencia"].strip(),"action":action,
                "phone":row["novo_telefone"].strip().removeprefix("'"),"reason":row["justificativa"].strip()})
        return rows,ignored
    except (UnicodeError,csv.Error) as exc:
        raise MensageriaError("CSV inválido: utilize UTF-8 e ponto e vírgula.") from exc

def _perform(conn,row,actor):
    if row["action"] not in ACTIONS:
        raise MensageriaError("Ação desconhecida. Utilize os valores indicados na página.")
    try:
        if not re.fullmatch(r"[0-9]{1,18}",row["id"]):
            raise ValueError()
        contact_id=int(row["id"])
        if contact_id<=0:
            raise ValueError()
    except (ValueError,TypeError):
        raise MensageriaError("ID de contato inválido.")
    current=conn.execute(SELECT+BASE+" AND c.id=?",(contact_id,)).fetchone()
    if not current:
        raise MensageriaError("Contato não está mais na lista de problemas, foi substituído ou possui opt-out.")
    refresh_contact(conn,contact_id)
    current=conn.execute(SELECT+BASE+" AND c.id=?",(contact_id,)).fetchone()
    if not current or row["reference"]!=reference(current) or row["old_phone"]!=(current["phone"] or current["wa_id"]):
        raise MensageriaError("Dados mudaram desde a exportação. Exporte novamente.")
    if row["action"]!="CORRIGIR_TELEFONE" and row["phone"]:
        raise MensageriaError("Preencha novo_telefone somente quando a ação for CORRIGIR_TELEFONE.")
    return apply_in_transaction(conn,contact_id,ACTIONS[row["action"]],row["reason"],actor,
        reason_code="wrong_number",phone=row["phone"],expected=current["block_kind"] or "",batch=True)

def id_key(value):
    return str(int(value)) if re.fullmatch(r"[0-9]{1,18}",value) else value

def preview(data,actor):
    rows,ignored=read_csv(data)
    ids=Counter(id_key(r["id"]) for r in rows)
    numbers=defaultdict(set)
    for r in rows:
        if r["action"]=="CORRIGIR_TELEFONE":
            try:
                for phone in brazilian_candidates(ContactService.normalize_phone(r["phone"])):
                    numbers[phone].add(r["line"])
            except MensageriaError:
                pass
    duplicates=set().union(*(lines for lines in numbers.values() if len(lines)>1))
    errors=[]
    valid=[]
    conn=get_connection()
    try:
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("BEGIN IMMEDIATE")
        for r in rows:
            conn.execute("SAVEPOINT review_row")
            try:
                key=id_key(r["id"])
                if ids[key]>1:
                    raise MensageriaError("Contato repetido no arquivo.")
                if r["line"] in duplicates:
                    raise MensageriaError("Novo número repetido no arquivo.")
                _perform(conn,r,actor)
                valid.append(r)
            except MensageriaError as exc:
                conn.execute("ROLLBACK TO review_row")
                errors.append({"line":r["line"],"id":r["id"],"error":str(exc)})
            finally:
                conn.execute("RELEASE review_row")
        return {"valid":valid,"errors":errors,"ignored":ignored,
                "counts":dict(Counter(r["action"] for r in valid))}
    finally:
        conn.rollback()
        conn.close()

def confirm(rows,actor):
    if not rows or len(rows)>MAX_ROWS:
        raise MensageriaError("Nenhuma correção válida para aplicar.")
    conn=get_connection()
    try:
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("BEGIN IMMEDIATE")
        tally=Counter()
        for r in rows:
            try:
                _perform(conn,r,actor)
            except MensageriaError as exc:
                raise MensageriaError(f"Linha {r['line']}: {exc} Nenhuma correção do lote foi aplicada.") from exc
            tally[r["action"]]+=1
        AdminContactService._audit(conn,actor,"contact.delivery.batch",{"counts":dict(tally)})
        conn.commit()
        return dict(tally)
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()

def errors_csv(errors):
    return csv_bytes(("linha","id_contato","impedimento"),
                     ((r["line"],r["id"],r["error"]) for r in errors))
