"""Orders: validation, server-side pricing, stock, receipt, storage and the live feed the admin dashboard polls.

The model never supplies a price: it names product codes and quantities, and this module prices them from
products/products.csv, the customer's owner-granted terms (customers.py) and config/pricing.json. Every order is one row
of orders/orders.csv. Orders are idempotent (the same customer re-confirming the same basket within a few minutes
returns the existing order)."""
import csv
import hashlib
import io
import json
import os
import re
import threading
import time
from decimal import ROUND_HALF_UP, Decimal

from business import catalog, customers
from business.tools.fb_common import (CONFIG_DIR, ORDERS_PATH, PRICING_PATH, RECEIPTS_DIR, atomic_write, now_str,
                                      send_text)

from business.consts import PAYMENTS, STATUSES, ZONES  # noqa: E402,F401  (re-exported)
MAX_QTY = 99
_lock = threading.RLock()


class OrderError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code, self.message = code, message


# ---------------------------------------------------------------- live feed (long-poll, same idea as shared/runner.py)
_events: list = []
_base = 0                       # sequence number of _events[0]
_cond = threading.Condition()
WAIT = 20.0
MAX_EVENTS = 1000


def publish(kind: str, **data) -> dict:
    """Pushes one event (order_new, order_status, alert) to every dashboard that is polling."""
    global _base
    with _cond:
        ev = {"seq": _base + len(_events), "type": kind, "time": now_str(), **data}
        _events.append(ev)
        if len(_events) > MAX_EVENTS:
            drop = len(_events) - MAX_EVENTS
            del _events[:drop]
            _base += drop
        _cond.notify_all()
        return ev


def next_seq() -> int:
    with _cond:
        return _base + len(_events)


def poll(after: int, wait: float = WAIT) -> dict:
    """Events with seq >= after. Waits up to `wait` seconds when there is nothing new yet."""
    with _cond:
        if after >= _base + len(_events):
            _cond.wait(wait)
        batch = [e for e in _events if e["seq"] >= after]
        return {"events": batch, "next": _base + len(_events)}


# ---------------------------------------------------------------- config + catalog
def pricing() -> dict:
    base = {"shop_name": "Shop", "currency": "BDT", "delivery": {"inside_dhaka": 60, "outside_dhaka": 120, "express_dhaka": 150},
            "advance_delivery_discount_pct": 0, "default_language": "bn", "duplicate_window_minutes": 15}
    try:
        base.update(json.load(open(PRICING_PATH, encoding="utf-8")))
    except (OSError, ValueError):
        pass
    return base


def adjust_stock(items: list, sign: int) -> None:
    """sign -1 takes the ordered quantities out of products.csv, +1 puts them back (cancelled order)."""
    catalog.add_stock({i["code"]: sign * int(i["qty"]) for i in items})


def money(x) -> int:
    return int(Decimal(str(x)).quantize(Decimal(1), rounding=ROUND_HALF_UP))


def normalize_phone(raw: str):
    """Digits of a Bangladeshi mobile number as 01XXXXXXXXX (accepts +880 / 880 / spaces / dashes), else None."""
    d = re.sub(r"\D", "", str(raw or ""))
    if d.startswith("880") and len(d) == 13:
        d = d[2:]
    return d if re.fullmatch(r"01[3-9]\d{8}", d) else None


def address_warning(address: str):
    """A short or one-word-per-part address cannot be delivered to; returns a reason or None."""
    parts = [p for p in re.split(r"[\s,]+", str(address or "").strip()) if p]
    if len(parts) < 4 or len(str(address).strip()) < 18:
        return "address looks incomplete (needs house/road, area and city)"
    return None


# ---------------------------------------------------------------- pricing
def price(psid, items: list, payment: str, zone: str) -> dict:
    """Validated lines and totals. Raises OrderError for unknown product, bad quantity or not enough stock."""
    if payment not in PAYMENTS:
        raise OrderError("invalid_payment", f"payment must be one of {', '.join(PAYMENTS)}")
    cfg = pricing()
    if zone not in cfg["delivery"]:
        raise OrderError("invalid_zone", f"delivery_zone must be one of {', '.join(cfg['delivery'])}")
    merged: dict = {}
    for it in items or []:
        code, qty = str(it.get("code", "")).strip(), it.get("qty")
        if not catalog.get(code):
            raise OrderError("unknown_product", f"product code '{code}' is not in the catalog; use a code from fb_search_products")
        if not isinstance(qty, int) or isinstance(qty, bool) or not 1 <= qty <= MAX_QTY:
            raise OrderError("invalid_quantity", f"qty for product {code} must be a whole number from 1 to {MAX_QTY}")
        key = catalog.norm(code)
        merged[key] = (merged.get(key, (code, 0))[0], merged.get(key, (code, 0))[1] + qty)
    if not merged:
        raise OrderError("empty_order", "the order has no items")
    lines, subtotal = [], 0
    for code, qty in merged.values():
        row = catalog.get(code)
        stock = int(row.get("stock") or 0)
        if qty > stock:
            raise OrderError("insufficient_stock", f"only {stock} of '{row['name']}' in stock (asked for {qty})")
        try:
            unit = money(row["price"].replace(",", ""))
        except Exception:
            raise OrderError("bad_price", f"the catalog price of {row['code']} is not a number; tell the owner")
        lines.append({"code": row["code"], "name": row["name"], "unit_price": unit, "qty": qty, "line_total": unit * qty})
        subtotal += unit * qty
    t = customers.terms(psid)
    discount = money(Decimal(subtotal) * Decimal(str(t["products"])) / 100)
    fee = Decimal(cfg["delivery"][zone])
    if payment == "advance":
        fee = fee * (100 - Decimal(str(cfg["advance_delivery_discount_pct"]))) / 100
    fee = money(fee * (100 - Decimal(str(t["delivery"]))) / 100)
    return {"items": lines, "subtotal": subtotal, "discount_pct": t["products"], "discount": discount,
            "delivery_fee": fee, "total": subtotal - discount + fee}


# ---------------------------------------------------------------- storage
COLUMNS = ["id", "created", "status", "name", "phone", "address", "zone", "payment", "items", "subtotal", "discount_pct",
           "discount", "delivery_fee", "total", "note", "receipt_sent", "read", "updated", "psid", "address_warning", "key",
           "ts", "items_json"]
_TEXT = ("name", "address", "note", "items", "address_warning")


def _cell(v: str) -> str:
    """Customer-typed text must not become a spreadsheet formula when the CSV is opened in Excel/Sheets."""
    v = str(v or "")
    return "'" + v if v[:1] in ("=", "+", "-", "@") else v


def _uncell(v: str) -> str:
    return v[1:] if v[:1] == "'" and v[1:2] in ("=", "+", "-", "@") else v


def _to_row(o: dict) -> dict:
    row = {c: o.get(c, "") for c in COLUMNS}
    row["items"] = "; ".join(f"{i['name']} ({i['code']}) x{i['qty']}" for i in o["items"])
    row["items_json"] = json.dumps(o["items"], ensure_ascii=False)
    row["receipt_sent"] = {True: "yes", False: "no"}.get(o.get("receipt_sent"), "")
    row["read"] = "1" if o.get("read") else "0"
    row["address_warning"] = o.get("address_warning") or ""
    row["note"] = o.get("note") or ""
    for c in _TEXT:
        row[c] = _cell(row[c])
    return row


def _from_row(r: dict) -> dict:
    o = dict(r)
    for c in _TEXT:
        o[c] = _uncell(o.get(c, ""))
    o["items"] = json.loads(r.get("items_json") or "[]")
    for c in ("subtotal", "discount", "delivery_fee", "total"):
        o[c] = int(float(r.get(c) or 0))
    o["discount_pct"] = float(r.get("discount_pct") or 0)
    o["ts"] = float(r.get("ts") or 0)
    o["read"] = r.get("read") == "1"
    o["receipt_sent"] = {"yes": True, "no": False}.get(r.get("receipt_sent"))
    o["address_warning"] = o.get("address_warning") or None
    o["note"] = o.get("note") or None
    return o


def iter_orders():
    """The orders one CSV row at a time, oldest first."""
    try:
        with open(ORDERS_PATH, newline="", encoding="utf-8-sig") as f:
            for r in csv.DictReader(f):
                if r.get("id"):
                    yield _from_row(r)
    except FileNotFoundError:
        return


def _load() -> list:
    return list(iter_orders())


def _save(orders: list) -> None:
    out = io.StringIO()
    w = csv.DictWriter(out, fieldnames=COLUMNS, lineterminator="\n")
    w.writeheader()
    for o in orders:
        w.writerow(_to_row(o))
    atomic_write(ORDERS_PATH, "\ufeff" + out.getvalue())      # BOM: Excel reads the Bangla text correctly


if not os.path.exists(ORDERS_PATH):
    _save([])


def get(order_id):
    return next((o for o in _load() if o["id"] == order_id), None)


def list_orders(status=None, limit=100, psid=None) -> list:
    out = [o for o in reversed(_load()) if (not status or o["status"] == status) and (not psid or o["psid"] == str(psid))]
    return out[:max(1, min(int(limit or 100), 500))]


def unread_count() -> int:
    return sum(1 for o in _load() if not o.get("read") and o["status"] != "cancelled")


def _next_id(orders: list) -> str:
    day = time.strftime("%y%m%d")
    n = 1 + sum(1 for o in orders if o["id"].startswith(f"ORD-{day}-"))
    return f"ORD-{day}-{n:03d}"


def _key(psid, lines, payment, phone, address) -> str:
    basket = sorted((catalog.norm(l["code"]), l["qty"]) for l in lines)
    addr = " ".join(str(address).lower().split())
    raw = f"{psid}|{basket}|{payment}|{normalize_phone(phone)}|{addr}"
    return hashlib.sha1(raw.encode()).hexdigest()[:16]


# ---------------------------------------------------------------- receipt
def render_receipt(order: dict, lang: str = None) -> str:
    """Fills the editable template business/data/config/receipt.<lang>.txt. A line starting with [flag] is kept only when that
    flag is true (discount, cod, advance, express, note)."""
    cfg = pricing()
    lang = lang or customers.language(order["psid"], cfg["default_language"])
    fn = os.path.join(CONFIG_DIR, f"receipt.{lang}.txt")
    if not os.path.isfile(fn):
        fn = os.path.join(CONFIG_DIR, "receipt.en.txt")
    flags = {"discount": order["discount"] > 0, "cod": order["payment"] == "cod", "advance": order["payment"] == "advance",
             "express": order["zone"] == "express_dhaka", "note": bool(order.get("note"))}
    vals = {"shop": cfg["shop_name"], "currency": cfg["currency"], "order_id": order["id"], "date": order["created"][:16],
            "name": order["name"], "phone": order["phone"], "address": order["address"],
            "items": "\n".join(f"{i + 1}. {l['name']} × {l['qty']} — {l['line_total']} {cfg['currency']}"
                               for i, l in enumerate(order["items"])),
            "subtotal": order["subtotal"], "discount": order["discount"], "discount_pct": f"{order['discount_pct']:g}",
            "delivery": order["delivery_fee"], "total": order["total"], "note": order.get("note") or ""}
    out = []
    for ln in open(fn, encoding="utf-8").read().splitlines():
        m = re.match(r"^\[(\w+)\]\s?(.*)$", ln)
        if m:
            if not flags.get(m.group(1)):
                continue
            ln = m.group(2)
        out.append(ln.format(**vals))
    return re.sub(r"\n{3,}", "\n\n", "\n".join(out)).strip()


# ---------------------------------------------------------------- create / status
def public(o: dict) -> dict:
    return {k: v for k, v in o.items() if k != "key"}


def create(psid, name, phone, address, items, payment, zone, note=None, address_confirmed=False) -> dict:
    """Validates, prices, saves the order, takes the stock, updates the customer's file, sends the receipt into the chat
    and pushes the order to the dashboard. Returns {"order", "duplicate", "receipt_sent", "receipt_error"}."""
    name, phone, address = (" ".join(str(x or "").split()) for x in (name, phone, address))
    if not name or not address:
        raise OrderError("missing_field", "name and address are required")
    phone = normalize_phone(phone)
    if not phone:
        raise OrderError("invalid_phone", "phone must be a Bangladeshi mobile number like 01XXXXXXXXX")
    warn = address_warning(address)
    if warn and not address_confirmed:
        raise OrderError("address_incomplete", f"{warn}. Ask the customer for the full address, then call again; "
                         "set address_confirmed true only if the customer says this is the complete address")
    with _lock:
        priced = price(psid, items, payment, zone)
        orders = _load()
        key = _key(psid, priced["items"], payment, phone, address)
        window = float(pricing()["duplicate_window_minutes"]) * 60
        for o in reversed(orders):
            if o["key"] == key and o["status"] != "cancelled" and time.time() - o["ts"] < window:
                return {"order": o, "duplicate": True, "receipt_sent": o.get("receipt_sent"), "receipt_error": None}
        order = {"id": _next_id(orders), "key": key, "ts": time.time(), "psid": str(psid), "name": name, "phone": phone,
                 "address": address, "address_warning": warn, "zone": zone, "payment": payment, **priced,
                 "note": " ".join(str(note or "").split())[:300] or None, "status": "new", "created": time.strftime("%Y-%m-%d %H:%M:%S"),
                 "updated": now_str(), "read": False, "receipt_sent": None}
        adjust_stock(priced["items"], -1)
        orders.append(order)
        _save(orders)
    # customer file: the order row, the contact details the customer gave, and an empty draft
    customers.upsert_order_row(psid, order)
    for k, v in (("Name", name), ("Phone", phone), ("Address", address + (f" · ⚠ {warn}" if warn else ""))):
        customers.set_fact(psid, "contact", k, v, "customer", "system")
    customers.set_fact(psid, "preferences", "Payment", "COD" if payment == "cod" else "Advance", "customer", "system")
    customers.clear_section(psid, "pending_draft", "system")
    # receipt into the customer's chat
    receipt = render_receipt(order)
    atomic_write(os.path.join(RECEIPTS_DIR, f"{order['id']}.txt"), receipt)
    sent = send_text(psid, receipt)
    with _lock:
        orders = _load()
        for o in orders:
            if o["id"] == order["id"]:
                o["receipt_sent"] = sent["ok"]
                order = o
        _save(orders)
    publish("order_new", order=public(order), unread=unread_count())
    if not sent["ok"]:
        publish("alert", level="warn", message=f"Receipt for {order['id']} was not delivered: {sent['error']}", order_id=order["id"])
    return {"order": order, "duplicate": False, "receipt_sent": sent["ok"], "receipt_error": sent["error"]}


def set_status(order_id: str, status: str, actor="owner") -> dict:
    if status not in STATUSES:
        raise OrderError("invalid_status", f"status must be one of {', '.join(STATUSES)}")
    with _lock:
        orders = _load()
        o = next((x for x in orders if x["id"] == order_id), None)
        if o is None:
            raise OrderError("unknown_order", f"no order {order_id}")
        if o["status"] == status:
            return o
        if o["status"] == "cancelled":
            raise OrderError("order_cancelled", "a cancelled order cannot be reopened; place a new order")
        if status == "cancelled":
            adjust_stock(o["items"], +1)
        o["status"], o["updated"], o["read"] = status, now_str(), True
        _save(orders)
    customers.upsert_order_row(o["psid"], o)
    customers.add_update(o["psid"], actor, f"Order {order_id} → {status}")
    publish("order_status", order=public(o), unread=unread_count())
    return o


def mark_read(order_ids=None) -> int:
    with _lock:
        orders = _load()
        n = 0
        for o in orders:
            if not o.get("read") and (order_ids is None or o["id"] in order_ids):
                o["read"] = True
                n += 1
        _save(orders)
    return n
