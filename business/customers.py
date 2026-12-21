"""Per-customer long-term memory: one human-readable Markdown file per customer (business/data/customers/<psid>.md).

The file is keyed by the Meta page-scoped id (PSID). It is meant to be opened and edited by hand, so:
  * every section is a plain list (or a table for orders); unknown sections and hand-written lines survive a rewrite,
  * a fact line looks like   - **Phone:** 01593849679 · customer · 2026-12-08 20:46   (the tags are optional),
  * changing a fact never loses the old one: the change is logged under "Recent Updates".
Writes are atomic (tmp file + rename) and serialized per customer.
"""
import json
import os
import re
import threading
from collections import OrderedDict
from datetime import datetime

from business.tools.fb_common import CUSTOMERS_DIR, atomic_write, load_chat, now_str, valid_psid

SECTIONS = ["Profile", "Contact", "Preferences", "Traits", "Special Terms", "Pending Draft", "Past Orders", "Notes",
            "Recent Updates"]
# names the tools accept -> the section they write
SECTION_KEYS = {"profile": "Profile", "contact": "Contact", "preferences": "Preferences", "traits": "Traits",
                "pending_draft": "Pending Draft", "notes": "Notes"}
SOURCES = ("customer", "owner", "system", "observed")
ORDER_HEAD = "| Order | Date | Items | Total (BDT) | Payment | Status |"
ORDER_SEP = "|---|---|---|---|---|---|"
MAX_UPDATES = 40
MAX_MODEL_CHARS = 6000

_locks: dict = {}
_guard = threading.Lock()
_KEYED = re.compile(r"^-\s+\*\*(?P<k>[^*]+?):\*\*\s*(?P<rest>.*)$")
_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}(?: \d{2}:\d{2})?$")


def _lock(psid) -> threading.RLock:
    with _guard:
        return _locks.setdefault(str(psid), threading.RLock())


def path(psid) -> str:
    if not valid_psid(psid):
        raise ValueError(f"invalid PSID: {psid!r}")
    return os.path.join(CUSTOMERS_DIR, f"{psid}.md")


def exists(psid) -> bool:
    return valid_psid(psid) and os.path.isfile(path(psid))


def read_text(psid) -> str:
    return open(path(psid), encoding="utf-8").read() if exists(psid) else ""


# ---------------------------------------------------------------- parse / render
def parse(text: str) -> dict:
    """Markdown -> {"front": {...}, "sections": OrderedDict(name -> [lines])}. Tolerates hand edits."""
    front: dict = {}
    body = text.replace("\r\n", "\n")
    if body.startswith("---\n"):
        head, _, rest = body[4:].partition("\n---")
        for ln in head.splitlines():
            k, sep, v = ln.partition(":")
            if sep:
                front[k.strip()] = v.strip().strip('"')
        body = rest.lstrip("\n")
    sections: "OrderedDict[str, list]" = OrderedDict()
    cur = None
    for ln in body.splitlines():
        m = re.match(r"^##\s+(.+?)\s*$", ln)
        if m:
            cur = m.group(1)
            sections.setdefault(cur, [])
        elif cur is not None and ln.strip():
            sections[cur].append(ln.rstrip())
    return {"front": front, "sections": sections}


def render(doc: dict) -> str:
    f, secs = doc["front"], doc["sections"]
    for name in SECTIONS:                                   # known sections first, in a fixed order
        secs.setdefault(name, [])
    ordered = [n for n in SECTIONS] + [n for n in secs if n not in SECTIONS]
    head = ["---"] + [f'{k}: "{v}"' if k == "psid" else f"{k}: {v}" for k, v in f.items()] + ["---", ""]
    title = f.get("name") or f"Customer {f.get('psid', '')}"
    out = head + [f"# {title}", ""]
    for name in ordered:
        lines = secs.get(name, [])
        out.append(f"## {name}")
        if name == "Past Orders":
            rows = [l for l in lines if l.startswith("|") and not l.startswith("| Order") and not l.startswith("|---")]
            out += [ORDER_HEAD, ORDER_SEP] + rows
        else:
            out += lines
        out.append("")
    return "\n".join(out).rstrip() + "\n"


def _load(psid) -> dict:
    return parse(read_text(psid)) if exists(psid) else {"front": {"psid": str(psid)}, "sections": OrderedDict()}


def _save(psid, doc) -> None:
    doc["front"]["psid"] = str(psid)
    doc["front"]["last_seen"] = now_str()
    atomic_write(path(psid), render(doc))


# ---------------------------------------------------------------- one line
def split_line(line: str) -> dict:
    """'- **Key:** value · source · date' -> {key, value, source, date}; hand-written lines get value=text, no tags."""
    m = _KEYED.match(line)
    key, rest = (m.group("k").strip(), m.group("rest")) if m else (None, re.sub(r"^-\s+", "", line))
    parts = [p.strip() for p in rest.split(" · ")]
    source = date = None
    if len(parts) >= 3 and _DATE.match(parts[-1]) and parts[-2] in SOURCES:
        date, source, parts = parts[-1], parts[-2], parts[:-2]
    elif len(parts) >= 2 and _DATE.match(parts[-1]):
        date, parts = parts[-1], parts[:-1]
    return {"key": key, "value": " · ".join(parts), "source": source, "date": date}


def make_line(key, value, source) -> str:
    tag = f" · {source} · {now_str()}"
    return f"- **{key}:** {value}{tag}" if key else f"- {value}{tag}"


def _log(doc, writer, text) -> None:
    ups = doc["sections"].setdefault("Recent Updates", [])
    ups.append(f"- {now_str()} · {writer} · {text}")
    del ups[:-MAX_UPDATES]


# ---------------------------------------------------------------- public API
def ensure(psid, name=None, first_contact=None) -> bool:
    """Creates the customer's file on first contact (backfilling first_contact from the chat store); later calls only
    refresh the name. Returns True when the file was created."""
    if not valid_psid(psid):
        raise ValueError(f"invalid PSID: {psid!r}")
    with _lock(psid):
        created = not exists(psid)
        doc = _load(psid)
        f = doc["front"]
        if created:
            chat = load_chat(psid)
            f["first_contact"] = first_contact or chat.get("created_at") or now_str()
            _log(doc, "system", "Customer file created")
        if name and name != f.get("name"):
            old = f.get("name")
            f["name"] = name
            prof = doc["sections"].setdefault("Profile", [])
            _replace_keyed(prof, "Name", name, "system")
            if old:
                _log(doc, "system", f"Name: {old} → {name}")
        _save(psid, doc)
        return created


def _replace_keyed(lines: list, key: str, value: str, source: str):
    """Sets a keyed line; returns the previous value (None when the key was new, same value when unchanged)."""
    for i, ln in enumerate(lines):
        p = split_line(ln)
        if p["key"] and p["key"].lower() == key.lower():
            if p["value"] == value:
                return value
            lines[i] = make_line(key, value, source)
            return p["value"]
    lines.append(make_line(key, value, source))
    return None


def set_fact(psid, section, key, value, source="customer", writer="orion") -> dict:
    """Merge a fact into a section. Keyed facts replace their old value (the change is logged); fact lines without a key
    are appended unless an identical one exists. Returns {"changed": bool, "old": ...}."""
    sec = SECTION_KEYS.get(section, section)
    value = " ".join(str(value or "").split())[:600]
    if not value:
        raise ValueError("empty value")
    with _lock(psid):
        ensure(psid)
        doc = _load(psid)
        lines = doc["sections"].setdefault(sec, [])
        if key:
            old = _replace_keyed(lines, " ".join(str(key).split())[:60], value, source)
            changed = old != value
            if changed:
                _log(doc, writer, f"{sec} · {key}: {old + ' → ' if old else ''}{value}")
        else:
            changed = not any(split_line(l)["value"].lower() == value.lower() for l in lines)
            old = None
            if changed:
                lines.append(make_line(None, value, source))
                _log(doc, writer, f"{sec} · added: {value[:80]}")
        _save(psid, doc)
        return {"changed": changed, "old": old}


def remove_fact(psid, section, key, writer="owner") -> bool:
    sec = SECTION_KEYS.get(section, section)
    with _lock(psid):
        if not exists(psid):
            return False
        doc = _load(psid)
        lines = doc["sections"].get(sec, [])
        keep = [l for l in lines if not ((p := split_line(l))["key"] and p["key"].lower() == key.lower())]
        if len(keep) == len(lines):
            return False
        doc["sections"][sec] = keep
        _log(doc, writer, f"{sec} · {key} removed")
        _save(psid, doc)
        return True


def clear_section(psid, section, writer="orion") -> None:
    sec = SECTION_KEYS.get(section, section)
    with _lock(psid):
        if exists(psid):
            doc = _load(psid)
            if doc["sections"].get(sec):
                doc["sections"][sec] = []
                _log(doc, writer, f"{sec} cleared")
                _save(psid, doc)


# ---------------------------------------------------------------- special terms (owner-granted)
_PCT = re.compile(r"(\d{1,3}(?:\.\d+)?)\s*%")
_UNTIL = re.compile(r"until\s+(\d{4}-\d{2}-\d{2})", re.I)


def set_discount(psid, percent, scope="products", until=None, note=None) -> None:
    """Owner grants a percentage discount. scope: products | delivery | all. Stored as readable lines under Special Terms."""
    pct = float(percent)
    if not 0 < pct <= 100:
        raise ValueError("percent must be between 0 and 100")
    scopes = ("products", "delivery") if scope == "all" else (scope,)
    val = f"{pct:g}%" + (f" until {until}" if until else "") + (f" ({note})" if note else "")
    with _lock(psid):
        ensure(psid)
        doc = _load(psid)
        lines = doc["sections"].setdefault("Special Terms", [])
        for sc in scopes:
            old = _replace_keyed(lines, f"Discount {sc}", val, "owner")
            _log(doc, "owner", f"Special Terms · Discount {sc}: {old + ' → ' if old and old != val else ''}{val}")
        _save(psid, doc)


def revoke_discount(psid, scope="all") -> bool:
    scopes = ("products", "delivery") if scope == "all" else (scope,)
    return any([remove_fact(psid, "Special Terms", f"Discount {sc}") for sc in scopes])


def terms(psid, today=None) -> dict:
    """Active discounts for a customer: {"products": pct, "delivery": pct}. Expired or unreadable lines are ignored."""
    out = {"products": 0.0, "delivery": 0.0}
    if not exists(psid):
        return out
    today = today or datetime.now().strftime("%Y-%m-%d")
    for ln in _load(psid)["sections"].get("Special Terms", []):
        p = split_line(ln)
        m = re.match(r"discount\s+(products|delivery)$", p["key"] or "", re.I)
        pct = _PCT.search(p["value"])
        if not (m and pct):
            continue
        u = _UNTIL.search(p["value"])
        if u and u.group(1) < today:
            continue
        out[m.group(1).lower()] = min(100.0, float(pct.group(1)))
    return out


# ---------------------------------------------------------------- orders table
def upsert_order_row(psid, order: dict) -> None:
    items = ", ".join(f"{i['name']} ×{i['qty']}" for i in order["items"])
    row = (f"| {order['id']} | {order['created'][:16]} | {items} | {order['total']} | "
           f"{order['payment']} | {order['status']} |")
    with _lock(psid):
        ensure(psid)
        doc = _load(psid)
        lines = doc["sections"].setdefault("Past Orders", [])
        for i, ln in enumerate(lines):
            if ln.startswith(f"| {order['id']} |"):
                lines[i] = row
                break
        else:
            lines.append(row)
            _log(doc, "system", f"Order {order['id']} placed: {items} · {order['total']} BDT · {order['payment']}")
        _save(psid, doc)


def order_ids(psid) -> list:
    if not exists(psid):
        return []
    return [re.match(r"^\|\s*([^|\s]+)", l).group(1) for l in _load(psid)["sections"].get("Past Orders", [])
            if l.startswith("|") and not l.startswith("| Order") and not l.startswith("|---")]


def add_update(psid, writer, text) -> None:
    with _lock(psid):
        if exists(psid):
            doc = _load(psid)
            _log(doc, writer, text)
            _save(psid, doc)


# ---------------------------------------------------------------- reading for the model / the owner
def brief(psid) -> str:
    """One line telling the model what the customer's file holds, so it knows when to open it."""
    if not exists(psid):
        return "new customer, no memory file yet"
    doc = _load(psid)
    sec = doc["sections"]
    n_orders = len(order_ids(psid))
    t = terms(psid)
    bits = [f"returning customer ({n_orders} order{'s' if n_orders != 1 else ''})" if n_orders else "known customer, no orders yet"]
    if t["products"] or t["delivery"]:
        bits.append("owner-granted discount on file")
    if sec.get("Pending Draft"):
        bits.append("unfinished order draft")
    contact = [split_line(l)["key"] for l in sec.get("Contact", []) if split_line(l)["key"]]
    if contact:
        bits.append("has " + "/".join(k.lower() for k in contact))
    return ", ".join(bits)


def for_model(psid) -> str:
    """The file as text for the model, capped: the oldest Recent Updates go first."""
    text = read_text(psid)
    if len(text) <= MAX_MODEL_CHARS:
        return text
    doc = parse(text)
    ups = doc["sections"].get("Recent Updates", [])
    while len(render(doc)) > MAX_MODEL_CHARS and len(ups) > 5:
        ups.pop(0)
    return render(doc)[:MAX_MODEL_CHARS]


def contact_of(psid) -> dict:
    out = {"phone": None, "address": None}
    if exists(psid):
        for ln in _load(psid)["sections"].get("Contact", []):
            p = split_line(ln)
            if (p["key"] or "").lower() in out:
                out[p["key"].lower()] = re.sub(r"\s*·\s*⚠.*$", "", p["value"])
    return out


def name_of(psid):
    return _load(psid)["front"].get("name") if exists(psid) else None


def list_all() -> list:
    out = []
    for fn in sorted(os.listdir(CUSTOMERS_DIR)):
        if fn.endswith(".md") and valid_psid(fn[:-3]):
            psid = fn[:-3]
            f = _load(psid)["front"]
            out.append({"psid": psid, "name": f.get("name"), "last_seen": f.get("last_seen"),
                        "phone": contact_of(psid)["phone"]})
    return out


def find(query: str, limit: int = 8) -> list:
    """Customers whose name, phone or PSID contains the query (case-insensitive; phone compared as digits)."""
    q = " ".join(str(query or "").lower().split())
    digits = re.sub(r"\D", "", q)
    seen, out = set(), []
    pool = list_all()
    for fn in os.listdir(os.path.dirname(CUSTOMERS_DIR) + "/chats"):       # customers who chatted but have no file yet
        psid = fn[:-5]
        if fn.endswith(".json") and valid_psid(psid) and psid not in {c["psid"] for c in pool}:
            try:
                pool.append({"psid": psid, "name": json.load(open(os.path.join(os.path.dirname(CUSTOMERS_DIR), "chats", fn),
                                                                  encoding="utf-8")).get("name"), "last_seen": None, "phone": None})
            except Exception:
                pass
    for c in pool:
        hay = f"{c['name'] or ''} {c['psid']}".lower()
        if q and (q in hay or (digits and (digits in c["psid"] or (c["phone"] and digits in re.sub(r"\D", "", c["phone"]))))):
            if c["psid"] not in seen:
                seen.add(c["psid"])
                out.append(c)
    return out[:limit]


def language(psid, default="bn") -> str:
    """Reply language code from the Preferences > Language line: 'en' when it names English, else the default."""
    if exists(psid):
        for ln in _load(psid)["sections"].get("Preferences", []):
            p = split_line(ln)
            if (p["key"] or "").lower() == "language":
                return "en" if "english" in p["value"].lower() else "bn"
    return default
