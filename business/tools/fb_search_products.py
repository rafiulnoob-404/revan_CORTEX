"""Compatibility helper; catalog search is registered through csv_read_rows."""
import json
from business import catalog


def fb_search_products(query):
    hits = catalog.search(query, limit=10)
    if not hits:
        row = catalog.get(query)
        hits = [row] if row else []
    if not hits:
        return json.dumps({"matches": [], "message": f"No match for '{query}'."}, ensure_ascii=False)
    return json.dumps({"matches": [catalog.public(r) for r in hits], "total": len(hits)}, ensure_ascii=False)
