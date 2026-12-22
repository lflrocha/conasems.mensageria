"""Informações de execução; não modifica registros nem controla disparos."""
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

BR = ZoneInfo("America/Sao_Paulo")
TERMINAL = {"completed", "cancelled"}

def parse(value):
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return dt if dt.tzinfo is not None else None
    except (ValueError, TypeError):
        return None

def display(dt):
    return dt.astimezone(BR).strftime("%d/%m/%Y %H:%M:%S") if dt else "—"

def duration(value):
    if value is None:
        return "—"
    hours, remainder = divmod(int(value), 3600)
    minutes, seconds = divmod(remainder, 60)
    return f"{hours}h {minutes:02d}min {seconds:02d}s" if hours else f"{minutes}min {seconds:02d}s"

def timing(row, now):
    scheduled, start, end = map(parse, (row["scheduled_at"], row["started_at"], row["finished_at"]))
    terminal = row["status"] in TERMINAL
    if not terminal:
        end = None
    until = end if terminal else now
    elapsed = (until-start).total_seconds() if start and until and until >= start else None
    n = row["attempted"]
    rate = f"{n/elapsed:.2f}".replace(".", ",") if elapsed and n else "—"
    return dict(scheduled=display(scheduled), start=display(start), end=display(end),
                elapsed=duration(elapsed), elapsed_seconds=elapsed, rate=rate,
                ongoing=bool(start and not terminal), attempted=n)

def attach_timing(conn, data, now=None):
    """Acrescenta o período sem alterar a transação do chamador."""
    now = now or datetime.now(timezone.utc)
    rows = conn.execute("""
        SELECT c.id,c.status,c.scheduled_at,c.started_at,c.finished_at,
               COUNT(CASE WHEN r.attempts>0 OR r.message_id IS NOT NULL THEN 1 END) AS attempted
        FROM campaign_collection_sets s JOIN campaigns c ON c.id=s.campaign_id
        LEFT JOIN campaign_recipients r ON r.campaign_id=c.id
        WHERE s.collection_id=? GROUP BY c.id
    """, (data["id"],)).fetchall()
    by_id = {r["id"]: r for r in rows}
    for member in data["sets"]:
        row = by_id.get(member["id"])
        if row is not None:
            member["timing"] = timing(row, now)
    starts = [parse(r["started_at"]) for r in rows if parse(r["started_at"])]
    started_rows = [r for r in rows if parse(r["started_at"])]
    complete = bool(rows) and all(r["status"] in TERMINAL for r in rows)
    ends = [parse(r["finished_at"]) for r in started_rows]
    start = min(starts) if starts else None
    end = max(ends) if complete and ends and all(ends) else None
    until = end if complete else now
    elapsed = (until-start).total_seconds() if start and until and until >= start else None
    data["timing"] = dict(start=display(start),end=display(end),elapsed=duration(elapsed),
                          ongoing=bool(start and not complete))
    return data
