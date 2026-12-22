"""Indicadores de campanha em uma fotografia somente de leitura.

Os cliques da Meta são contextualizados por template e dia UTC, nunca
atribuídos a conjuntos ou campanhas. Respostas são associações temporais.
"""
from datetime import date, datetime, timezone
from collections import Counter, defaultdict
from .campaign_collections import summarize, money

STATES = ("pending","queued","processing","accepted","sent","delivered",
          "read","failed","skipped","cancelled","uncertain")
META_FIELDS = ("sent","delivered","read","clicks","unique_clicks")


def pct(n, d):
    return f"{100*n/d:.1f}%".replace(".", ",") if d else None


def metrics(counts, attempted):
    delivered = counts.get("delivered",0) + counts.get("read",0)
    return dict(total=sum(counts.values()), attempted=attempted, delivered=delivered,
                read=counts.get("read",0), failed=counts.get("failed",0),
                awaiting=counts.get("accepted",0)+counts.get("sent",0),
                pending=sum(counts.get(k,0) for k in ("pending","queued","processing")),
                skipped=counts.get("skipped",0), cancelled=counts.get("cancelled",0),
                uncertain=counts.get("uncertain",0), delivery_rate=pct(delivered,attempted),
                read_rate=pct(counts.get("read",0),delivered))


def overview_report(conn):
    """Totais locais de todas as campanhas consolidadas, sem consultar a Meta."""
    collections=summarize(conn,finance=False)
    attempts={r["collection_id"]:r["n"] for r in conn.execute("""
        SELECT s.collection_id,COUNT(*) AS n
        FROM campaign_collection_sets s JOIN campaign_recipients r ON r.campaign_id=s.campaign_id
        WHERE r.attempts>0 OR r.message_id IS NOT NULL
        GROUP BY s.collection_id
    """)}
    total_counts=Counter()
    for c in collections:
        counts=Counter()
        for s in c["sets"]:
            counts.update(s["counts"])
        c["metrics"]=metrics(counts,attempts.get(c["id"],0))
        total_counts.update(counts)
    return {"collections":collections,
            "totals":metrics(total_counts,sum(c["metrics"]["attempted"] for c in collections))}


def template_context(conn,parent,start,end,waba):
    """Mesmo que só uma campanha use o template, não atribuir cliques."""
    choices=[dict(r) for r in conn.execute("""
        SELECT meta_id,name,language,status FROM templates
        WHERE name=? AND language=? ORDER BY meta_id
    """,(parent["template_name"],parent["language"]))]
    result=[]
    for t in choices:
        rows=[dict(r) for r in conn.execute("""
            SELECT day,sent,delivered,read,clicks,unique_clicks,fetched_at
            FROM template_analytics_daily
            WHERE waba_id=? AND template_id=? AND day BETWEEN ? AND ?
            ORDER BY day
        """,(waba,t["meta_id"],start,end))] if waba else []
        totals={}
        partial=[]
        for key in META_FIELDS:
            valid=[r[key] for r in rows if r[key] is not None]
            totals[key]=sum(valid) if valid else None
            if len(valid)!=len(rows):
                partial.append(key)
        sync=conn.execute("""SELECT checked_at,state,detail FROM template_analytics_sync
            WHERE waba_id=? AND template_id=?""",(waba,t["meta_id"])).fetchone() if waba else None
        result.append(dict(t, rows=rows, totals=totals, partial=partial,
                           days=len(rows), sync=dict(sync) if sync else None))
    return dict(start=start,end=end,templates=result,waba_configured=bool(waba))


def finance_summary(conn, sets):
    # Use precisely the existing financial apuration rules, with the same
    # read transaction and no changes to budgets or ledger.
    from .financial_apuration import summarize as apuration
    fields=("committed_micros","apured_micros","confirmed_micros")
    totals={k:0 for k in fields}
    totals.update(records=0,unresolved=0,billable=0,free=0)
    for member in sets:
        report=apuration(conn,campaign_id=member["id"])
        data={k:sum(g[k] for g in report["groups"]) for k in fields}
        data.update(records=report["records"],unresolved=report["unresolved"],
                    billable=report["counts"].get("billable",0),
                    free=report["counts"].get("free",0))
        for k,v in data.items():
            totals[k]+=v
        member["finance"]=dict(data,**{k[:-7]:money(data[k]) for k in fields})
    return dict(totals,**{k[:-7]:money(totals[k]) for k in fields})


def report(conn,collection_id,*,finance=False,waba=None,start=None,end=None):
    """Caller supplies a single SQLite read transaction; no Meta API calls."""
    parents=summarize(conn,collection_id,finance=False)
    if not parents:
        return None
    parent=parents[0]
    parent["snapshot_at"]=datetime.now(timezone.utc).isoformat()
    sets=parent["sets"]
    by_id={s["id"]:s for s in sets}
    attempts={r["campaign_id"]:r["n"] for r in conn.execute("""
        SELECT r.campaign_id,COUNT(*) AS n
        FROM campaign_collection_sets s JOIN campaign_recipients r ON r.campaign_id=s.campaign_id
        WHERE s.collection_id=? AND (r.attempts>0 OR r.message_id IS NOT NULL)
        GROUP BY r.campaign_id
    """,(collection_id,))}
    all_counts=Counter()
    for s in sets:
        all_counts.update(s["counts"])
        s["metrics"]=metrics(s["counts"],attempts.get(s["id"],0))
        s["inbound"]=0
        s["respondents"]=0
    parent["metrics"]=metrics(all_counts,sum(attempts.values()))
    parent["counts"]=dict(all_counts)

    span=conn.execute("""
        SELECT MIN(julianday(o.created_at)),MAX(julianday(o.created_at)),
               MIN(date(o.created_at)) AS first_day,MAX(date(o.created_at)) AS last_day
        FROM campaign_collection_sets s JOIN campaign_recipients r ON r.campaign_id=s.campaign_id
        JOIN messages o ON o.id=r.message_id AND o.contact_id=r.contact_id AND o.direction='outbound'
        WHERE s.collection_id=?
    """,(collection_id,)).fetchone()
    parent["first_day"]=span["first_day"]
    parent["last_day"]=span["last_day"]
    # Attribute each inbound at most once inside the collection. If a contact
    # appears in multiple sets, use latest preceding linked outbound. The
    # association remains temporal, not proof of a direct reply.
    rows=conn.execute("""
        WITH candidates AS (
            SELECT m.id AS mid,m.contact_id,r.campaign_id,
                ROW_NUMBER() OVER(PARTITION BY m.id ORDER BY julianday(o.created_at) DESC,o.id DESC) AS rn
            FROM campaign_collection_sets s
            JOIN campaign_recipients r ON r.campaign_id=s.campaign_id
            JOIN messages o ON o.id=r.message_id AND o.direction='outbound' AND o.contact_id=r.contact_id
            JOIN messages m ON m.contact_id=r.contact_id AND m.direction='inbound'
            WHERE s.collection_id=? AND julianday(COALESCE(m.event_at,m.created_at))>=julianday(o.created_at)
        ), matched AS (SELECT * FROM candidates WHERE rn=1)
        SELECT campaign_id,COUNT(*) AS inbound,COUNT(DISTINCT contact_id) AS respondents
        FROM matched GROUP BY campaign_id
        UNION ALL
        SELECT NULL,COUNT(*),COUNT(DISTINCT contact_id) FROM matched
    """,(collection_id,)).fetchall()
    for row in rows:
        target=parent if row["campaign_id"] is None else by_id[row["campaign_id"]]
        target["inbound"]=row["inbound"]
        target["respondents"]=row["respondents"]
    today=datetime.now(timezone.utc).date()
    a=date.fromisoformat(start) if start else date.fromisoformat(parent["first_day"] or today.isoformat())
    b=date.fromisoformat(end) if end else today
    if a>b or b>today:
        raise ValueError("Período de cliques inválido.")
    parent["meta"]=template_context(conn,parent,a.isoformat(),b.isoformat(),waba)
    if finance:
        parent["financial"]=finance_summary(conn,sets)
    return parent
