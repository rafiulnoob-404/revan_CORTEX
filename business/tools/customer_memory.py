"""
customer_memory.py — per-customer long-term memory tools.

Customer turns are bound to their own customer (the id is hidden from the model); the owner names a customer
or means the active one. Only the owner can change Special Terms (discounts).
"""
from shared.tools.base import ToolError, obj, tool

from business import context, customers, orders
from business.tools.fb_common import (is_noise, is_owner_turn, load_chat, resolve_customer, set_active, valid_psid)

SECTIONS = ["profile", "contact", "preferences", "traits", "pending_draft", "notes"]
_PSID = {"type": ["string", "null"], "description": "Customer PSID (owner only; null = the active customer)"}


def _who(psid) -> str:
    pid = resolve_customer(psid)
    if not pid:
        raise ToolError("no_customer", "no customer selected: pass a psid (use find_customer to look one up)")
    if is_owner_turn():
        set_active(pid)
    return pid


@tool(
    name="get_customer_memory",
    description=("Read the customer's memory file (profile, contact, preferences, traits, owner-granted special terms, pending "
                 "order draft, past orders, notes, recent updates). Use it when you need to know who this customer is or what "
                 "was agreed before."),
    input_schema=obj({"psid": _PSID}),
    owner_args=("psid",),
)
def get_customer_memory(psid=None):
    pid = _who(psid)
    return {"ok": True, "psid": pid, "exists": customers.exists(pid), "markdown": customers.for_model(pid)}


@tool(
    name="get_recent_chats",
    description="Read recent chat; limit 0 returns all.",
    input_schema=obj({
        "limit": {"type": ["integer", "null"], "minimum": 0, "maximum": 200},
        "psid": _PSID,
    }),
    owner_args=("psid",),
)
def get_recent_chats(limit=None, psid=None):
    pid = _who(psid)
    msgs = [m for m in load_chat(pid)["messages"] if not is_noise(m)]
    if limit == 0:
        shown = msgs
    else:
        n = max(1, min(int(limit or context.recent_count() or 8), 200))
        shown = msgs[-n:]
    return {"ok": True, "psid": pid, "count": len(shown), "messages": shown}


@tool(
    name="update_customer_memory",
    description=("Save a new or changed fact about the customer the moment it appears. section: profile (general details), "
                 "contact (Name, Phone, Address as given for delivery), preferences (Language, Payment, size, colour, brands), "
                 "traits (behaviour such as price-sensitive), pending_draft (items, quantity, delivery zone of an order not yet "
                 "confirmed), notes (anything else worth remembering). key names the fact (e.g. Phone); use null for a free-text "
                 "line. source: customer = the customer said it; observed = your own conclusion from the chat. Changing a key "
                 "keeps the old value in the change log. Never use this to grant discounts."),
    input_schema=obj({
        "section": {"type": "string", "enum": SECTIONS},
        "key": {"type": ["string", "null"], "description": "Fact name, e.g. Phone, Language, Size; null for a free-text line"},
        "value": {"type": "string", "description": "The fact, in the customer's own words where possible"},
        "source": {"type": "string", "enum": ["customer", "observed"]},
        "psid": _PSID,
    }),
    owner_args=("psid",),
)
def update_customer_memory(section, key, value, source, psid=None):
    pid = _who(psid)
    if not valid_psid(pid):
        raise ToolError("no_customer", "no customer selected")
    owner = is_owner_turn()
    if section == "profile" and not owner and (key or "").strip().lower() == "name":
        raise ToolError("system_managed", "the profile Name comes from Facebook; save the delivery name under contact")
    value = str(value or "").strip()
    if not value:
        raise ToolError("empty_value", "value is empty")
    key = (key or "").strip() or None
    if section == "contact" and key:
        k = key.lower()
        if k == "phone":
            phone = orders.normalize_phone(value)
            if not phone:
                raise ToolError("invalid_phone", "that is not a Bangladeshi mobile number (01XXXXXXXXX); ask the customer again")
            value = phone
        elif k == "address" and orders.address_warning(value):
            value += f" · ⚠ unverified: {orders.address_warning(value)}"
    res = customers.set_fact(pid, section, key, value, "owner" if owner else source, "owner" if owner else "orion")
    return {"ok": True, "section": section, "key": key, "changed": res["changed"], "previous": res["old"]}


@tool(
    name="set_customer_terms",
    description=("OWNER ONLY. Grant or revoke a special discount for one customer; it is stored in the customer's file and "
                 "applied automatically to that customer's orders. scope: products | delivery | all. until: optional date "
                 "YYYY-MM-DD. Say the discount is saved only when the result has ok true."),
    input_schema=obj({
        "action": {"type": "string", "enum": ["grant", "revoke"]},
        "percent": {"type": ["number", "null"], "description": "Discount percent (1-100); null when revoking"},
        "scope": {"type": "string", "enum": ["products", "delivery", "all"]},
        "until": {"type": ["string", "null"], "description": "Last valid day YYYY-MM-DD, or null"},
        "note": {"type": ["string", "null"], "description": "Short reason, optional"},
        "psid": _PSID,
    }),
    owner_args=("psid",),
)
def set_customer_terms(action, percent, scope, until=None, note=None, psid=None):
    if not is_owner_turn():
        raise ToolError("owner_only", "only the owner can change a customer's special terms")
    pid = _who(psid)
    if action == "revoke":
        return {"ok": True, "revoked": customers.revoke_discount(pid, scope), "terms": customers.terms(pid)}
    if percent is None:
        raise ToolError("missing_percent", "percent is required when granting")
    try:
        customers.set_discount(pid, percent, scope, until, note)
    except ValueError as e:
        raise ToolError("invalid_terms", str(e))
    return {"ok": True, "psid": pid, "terms": customers.terms(pid)}


@tool(
    name="find_customer",
    description="OWNER ONLY. Find customers by name, phone number or PSID (partial text is fine). Returns up to 8 matches.",
    input_schema=obj({"query": {"type": "string"}}),
)
def find_customer(query):
    if not is_owner_turn():
        raise ToolError("owner_only", "only the owner can search customers")
    found = customers.find(query)
    if len(found) == 1:
        set_active(found[0]["psid"])
    return {"ok": True, "matches": found, "active": found[0]["psid"] if len(found) == 1 else None}
