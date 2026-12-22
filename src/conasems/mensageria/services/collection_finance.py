"""Orçamento global em micros BRL, separado da distribuição por conjunto."""
from ..exceptions import MensageriaError
from .campaign_collection_creation import collection_for_set
from .money import to_micros, format_brl, MAX_SQLITE_INTEGER
from .identity import now


def overview(conn, collection_id, replacement=None):
    """Snapshot consistente. Compromissos confirmados substituem estimativas."""
    parent = conn.execute("SELECT id FROM campaign_collections WHERE id=?",
                          (collection_id,)).fetchone()
    if not parent:
        raise MensageriaError("Campanha consolidada inexistente.")
    budget = conn.execute("""
        SELECT * FROM financial_collection_budgets WHERE collection_id=? AND currency='BRL'
    """, (collection_id,)).fetchone()
    rows = conn.execute("""
        SELECT s.campaign_id,s.label,b.limit_micros,
            COALESCE((SELECT SUM(CASE WHEN l.status='confirmed' THEN l.confirmed_micros
                            ELSE l.estimated_micros END)
                      FROM financial_ledger l WHERE l.campaign_id=s.campaign_id
                      AND l.currency='BRL'
                      AND l.status IN ('reserved','estimated','confirmed','uncertain')),0) AS committed
        FROM campaign_collection_sets s
        LEFT JOIN financial_campaign_budgets b ON b.campaign_id=s.campaign_id AND b.currency='BRL'
        WHERE s.collection_id=? ORDER BY s.campaign_id
    """, (collection_id,)).fetchall()
    children=[]
    for row in rows:
        item=dict(row)
        if replacement and item["campaign_id"] == replacement[0]:
            item["limit_micros"]=replacement[1]
        item["allocated_effective"]=max(item["limit_micros"] or 0,item["committed"])
        item["limit_br"]=format_brl(item["limit_micros"]) if item["limit_micros"] is not None else None
        item["committed_br"]=format_brl(item["committed"])
        children.append(item)
    allocated=sum(item["limit_micros"] or 0 for item in children)
    committed=sum(item["committed"] for item in children)
    effective=sum(item["allocated_effective"] for item in children)
    limit=budget["limit_micros"] if budget else None
    return {
        "collection_id":collection_id,"budget":dict(budget) if budget else None,
        "limit_micros":limit,"allocated_micros":allocated,"committed_micros":committed,
        "effective_micros":effective,
        "available_micros":limit-committed if limit is not None else None,
        "undistributed_micros":limit-effective if limit is not None else None,
        "limit":format_brl(limit) if limit is not None else None,
        "allocated":format_brl(allocated),"committed":format_brl(committed),
        "available":format_brl(limit-committed) if limit is not None else None,
        "undistributed":format_brl(limit-effective) if limit is not None else None,
        "overallocated":limit is not None and effective>limit,
        "sets":children
    }


def collection_overview_for_set(conn, campaign_id):
    parent=collection_for_set(conn,campaign_id)
    return overview(conn,parent["id"]) if parent else None


def assert_allocation(conn,campaign_id,limit_micros):
    parent=collection_for_set(conn,campaign_id)
    if not parent:
        return
    state=overview(conn,parent["id"],replacement=(campaign_id,limit_micros))
    if state["limit_micros"] is None:
        raise MensageriaError("Autorize primeiro o orçamento global da campanha.")
    if state["effective_micros"] > state["limit_micros"]:
        raise MensageriaError("A distribuição ultrapassa o orçamento global da campanha.")


def assert_global_balance(conn,campaign_id,amount):
    """amount=0 verifica reserva já registrada; chamada dentro da transação do envio."""
    state=collection_overview_for_set(conn,campaign_id)
    if state is None:
        return
    if state["limit_micros"] is None:
        raise MensageriaError("Orçamento global da campanha não autorizado.")
    if state["overallocated"]:
        raise MensageriaError("Distribuição dos conjuntos excede o orçamento global.")
    if amount > state["available_micros"]:
        raise MensageriaError("Saldo global da campanha insuficiente.")


def set_budget_in_transaction(conn,collection_id,limit,operator,reason):
    from .finance import FinanceService
    FinanceService.validate_operator(operator,reason)
    if not conn.in_transaction:
        raise MensageriaError("Autorização global exige transação ativa.")
    if not isinstance(limit,int) or not 0 <= limit <= MAX_SQLITE_INTEGER:
        raise MensageriaError("Valor monetário inválido.")
    state=overview(conn,collection_id)
    if limit < state["effective_micros"]:
        raise MensageriaError("Orçamento global inferior aos valores distribuídos ou comprometidos.")
    previous=state["budget"]
    stamp=now()
    conn.execute("""
        INSERT INTO financial_collection_budgets(collection_id,currency,limit_micros,approved_by,reason,created_at,updated_at)
        VALUES(?,'BRL',?,?,?,?,?)
        ON CONFLICT(collection_id) DO UPDATE SET limit_micros=excluded.limit_micros,
            approved_by=excluded.approved_by,reason=excluded.reason,updated_at=excluded.updated_at
    """,(collection_id,limit,operator,reason,stamp,stamp))
    new=overview(conn,collection_id)
    FinanceService.audit(conn,"set_budget","collection_budget",collection_id,
                         previous,new["budget"],operator,reason)
    return new


def set_budget(conn,collection_id,amount,operator,reason):
    limit=to_micros(amount)
    if conn.in_transaction:
        raise MensageriaError("Transação já iniciada.")
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("BEGIN IMMEDIATE")
    try:
        result=set_budget_in_transaction(conn,collection_id,limit,operator,reason)
        conn.commit()
        return result
    except BaseException:
        conn.rollback()
        raise
