"""Admin dashboard API (local only: the tunnel guard in main.py blocks every path that is not in module.json public_paths).

  GET  /api/orders?status=&limit=        orders (newest first), unread count and the feed position `next`
  GET  /api/orders/events?after=<seq>    long-poll: new orders, status changes, alerts (answers at once when there is news)
  POST /api/orders/{id}/status           {"status": "confirmed" | "shipped" | "delivered" | "cancelled"}
  POST /api/orders/read                  {"ids": [...]} or {} = mark every order as seen
  GET  /api/orders/{id}/receipt          the receipt text
  POST /api/orders/{id}/receipt/resend   send the receipt to the customer's chat again
  GET  /api/customers, /api/customers/{psid}   memory files (JSON list / Markdown text)
"""
import os

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from business import customers, orders
from business.tools.fb_common import RECEIPTS_DIR, send_text, valid_psid

orders_router = APIRouter()


class StatusReq(BaseModel):
    status: str


class ReadReq(BaseModel):
    ids: list[str] | None = None


def _order(order_id: str) -> dict:
    o = orders.get(order_id)
    if o is None:
        raise HTTPException(404, "unknown order")
    return o


@orders_router.get("/api/orders")
def list_orders(status: str | None = None, limit: int = 100):
    return {"orders": [orders.public(o) for o in orders.list_orders(status, limit)],
            "unread": orders.unread_count(), "next": orders.next_seq(), "statuses": list(orders.STATUSES)}


@orders_router.get("/api/orders/events")
def order_events(after: int = 0, wait: float = orders.WAIT):
    return orders.poll(max(0, after), max(0.0, min(wait, orders.WAIT)))


@orders_router.post("/api/orders/read")
def mark_read(req: ReadReq):
    n = orders.mark_read(set(req.ids) if req.ids else None)
    return {"ok": True, "marked": n, "unread": orders.unread_count()}


@orders_router.post("/api/orders/{order_id}/status")
def set_status(order_id: str, req: StatusReq):
    try:
        o = orders.set_status(order_id, req.status, "owner")
    except orders.OrderError as e:
        raise HTTPException(404 if e.code == "unknown_order" else 400, e.message)
    return {"ok": True, "order": orders.public(o), "unread": orders.unread_count()}


@orders_router.get("/api/orders/{order_id}/receipt")
def receipt(order_id: str):
    o = _order(order_id)
    fn = os.path.join(RECEIPTS_DIR, f"{o['id']}.txt")
    text = open(fn, encoding="utf-8").read() if os.path.isfile(fn) else orders.render_receipt(o)
    return {"order_id": o["id"], "text": text, "receipt_sent": o.get("receipt_sent")}


@orders_router.post("/api/orders/{order_id}/receipt/resend")
def resend_receipt(order_id: str):
    o = _order(order_id)
    res = send_text(o["psid"], orders.render_receipt(o))
    return {"ok": res["ok"], "error": res["error"]}


@orders_router.get("/api/customers")
def customer_list():
    return {"customers": customers.list_all()}


@orders_router.get("/api/customers/{psid}")
def customer_file(psid: str):
    if not valid_psid(psid) or not customers.exists(psid):
        raise HTTPException(404, "no memory file for this customer")
    return {"psid": psid, "markdown": customers.read_text(psid)}
