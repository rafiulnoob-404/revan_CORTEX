"""
fb_send_reply.py — Tool 3 (customer + owner proactive)
Sends a text message to a customer via Messenger Send API.
"""
import json

from shared.tools.base import tool, obj

try:
    from .fb_common import is_owner_turn, mark_replied, resolve_recipient, send_text, set_active
except ImportError:
    from fb_common import is_owner_turn, mark_replied, resolve_recipient, send_text, set_active


@tool(
    name="fb_send_reply",
    description=(
        "Send a text message to a customer on Messenger. "
        "Without recipient_id it goes to the current customer (the one in this chat, or the one the owner is discussing). "
        "Only the owner (web UI / CLI) can pass a specific recipient_id to send proactively. "
        "In a customer chat your final answer is already sent to the customer: use this only for an extra separate message."
    ),
    input_schema=obj({
        "text": {"type": "string", "description": "The message text to send"},
        "recipient_id": {"type": ["string", "null"], "description": "Customer PSID (optional — defaults to current customer)"},
    }),
    owner_args=("recipient_id",),
)
def fb_send_reply(text, recipient_id=None):
    """Send text via Messenger Send API. Returns JSON string of API response."""
    rid = resolve_recipient(recipient_id)
    if not rid:
        return json.dumps({"ok": False, "error": {"code": "no_recipient", "message": "No customer selected: pass recipient_id."}})
    owner = is_owner_turn()
    res = send_text(rid, text, record=True, role="owner" if owner else "agent")
    if res["ok"]:
        mark_replied()
        if owner:
            set_active(rid)
        return json.dumps({"ok": True, **res["raw"]}, ensure_ascii=False)
    return json.dumps({"ok": False, "error": {"code": "send_failed", "message": res["error"]}}, ensure_ascii=False)
