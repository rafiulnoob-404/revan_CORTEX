"""Compatibility alias; the registered chat tool is get_recent_chats."""
try:
    from .customer_memory import get_recent_chats
except ImportError:
    from customer_memory import get_recent_chats


def fb_get_chat(psid=None, limit=None):
    return get_recent_chats(limit=0 if limit is None else limit, psid=psid)
