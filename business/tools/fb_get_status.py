"""
fb_get_status.py — Tool 5 (owner context)
Returns a summary of all customers who have chatted.
"""
import glob
import json
import os

from shared.tools.base import tool, obj

try:
    from .fb_common import CHATS_DIR, is_noise, load_chat
except ImportError:
    from fb_common import CHATS_DIR, is_noise, load_chat


@tool(
    name="fb_get_status",
    description=(
        "Show a summary of all Facebook customers — who messaged, when, "
        "last message preview, total count. Use when the owner asks "
        "'what's the status?' or 'any new messages?'."
    ),
    input_schema={"type": "object", "properties": {}, "additionalProperties": False},
)
def fb_get_status():
    """Returns JSON summary of all customers."""
    summaries = []
    for path in glob.glob(os.path.join(CHATS_DIR, "*.json")):
        psid = os.path.splitext(os.path.basename(path))[0]
        c = load_chat(psid)
        real = [m for m in c["messages"] if not is_noise(m)]
        last = real[-1] if real else {}
        summaries.append({
            "psid": c["psid"], "name": c.get("name"), "total": c["total"],
            "last_text": last.get("text", "")[:60], "last_role": last.get("role"),
            "last_seen": c.get("last_seen"),
        })
    summaries.sort(key=lambda x: x["last_seen"] or "", reverse=True)
    return json.dumps({"customers": summaries, "total": len(summaries)}, ensure_ascii=False)
