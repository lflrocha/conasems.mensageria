"""Read-only aggregation for the administrative overviews."""
from .campaign_collections import summarize
from .money import format_brl


def dashboard_campaigns(conn):
    # Same status and recipient semantics as the main campaigns page.
    parents = summarize(conn, finance=False)
    return {
        "active": sum(c["status"] in ("scheduled", "running") for c in parents),
        "recent": parents[:10],
    }


def consolidate_apuration(conn, groups):
    """Pool integer counts and micros without changing the original report."""
    associations = {
        r["campaign_id"]: (r["collection_id"], r["name"])
        for r in conn.execute("""
            SELECT s.campaign_id, c.id AS collection_id, c.name
            FROM campaign_collection_sets s
            JOIN campaign_collections c ON c.id=s.collection_id
        """)
    }
    totals = {}
    fields = ("records", "billable", "free", "unresolved",
              "committed_micros", "confirmed_micros", "apured_micros")
    for row in groups:
        cid = row["campaign_id"]
        parent = associations.get(cid)
        key = ("collection", parent[0], row["category"]) if parent else (
            "legacy", cid, row["category"])
        item = totals.setdefault(key, {
            "collection_id": parent[0] if parent else None,
            "campaign_id": None if parent else cid,
            "campaign_name": parent[1] if parent else (row["campaign_name"] or f"Registro #{cid}"),
            "category": row["category"],
            "set_ids": set(),
            **dict.fromkeys(fields, 0),
        })
        item["set_ids"].add(cid)
        for field in fields:
            item[field] += row[field]
    for item in totals.values():
        item["sets_count"] = len(item.pop("set_ids"))
        for field in ("committed", "confirmed", "apured"):
            item[field] = format_brl(item[field + "_micros"])
    return sorted(totals.values(), key=lambda item: (
        item["collection_id"] is None, item["campaign_name"].casefold(),
        item["category"], item["collection_id"] or item["campaign_id"]))
