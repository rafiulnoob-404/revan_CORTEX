"""On-disk page cache shared by scrape_url (writes) and searchcontent (reads)."""
from __future__ import annotations

import hashlib
import json
import os
import tempfile

FETCH_CACHE_DIR = os.environ.get("FETCH_CACHE_DIR") or os.path.join(
    os.path.expanduser("~"), ".fetch_cache"
)

CONTENT_ID_PATTERN = "^[0-9a-f]{16}$"


def content_id_for(url: str, selector: str | None, locale: str | None) -> str:
    key = json.dumps([url, selector, locale], ensure_ascii=False)
    return hashlib.sha256(key.encode("utf-8")).hexdigest()[:16]


def cache_path(content_id: str) -> str:
    # content_id is schema-validated (16 hex chars): no path traversal.
    return os.path.join(FETCH_CACHE_DIR, f"{content_id}.json")


def write_cache(content_id: str, entry: dict) -> None:
    os.makedirs(FETCH_CACHE_DIR, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=FETCH_CACHE_DIR, suffix=".tmp")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(entry, f, ensure_ascii=False)
    os.replace(tmp, cache_path(content_id))  # atomic


def read_cache(content_id: str) -> dict | None:
    path = cache_path(content_id)
    if not os.path.exists(path):
        return None
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)
