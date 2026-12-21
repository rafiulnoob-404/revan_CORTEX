"""
fb_common.py — shared infrastructure for FB tools (NO @tool here).
==================================================================
config (tokens, paths), context (current PSID/owner flag), chat storage.
Each tool file imports from here.
"""
import json
import os
import re
import tempfile
import threading
from datetime import datetime

# ---------- Config from agent root .env ----------
# .env lives in the agent root (2 levels up from business/tools/)
_AGENT_ROOT = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
try:
    from dotenv import load_dotenv
    load_dotenv(os.path.join(_AGENT_ROOT, ".env"))
except ImportError:
    pass

# FB tokens — add these to the agent's main .env (same file as OMNIROUTE_API_KEY etc.)
FB_PAGE_ACCESS_TOKEN = os.getenv("FB_PAGE_ACCESS_TOKEN", "")
FB_PAGE_ID           = os.getenv("FB_PAGE_ID", "")
FB_VERIFY_TOKEN      = os.getenv("FB_VERIFY_TOKEN", "my_verify_token_123")
FB_GRAPH_VERSION     = os.getenv("FB_GRAPH_VERSION", "v21.0")

# ---------- Paths (relative to this file → business/data/) ----------
#   config/     rules.md, pricing.json, receipt.<lang>.txt, fallback.json, memory_triggers.json   (edit by hand)
#   products/   products.csv (code,name,price,stock,category,description,image) + images/<code>.jpg
#   orders/     orders.csv (one row per order) + receipts/<order id>.txt
#   customers/  <psid>.md   one Markdown memory file per customer
#   chats/      <psid>.json  Messenger conversation per customer
#   uploads/    <psid>/...   pictures customers sent
_HERE         = os.path.dirname(os.path.abspath(__file__))
_DATA_DIR     = os.path.normpath(os.path.join(_HERE, "..", "data"))
DATA_DIR      = _DATA_DIR
CONFIG_DIR    = os.path.join(_DATA_DIR, "config")
RULES_PATH    = os.path.join(CONFIG_DIR, "rules.md")
PRICING_PATH  = os.path.join(CONFIG_DIR, "pricing.json")        # delivery fees, advance discount, shop name
PRODUCTS_DIR  = os.path.join(_DATA_DIR, "products")
PRODUCTS_PATH = os.path.join(PRODUCTS_DIR, "products.csv")
IMAGES_DIR    = os.path.join(PRODUCTS_DIR, "images")             # <product code>.jpg|png|webp
ORDERS_DIR    = os.path.join(_DATA_DIR, "orders")
ORDERS_PATH   = os.path.join(ORDERS_DIR, "orders.csv")           # every order placed (the dashboard reads this)
RECEIPTS_DIR  = os.path.join(ORDERS_DIR, "receipts")             # one text receipt per order
CUSTOMERS_DIR = os.path.join(_DATA_DIR, "customers")             # one Markdown memory file per customer (<psid>.md)
CHATS_DIR     = os.path.join(_DATA_DIR, "chats")
UPLOADS_DIR   = os.path.join(_DATA_DIR, "uploads")               # pictures customers sent, per PSID
SESSIONS_PATH = os.path.join(_DATA_DIR, "fb_sessions.json")      # PSID → agent session_id
for _d in (CONFIG_DIR, IMAGES_DIR, RECEIPTS_DIR, CUSTOMERS_DIR, CHATS_DIR, UPLOADS_DIR):
    os.makedirs(_d, exist_ok=True)

GRAPH_URL = f"https://graph.facebook.com/{FB_GRAPH_VERSION}"


# ============================================================
#  CONTEXT — trigger sets current customer before calling agent
# ============================================================
# Thread-local, so several customers can be served at the same time. Without set_context() a turn comes
# from the owner (web UI / CLI): no customer is bound and recipient_id may be given freely.
_local = threading.local()


def _ctx() -> dict:
    if not hasattr(_local, "ctx"):
        _local.ctx = {"psid": None, "is_owner": True, "name": None, "replied": False}
    return _local.ctx


def set_context(psid=None, is_owner=False, name=None):
    """The trigger calls this in the worker thread right before it runs the agent for one customer."""
    _local.ctx = {"psid": psid, "is_owner": bool(is_owner), "name": name, "replied": False}


def clear_context():
    _local.ctx = {"psid": None, "is_owner": True, "name": None, "replied": False}


def get_context():
    return dict(_ctx())


_PSID_RE = re.compile(r"^\d{5,25}$")


def valid_psid(psid) -> bool:
    """A Messenger page-scoped id is digits only; anything else can never become a file name."""
    return bool(psid) and bool(_PSID_RE.match(str(psid)))


def is_owner_turn() -> bool:
    c = _ctx()
    return bool(c["is_owner"]) or not c["psid"]


def mark_replied():
    _ctx()["replied"] = True


def resolve_recipient(recipient_id=None):
    """A customer turn can only write to its own customer; the owner names one or means the active one."""
    return resolve_customer(recipient_id)


# ============================================================
#  CHAT STORAGE — FB customer chats (separate from agent sessions)
# ============================================================
_chat_locks: dict = {}
_chat_guard = threading.Lock()


def _chat_lock(psid) -> threading.RLock:
    with _chat_guard:
        return _chat_locks.setdefault(str(psid), threading.RLock())


def _chat_path(psid):
    if not valid_psid(psid):
        raise ValueError(f"invalid PSID: {psid!r}")
    return os.path.join(CHATS_DIR, f"{psid}.json")


def atomic_write(path: str, text: str) -> None:
    """Write-then-rename: a reader never sees a half-written file."""
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path) or ".", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
        os.replace(tmp, path)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def now_str() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M")


def load_chat(psid):
    """Load full chat for a customer. Trigger auto-calls this every time."""
    p = _chat_path(psid)
    if not os.path.exists(p):
        return {"psid": psid, "name": None, "messages": [],
                "created_at": None, "last_seen": None, "total": 0}
    with open(p, encoding="utf-8") as f:
        return json.load(f)


def _store(chat) -> None:
    chat["total"] = len(chat["messages"])
    atomic_write(_chat_path(chat["psid"]), json.dumps(chat, ensure_ascii=False, indent=2))


def append_message(psid, role, text, name=None) -> None:
    """Append one message (role: user | agent | owner) to the customer's chat. Used for every outbound message
    too, so the next turn sees what the owner or an extra tool message already told the customer."""
    with _chat_lock(psid):
        chat = load_chat(psid)
        now = now_str()
        chat["created_at"] = chat["created_at"] or now
        if name:
            chat["name"] = name
        chat["messages"].append({"role": role, "text": str(text or ""), "time": now})
        chat["last_seen"] = now
        _store(chat)


def save_chat(psid, user_text, agent_reply, name=None):
    """Save one turn (the customer's message and the reply that was sent). An empty reply is not stored."""
    with _chat_lock(psid):
        chat = load_chat(psid)
        now = now_str()
        if chat["created_at"] is None:
            chat["created_at"] = now
        if name:
            chat["name"] = name
        chat["messages"].append({"role": "user", "text": user_text, "time": now})
        if agent_reply:
            chat["messages"].append({"role": "agent", "text": agent_reply, "time": now})
        chat["last_seen"] = now
        _store(chat)


_JUNK = re.compile(r"^\s*Error:\s*(LLM Error|Unknown session|Empty message)", re.I)


def is_noise(m: dict) -> bool:
    """Entries that were never a real reply: stored error strings and empty agent messages."""
    t = str(m.get("text") or "")
    return bool(_JUNK.match(t)) or (m.get("role") != "user" and not t.strip())


def recent_messages(psid, n=8) -> list:
    """The last n real messages (errors and empty replies filtered out), oldest first."""
    n = max(1, min(int(n or 8), 40))
    return [m for m in load_chat(psid)["messages"] if not is_noise(m)][-n:]


def minutes_since_last_seen(psid):
    """Minutes since the last stored message, or None when there is no chat yet."""
    ls = load_chat(psid).get("last_seen")
    if not ls:
        return None
    try:
        return (datetime.now() - datetime.strptime(ls, "%Y-%m-%d %H:%M")).total_seconds() / 60
    except ValueError:
        return None


# ============================================================
#  ACTIVE CUSTOMER — the one the owner is talking about ("him", "her")
# ============================================================
_ACTIVE = {"psid": None}


def set_active(psid) -> None:
    if valid_psid(psid):
        _ACTIVE["psid"] = str(psid)


def get_active():
    return _ACTIVE["psid"]


def resolve_customer(psid=None):
    """Which customer a tool call is about. A customer turn can only ever be about its own customer;
    the owner names one, or means the active one."""
    c = _ctx()
    if not c["is_owner"] and c["psid"]:
        return c["psid"]
    pid = str(psid).strip() if psid else (c["psid"] or _ACTIVE["psid"])
    return pid if valid_psid(pid) else None


# ============================================================
#  PSID → Agent session mapping
# ============================================================
def load_sessions():
    if not os.path.exists(SESSIONS_PATH):
        return {}
    with open(SESSIONS_PATH, encoding="utf-8") as f:
        return json.load(f)


def save_sessions(data):
    with open(SESSIONS_PATH, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


def get_session_id(psid):
    """Get agent session_id for a PSID (or None if not created yet)."""
    return load_sessions().get(psid)


def set_session_id(psid, session_id):
    data = load_sessions()
    data[psid] = session_id
    save_sessions(data)


# ============================================================
#  MESSENGER SEND (plain function used by tools and by order receipts)
# ============================================================
def send_text(psid, text, record=True, role="agent") -> dict:
    """Send a text message to a customer through the Send API. Returns {"ok": bool, "error": str|None, "raw": dict}.
    A successful send is also stored in the customer's chat (role: agent | owner) unless record=False."""
    import requests
    if not valid_psid(psid):
        return {"ok": False, "error": "invalid PSID", "raw": {}}
    try:
        r = requests.post(f"{GRAPH_URL}/me/messages", params={"access_token": FB_PAGE_ACCESS_TOKEN},
                          json={"recipient": {"id": str(psid)}, "messaging_type": "RESPONSE",
                                "message": {"text": str(text)[:1900]}}, timeout=15)
        data = r.json()
    except Exception as e:
        return {"ok": False, "error": str(e), "raw": {}}
    ok = r.ok and "error" not in data
    if ok and record:
        append_message(psid, role, text)
    return {"ok": ok, "error": None if ok else str((data.get("error") or {}).get("message") or data)[:300], "raw": data}
