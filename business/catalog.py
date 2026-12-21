"""Product catalog: business/data/products/products.csv (+ images/<code>.jpg), read ROW BY ROW.

CSV columns: code, name, price, stock, category, description, image
  code   the product code (the number on the barcode); the key everywhere: search, orders, product pictures
  image  optional: a file name inside products/images/ or an http(s) URL. A file named after the code
         (images/<code>.jpg|jpeg|png|webp) always wins.
Every reader below streams the file one row at a time; nothing loads the whole catalog unless it has to rewrite it.
"""
import csv
import io
import os
import re
from pathlib import Path

from business.tools.fb_common import IMAGES_DIR, PRODUCTS_PATH, atomic_write

FIELDS = ["code", "name", "price", "stock", "category", "description", "image"]
IMAGE_EXT = (".jpg", ".jpeg", ".png", ".webp")
MAX_PAGE = 25


def iter_rows(path: str = PRODUCTS_PATH):
    """Yields (row_number, row_dict), one CSV row at a time. Row 1 is the first data row (the header is not counted)."""
    with open(path, newline="", encoding="utf-8-sig") as f:
        for n, row in enumerate(csv.DictReader(f), 1):
            yield n, {k: (v or "").strip() for k, v in row.items() if k}


def read_rows(path: str = PRODUCTS_PATH, start: int = 1, count: int = 10) -> dict:
    """One page of rows: {"columns", "rows": [{"row": n, ...}], "next_row": n | None, "total": N}. Streamed."""
    start, count = max(1, int(start or 1)), max(1, min(int(count or 10), MAX_PAGE))
    rows, total = [], 0
    with open(path, newline="", encoding="utf-8-sig") as f:
        rd = csv.DictReader(f)
        cols = [c for c in (rd.fieldnames or []) if c]
        for n, row in enumerate(rd, 1):
            total = n
            if start <= n < start + count:
                rows.append({"row": n, **{k: (v or "").strip() for k, v in row.items() if k}})
    nxt = start + count if start + count <= total else None
    return {"columns": cols, "rows": rows, "next_row": nxt, "total": total}


def norm(code) -> str:
    """Comparable form of a product code: case, dashes, spaces and leading zeros of pure numbers do not matter."""
    s = re.sub(r"[^0-9a-z]", "", str(code or "").lower())
    return s.lstrip("0") if s.isdigit() else s


def get(code):
    """The catalog row of a product code, or None (streams until the first match)."""
    want = norm(code)
    if not want:
        return None
    for _, row in iter_rows():
        if norm(row.get("code")) == want:
            return row
    return None


def find_in_text(text: str) -> list:
    """Catalog rows whose code appears inside free text (OCR output, a caption). Codes shorter than 3 characters are skipped."""
    flat = re.sub(r"[^0-9a-z]", "", str(text or "").lower())
    found = []
    for _, row in iter_rows():
        c = re.sub(r"[^0-9a-z]", "", row.get("code", "").lower())
        if len(c) >= 3 and c in flat:
            found.append(row)
    return found


def search(query: str, limit: int = 10) -> list:
    """Rows matching a phrase anywhere in the row; when none does, rows matching at least half of the words, best first."""
    q = " ".join(str(query or "").lower().split())
    hits = []
    for _, row in iter_rows():
        if q in " ".join(row.values()).lower():
            hits.append(row)
            if len(hits) >= limit:
                return hits
    if hits or not q:
        return hits
    words = [w for w in re.findall(r"\w+", q) if len(w) > 1]
    scored = []
    for _, row in iter_rows():
        blob = " ".join(row.values()).lower()
        n = sum(w in blob for w in words)
        if words and n > 0 and n >= (len(words) + 1) // 2:
            scored.append((n, row))
    scored.sort(key=lambda x: -x[0])
    return [r for _, r in scored[:limit]]


def image_path(code) -> str | None:
    """The picture file for a product code from products/images/: <code>.<ext> first, then <code>_*.<ext> / <code>-*.<ext>."""
    want = norm(code)
    if not want or not os.path.isdir(IMAGES_DIR):
        return None
    files = sorted(f for f in os.listdir(IMAGES_DIR) if f.lower().endswith(IMAGE_EXT))
    for f in files:
        if norm(Path(f).stem) == want:
            return os.path.join(IMAGES_DIR, f)
    for f in files:
        stem = Path(f).stem
        m = re.match(r"^(.*?)[_-]\d+$", stem)
        if m and norm(m.group(1)) == want:
            return os.path.join(IMAGES_DIR, f)
    return None


def image_source(row: dict):
    """('file', path) from the images folder, else ('file', path) for a file named in the image column,
    else ('url', url) for an http(s) address in it, else None."""
    p = image_path(row.get("code"))
    if p:
        return "file", p
    img = (row.get("image") or "").strip()
    if img.lower().startswith(("http://", "https://")):
        return "url", img
    if img:
        cand = os.path.join(IMAGES_DIR, os.path.basename(img))
        if os.path.isfile(cand):
            return "file", cand
    return None


def has_image(row: dict) -> bool:
    return image_source(row) is not None


def public(row: dict) -> dict:
    """What the model sees of a product."""
    return {"code": row["code"], "name": row["name"], "price": row["price"], "stock": row["stock"],
            "category": row.get("category", ""), "description": row.get("description", ""), "has_image": has_image(row)}


def add_stock(deltas: dict) -> None:
    """Applies {code: +/-quantity} to the stock column, rewriting products.csv row by row (atomic)."""
    wanted = {norm(k): v for k, v in deltas.items()}
    out = io.StringIO()
    with open(PRODUCTS_PATH, newline="", encoding="utf-8-sig") as f:
        rd = csv.DictReader(f)
        fields = [c for c in rd.fieldnames if c]
        w = csv.DictWriter(out, fieldnames=fields, lineterminator="\n")
        w.writeheader()
        for row in rd:
            d = wanted.get(norm(row.get("code")))
            if d:
                row["stock"] = str(max(0, int((row.get("stock") or "0").strip() or 0) + d))
            w.writerow({k: row.get(k, "") for k in fields})
    atomic_write(PRODUCTS_PATH, out.getvalue())
