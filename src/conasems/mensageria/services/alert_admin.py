"""Consulta administrativa somente de leitura do estado independente do monitor."""
from datetime import datetime, timezone
import math
from pathlib import Path
import re
import sqlite3
import time

from .operational_alerts import state_connection
from .alert_catalog import GROUPS, LABELS, SCHEDULES

STATE = Path("/var/lib/conasems-mensageria-monitor/monitor.sqlite")
FRESH_SECONDS = 15 * 60
PAGE_SIZE = 50
LEVELS = {"critica": "Crítica", "alta": "Alta", "informativa": "Informativa"}
TRANSITIONS = {"aberto": "Aberto", "restabelecido": "Restabelecido"}
NOTIFICATIONS = {
    "pending": "Pendente", "sending": "Em envio",
    "accepted": "Aceito pelo servidor de e-mail", "uncertain": "Envio do e-mail não confirmado",
}
ERRORS = {
    "configuracao": "Configuração", "credencial": "Credencial", "desabilitado": "Desabilitado",
    "tls": "TLS", "autenticacao": "Autenticação", "conexao": "Conexão",
    "recusado": "Recusado", "incerto": "Aceitação do e-mail não confirmada",
    "interrompido": "Envio interrompido", "inesperado": "Falha inesperada",
}
INCIDENT_STATUS = {"aberto": "Aberto", "resolvido": "Resolvido", "incompleto": "Histórico incompleto"}
FILTERS = {"severity": LEVELS, "status": INCIDENT_STATUS, "notification": NOTIFICATIONS}


def filters(args):
    result = {key: args.get(key, "") for key in FILTERS}
    if any(value and value not in FILTERS[key] for key, value in result.items()):
        raise ValueError("Filtro inválido.")
    raw = str(args.get("page", "1"))
    if not re.fullmatch(r"[0-9]{1,9}", raw) or int(raw) < 1:
        raise ValueError("Página inválida.")
    result["page"] = int(raw)
    return result


def _date(n):
    return datetime.fromtimestamp(n, timezone.utc).isoformat(timespec="seconds")


def _fresh(n, now):
    return -60 <= now - n <= FRESH_SECONDS


def _detail(value):
    value = re.sub(r"(?<![\d.])(\d+)\.(\d+)(?=%| h\b)", r"\1,\2", value)
    return re.sub(r"(?<![\d.,])\d{4,}(?!\d|[.,]\d)",
                  lambda m: format(int(m.group()), ",d").replace(",", "."), value)


STATUS = {
    "ok": ("OK", "positive"),
    "problem": ("Problema", "failed"),
    "unknown": ("Não verificado", ""),
    "ignored": ("Não se aplica", ""),
}


def _check(row, now):
    active = bool(row["active"])
    observed = row["observed"]
    fresh = _fresh(row["checked_at"], now)
    state = observed if observed in STATUS and fresh else "unknown"
    note = ""
    if not fresh:
        note = "Verificação desatualizada; o detalhe abaixo é o último registro."
    elif observed == "ok" and active:
        note = "Consulta normal; aguardando confirmação do restabelecimento no próximo ciclo."
    elif observed == "unknown" and active:
        note = "O incidente anterior permanece aberto."
    elif observed == "problem" and not active:
        note = "Problema detectado; notificação sujeita à confirmação do monitor."
    label, tone = STATUS[state]
    return {
        "key": row["key"], "label": LABELS.get(row["key"],row["label"]),
        "severity": LEVELS.get(row["severity"], "Não classificada"),
        "active": active, "observed": observed, "state": state, "label_state": label, "tone": tone,
        "detail": _detail(row["detail"]), "checked_at": _date(row["checked_at"]),
        "fresh": fresh, "note": note,
    }


def _periodic_rows(check):
    # O texto original é mantido no histórico e nos e-mails. Só desdobrar um
    # registro completo no formato conhecido; nunca inferir OK de dados antigos.
    lines=check["detail"].splitlines()
    options={label:desc for label,desc in SCHEDULES.values()}
    children={}
    status_keys={label:key for key,(label,_) in STATUS.items()}
    for line in lines:
        label, sep, tail=line.partition(": ")
        status, split, detail=tail.partition(" — ")
        if not sep or not split or label not in options or status not in status_keys or label in children:
            return None
        state=status_keys[status] if check["fresh"] else "unknown"
        label_state,tone=STATUS[state]
        children[label]={"label":label,"description":options[label],"state":state,"label_state":label_state,
                         "tone":tone,"detail":detail,
                         "note":"" if check["fresh"] else "Último registro; verificação desatualizada."}
    # A recuperação por e-mail é opcional. Registros históricos ou ciclos
    # com essa funcionalidade desligada não devem perder os cinco detalhes.
    optional={SCHEDULES["password-reset"][0]}
    if set(options)-set(children)-optional:
        return None
    return [children[label] for label in options if label in children]


def _groups(checks):
    by_key={r["key"]:r for r in checks}
    grouped=[]
    for title, rows in GROUPS:
        items=[]
        note=""
        for key,label,desc in rows:
            check=by_key.pop(key,None)
            if check is None:
                continue
            if key=="timers":
                children=_periodic_rows(check)
                if children is not None:
                    items.extend(children)
                    if check["active"] and check["observed"]=="ok" and check["fresh"]:
                        note="As rotinas voltaram a responder; aguardando confirmação do restabelecimento."
                    continue
            items.append({**check,"description":desc})
        if items:
            grouped.append({"title":title,"items":items,"note":note})
    if by_key:
        grouped.append({"title":"Outras verificações","items":[{**r,"description":""} for r in by_key.values()],"note":""})
    return grouped


def _event(row):
    notification = row["notification"]
    label = NOTIFICATIONS.get(notification, "Não reconhecida")
    if notification == "pending" and row["attempts"]:
        label = "Aguardando nova tentativa"
    return {
        "label": LABELS.get(row["key"],row["label"]), "severity": LEVELS.get(row["severity"], "Não classificada"),
        "transition": row["transition"], "transition_label": TRANSITIONS.get(row["transition"], "Não reconhecido"),
        "detail": _detail(row["detail"]), "occurred_at": _date(row["occurred_at"]),
        "notification": notification, "notification_label": label, "attempts": row["attempts"],
        "error": ERRORS.get(row["notification_error"], "Não classificado") if row["notification_error"] else None,
        "next_attempt": _date(row["next_attempt"]) if notification == "pending" and row["attempts"] else None,
    }


# Parear antes de filtrar ou paginar. A sequência de IDs é a ordem em que
# o monitor persistiu as transições; relógios podem sofrer correções.
INCIDENTS_SQL = """
WITH ordered AS (
    SELECT id, key, transition,
           LEAD(id) OVER (PARTITION BY key ORDER BY id) AS next_id,
           LEAD(transition) OVER (PARTITION BY key ORDER BY id) AS next_transition,
           LAG(transition) OVER (PARTITION BY key ORDER BY id) AS previous_transition
    FROM events
), incidents AS (
    SELECT id AS first_id, id AS opening_id,
           CASE WHEN next_transition='restabelecido' THEN next_id END AS closing_id,
           CASE WHEN next_transition='restabelecido' THEN 'resolvido'
                WHEN next_id IS NOT NULL THEN 'incompleto'
                WHEN EXISTS(SELECT 1 FROM checks c WHERE c.key=ordered.key AND c.active=0)
                     THEN 'incompleto'
                ELSE 'aberto' END AS status
    FROM ordered WHERE transition='aberto'
    UNION ALL
    SELECT id, NULL, id, 'incompleto'
    FROM ordered WHERE transition='restabelecido'
    AND (previous_transition IS NULL OR previous_transition<>'aberto')
)
"""
INCIDENTS_FROM = """
FROM incidents i
LEFT JOIN events o ON o.id=i.opening_id
LEFT JOIN events r ON r.id=i.closing_id
"""


def _duration(start, end):
    if start is None or end is None or end < start:
        return None
    seconds = int(end - start)
    days, seconds = divmod(seconds, 86400)
    hours, seconds = divmod(seconds, 3600)
    minutes, seconds = divmod(seconds, 60)
    parts = [f"{n} {unit}" for n, unit in (
        (days, "d"), (hours, "h"), (minutes, "min"), (seconds, "s")
    ) if n]
    return " ".join(parts) or "0 s"


def _incidents(conn, selected, now):
    conditions, params = [], []
    if selected["severity"]:
        conditions.append("COALESCE(o.severity,r.severity)=?")
        params.append(selected["severity"])
    if selected["status"]:
        conditions.append("i.status=?")
        params.append(selected["status"])
    if selected["notification"]:
        conditions.append("(o.notification=? OR r.notification=?)")
        params.extend([selected["notification"]]*2)
    where = " WHERE " + " AND ".join(conditions) if conditions else ""
    total = conn.execute(INCIDENTS_SQL + "SELECT COUNT(*) " + INCIDENTS_FROM + where,
                         params).fetchone()[0]
    pages = max(1, math.ceil(total / PAGE_SIZE))
    page = min(selected["page"], pages)
    offset = (page - 1) * PAGE_SIZE
    rows = conn.execute(INCIDENTS_SQL + "SELECT i.* " + INCIDENTS_FROM + where +
                        " ORDER BY i.first_id DESC LIMIT ? OFFSET ?",
                        (*params, PAGE_SIZE, offset)).fetchall()
    ids = sorted({row[key] for row in rows for key in ("opening_id", "closing_id")
                  if row[key] is not None})
    # As duas consultas participam da mesma transação de leitura. Buscar
    # somente os eventos da página atual, sem IDs de e-mail ou dados privados.
    events = {}
    if ids:
        events = {row["id"]: row for row in conn.execute(
            """SELECT id,key,label,severity,transition,detail,occurred_at,notification,
                      attempts,next_attempt,notification_error FROM events
                WHERE id IN (""" + ",".join("?" for _ in ids) + ")", ids)}
    result = []
    for row in rows:
        opening = events.get(row["opening_id"])
        closing = events.get(row["closing_id"])
        primary = opening if opening is not None else closing
        status = row["status"]
        begin = opening["occurred_at"] if opening is not None else None
        end = (closing["occurred_at"] if closing is not None else
               now if status == "aberto" else None)
        result.append({
            "label": LABELS.get(primary["key"], primary["label"]),
            "severity": LEVELS.get(primary["severity"], "Não classificada"),
            "status": status, "status_label": INCIDENT_STATUS[status],
            "opening": _event(opening) if opening is not None else None,
            "closing": _event(closing) if closing is not None else None,
            "duration": _duration(begin, end),
        })
    return result, {"first": offset+1 if total else 0, "last": offset+len(result),
                    "total": total, "pages": pages, "page": page}


def snapshot(selected, *, path=STATE, now=None):
    now = time.time() if now is None else now
    path = Path(path)
    unavailable = {"state": "unavailable", "checks": [], "incidents": [], "pagination": None,
                   "last_check": None, "counts": None}
    try:
        c = state_connection(path, readonly=True)
    except FileNotFoundError:
        # Uma ausência genuína é diferente de uma falha de permissão ou de
        # uma base inválida. Nunca criar a base pelo processo web.
        return {**unavailable, "state": "uninitialized"}
    except (OSError, ValueError, sqlite3.Error):
        return unavailable
    try:
        c.execute("BEGIN")
        checks = [_check(r, now) for r in c.execute("""SELECT key,label,severity,observed,detail,checked_at,active
                   FROM checks ORDER BY active DESC, CASE severity WHEN 'critica' THEN 0
                   WHEN 'alta' THEN 1 ELSE 2 END, label""")]
        last = c.execute("SELECT MAX(checked_at) FROM checks").fetchone()[0]
        if last is None:
            state = "uninitialized"
        elif not _fresh(last, now):
            state = "stale"
        elif any(not r["fresh"] for r in checks):
            state = "partial"
        else:
            state = "fresh"
        notifications = dict(c.execute("SELECT notification,COUNT(*) FROM events GROUP BY notification"))
        counts = {
            "active": sum(r["active"] for r in checks),
            "normal": sum(r["observed"] == "ok" and not r["active"] and r["fresh"] for r in checks),
            "pending": notifications.get("pending", 0) + notifications.get("sending", 0),
            "uncertain": notifications.get("uncertain", 0),
        }
        incidents, pagination = _incidents(c, selected, now)
        groups=_groups(checks)
        displayed=[item for group in groups for item in group["items"]]
        overview={state:sum(item["state"]==state for item in displayed) for state in STATUS}
        return {
            "state": state, "checks": checks, "incidents": incidents, "groups":groups, "overview":overview,
            "last_check": _date(last) if last is not None else None,
            "counts": counts if last is not None else None,
            "pagination": pagination,
        }
    except (OSError, ValueError, OverflowError, sqlite3.Error):
        return unavailable
    finally:
        c.close()
