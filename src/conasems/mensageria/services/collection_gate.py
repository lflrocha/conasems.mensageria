"""Bloqueios da campanha consolidada, consultados na transação do chamador."""
from ..exceptions import MensageriaError


def collection_state(conn, collection_id):
    row = conn.execute(
        "SELECT state FROM campaign_collection_control WHERE collection_id=?",
        (collection_id,)
    ).fetchone()
    return row[0] if row else "open"


def assert_collection_open(conn, collection_id):
    if collection_state(conn, collection_id) != "open":
        raise MensageriaError("Campanha consolidada pausada ou encerrada. Operação bloqueada.")


def assert_set_open(conn, campaign_id):
    if not conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='campaign_collection_sets'"
    ).fetchone():
        return
    row = conn.execute(
        "SELECT collection_id FROM campaign_collection_sets WHERE campaign_id=?",
        (campaign_id,)
    ).fetchone()
    if row:
        assert_collection_open(conn, row[0])
