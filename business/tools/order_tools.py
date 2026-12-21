"""
order_tools.py — place_order (customer + owner) and the owner's order tools.

The model names product ids and quantities; the server prices them (catalog, owner-granted terms, delivery rules),
saves the order, sends the receipt into the customer's chat and notifies the admin dashboard.
"""
from shared.tools.base import ToolError, obj, tool

from business import consts, orders
from business.tools.fb_common import is_owner_turn, resolve_customer, set_active

_PSID = {"type": ["string", "null"], "description": "Customer PSID (owner only; null = the active customer)"}


def _raise(e):
    raise ToolError(e.code, e.message)


@tool(
    name="place_order",
    description=("Place a CONFIRMED order. Call it only after the customer has seen the total and said yes. Pass product codes "
                 "(from csv_read_rows) and quantities; prices, discounts and delivery are calculated by the server. "
                 "The receipt is sent to the customer's chat automatically and the owner is notified, so afterwards write only "
                 "one short thank-you line and do not repeat the receipt. delivery_zone: inside_dhaka | outside_dhaka | "
                 "express_dhaka. payment: cod | advance. Set address_confirmed true only when the customer confirms the "
                 "address is complete."),
    input_schema=obj({
        "items": {"type": "array", "description": "Product codes and quantities",
                  "items": obj({"code": {"type": "string", "description": "Product code from csv_read_rows"}, "qty": {"type": "integer"}})},
        "payment": {"type": "string", "enum": list(consts.PAYMENTS)},
        "delivery_zone": {"type": "string", "enum": list(consts.ZONES)},
        "name": {"type": "string", "description": "Name for delivery"},
        "phone": {"type": "string", "description": "Customer mobile number"},
        "address": {"type": "string", "description": "Full delivery address"},
        "address_confirmed": {"type": "boolean"},
        "note": {"type": ["string", "null"], "description": "Customer note, optional"},
        "psid": _PSID,
    }),
    owner_args=("psid",),
)
def place_order(items, payment, delivery_zone, name, phone, address, address_confirmed, note=None, psid=None):
    pid = resolve_customer(psid)
    if not pid:
        raise ToolError("no_customer", "no customer selected: pass a psid")
    if is_owner_turn():
        set_active(pid)
    try:
        r = orders.create(pid, name, phone, address, items, payment, delivery_zone, note, bool(address_confirmed))
    except orders.OrderError as e:
        _raise(e)
    o = r["order"]
    if r["duplicate"]:
        msg = "This order was already placed a moment ago; nothing was duplicated. Do not send another receipt."
    elif r["receipt_sent"]:
        msg = "Order saved and the receipt was sent to the customer. Reply with one short thank-you line only."
    else:
        msg = ("Order saved but the receipt could not be delivered. Tell the customer the order is confirmed with number "
               f"{o['id']} and total {o['total']} BDT and that the owner will send the receipt.")
    return {"ok": True, "order_id": o["id"], "status": o["status"], "subtotal": o["subtotal"], "discount": o["discount"],
            "delivery_fee": o["delivery_fee"], "total": o["total"], "duplicate": r["duplicate"],
            "receipt_sent": r["receipt_sent"], "message": msg}



# Order listing is consolidated into csv_read_rows(table="orders").

@tool(
    name="fb_set_order_status",
    description="OWNER ONLY. Change an order's status (new, confirmed, shipped, delivered, cancelled). Cancelling returns the stock.",
    input_schema=obj({"order_id": {"type": "string"}, "status": {"type": "string", "enum": list(consts.STATUSES)}}),
)
def fb_set_order_status(order_id, status):
    if not is_owner_turn():
        raise ToolError("owner_only", "only the owner can change an order's status")
    try:
        o = orders.set_status(order_id, status, "owner")
    except orders.OrderError as e:
        _raise(e)
    return {"ok": True, "order_id": o["id"], "status": o["status"]}
