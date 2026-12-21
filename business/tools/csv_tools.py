"""Catalog/order browsing and search."""
import csv

from shared.tools.base import ToolError, obj, tool
from business import catalog, orders
from business.tools.fb_common import ORDERS_PATH, PRODUCTS_PATH, is_owner_turn, resolve_customer

TABLES = {"products": PRODUCTS_PATH, "orders": ORDERS_PATH}
HIDDEN_COLS = ("key", "ts", "items_json", "read")


@tool(
    name="csv_read_rows",
    description="Search or page through products and orders.",
    input_schema=obj({
        "table": {"type": "string", "enum": list(TABLES)},
        "start_row": {"type": ["integer", "null"]},
        "count": {"type": ["integer", "null"]},
        "query": {"type": ["string", "null"]},
        "status": {"type": ["string", "null"], "enum": ["new", "confirmed", "shipped", "delivered", "cancelled", None]},
        "psid": {"type": ["string", "null"]},
    }),
    owner_args=("psid",),
)
def csv_read_rows(table, start_row=None, count=None, query=None, status=None, psid=None):
    start = max(1, int(start_row or 1))
    size = max(1, min(int(count or 10), 25))

    if table == "products":
        if query:
            hits = catalog.search(query, limit=100)
            if not hits:
                row = catalog.get(query)
                hits = [row] if row else []
            total = len(hits)
            page = [catalog.public(p) for p in hits[start - 1:start - 1 + size]]
            end = start - 1 + len(page)
            return {"ok": True, "table": table, "query": query, "matches": page,
                    "total": total, "next_row": end + 1 if end < total else None}
        page = catalog.read_rows(TABLES[table], start, size)
        return {"ok": True, "table": table, **page}

    if table != "orders":
        raise ToolError("unknown_table", "table must be products or orders")
    if not is_owner_turn():
        raise ToolError("owner_only", "only the owner can read orders")

    pid = resolve_customer(psid) if psid else None
    try:
        with open(ORDERS_PATH, newline="", encoding="utf-8") as f:
            reader = csv.DictReader(f)
            columns = [c for c in (reader.fieldnames or []) if c not in HIDDEN_COLS]
            rows = list(reader)
    except FileNotFoundError:
        columns, rows = [], []
    if status:
        rows = [r for r in rows if r.get("status") == status]
    if pid:
        rows = [r for r in rows if r.get("psid") == pid]
    total = len(rows)
    page = [{k: v for k, v in row.items() if k not in HIDDEN_COLS}
            for row in rows[start - 1:start - 1 + size]]
    end = start - 1 + len(page)
    return {"ok": True, "table": table, "columns": columns, "rows": page,
            "total": total, "next_row": end + 1 if end < total else None,
            "unread": orders.unread_count()}
