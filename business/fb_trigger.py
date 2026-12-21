"""
fb_trigger.py — Facebook Messenger webhook (a router that main.py mounts automatically through module.json).

Per incoming customer message (processed in a background worker, so Facebook gets its 200 right away):
  0. pictures the customer sent are read (barcode scanner first, OCR as the fallback) and the result is added to the message
  1. make sure the customer has a memory file (business/data/customers/<psid>.md) and build the turn context
     (a one-line memory status always; the file and the last chats only when the message needs them)
  2. store the customer's message in the FB chat (business/data/chats/<psid>.json)
  3. bind the customer to the worker (set_context: tools know who is writing)
  4. run one agent turn              (Orion by default; one agent chat per customer, found by PSID)
  5. send the agent's final answer to Messenger (unless the agent already sent it with fb_send_reply);
     a failed turn is retried once, then the customer gets a safe fallback message and the owner an alert

Customer turns only get the tools listed in business/module.json "customer_tools" (no bash), because
customer text is untrusted. The owner's turns (web UI, CLI, /api/fb-owner) have every tool.

.env: FB_PAGE_ACCESS_TOKEN, FB_PAGE_ID, FB_VERIFY_TOKEN, FB_GRAPH_VERSION,
      FB_AGENT (agent that answers customers, default "orion"), FB_APP_SECRET (optional: verifies X-Hub-Signature-256)
"""
import hashlib
import hmac
import json
import os
import threading
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor

import requests
from fastapi import APIRouter, Query, Request
from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse

from business import context, customers, orders, vision
from business.tools.fb_common import (
    CONFIG_DIR, FB_PAGE_ACCESS_TOKEN, FB_VERIFY_TOKEN, GRAPH_URL,
    append_message, clear_context, get_context, get_session_id, set_context, set_session_id,
)
from business.tools.fb_send_reply import fb_send_reply
from shared import agents, chat as agent_chat, modules, textclean

fb_router = APIRouter()

FB_AGENT = (os.getenv("FB_AGENT") or "orion").strip()
APP_SECRET = (os.getenv("FB_APP_SECRET") or "").strip()
_pool = ThreadPoolExecutor(max_workers=4, thread_name_prefix="fb")
_psid_locks: dict = {}
_psid_guard = threading.Lock()
_seen: "OrderedDict[str, bool]" = OrderedDict()   # message ids already handled (Facebook retries deliveries)
_seen_guard = threading.Lock()
CHUNK = 1800


def _agent_key() -> str:
    return agents.get(FB_AGENT).key


def _psid_lock(psid: str) -> threading.Lock:
    with _psid_guard:
        return _psid_locks.setdefault(psid, threading.Lock())


def _first_time(mid: str) -> bool:
    if not mid:
        return True
    with _seen_guard:
        if mid in _seen:
            return False
        _seen[mid] = True
        while len(_seen) > 1000:
            _seen.popitem(last=False)
    return True


def _signature_ok(raw: bytes, header: str) -> bool:
    if not APP_SECRET:
        return True
    want = "sha256=" + hmac.new(APP_SECRET.encode(), raw, hashlib.sha256).hexdigest()
    return hmac.compare_digest(want, header or "")


def _chunks(text: str) -> list:
    out, text = [], text.strip()
    while len(text) > CHUNK:
        cut = max(text.rfind("\n\n", 0, CHUNK), text.rfind("\n", 0, CHUNK), text.rfind(" ", 0, CHUNK))
        cut = cut if cut > CHUNK // 2 else CHUNK
        out.append(text[:cut].strip())
        text = text[cut:].strip()
    return out + ([text] if text else [])


def _run_agent(session_id: str, text: str, agent: str, tools=None, extra: str = "", recent=None):
    """Runs one turn. Returns (reply, failed): failed is True when the turn ended in an error."""
    reply, failed = "", False
    for ev in agent_chat.run_turn(session_id, text, agent, tools, extra=extra, recent=recent):
        t = ev.get("type")
        if t == "final":
            reply = ev.get("content", "")
        elif t == "error":
            reply, failed = "", True
            print(f"[fb] agent error: {ev.get('content', '')}")
        elif t == "stopped":
            reply = ev.get("content", "")
    return textclean.clean(reply), failed


def call_agent(psid: str, user_text: str, name=None, extra: str = ""):
    """Runs one customer turn (one agent chat per customer, reused through business/data/fb_sessions.json)."""
    agent = _agent_key()
    session_id = get_session_id(psid)
    if not session_id or agent_chat.load(session_id) is None:
        session_id = agent_chat.new_session(agent)["id"]
        set_session_id(psid, session_id)
    who = f"{name} (PSID {psid})" if name else f"PSID {psid}"
    return _run_agent(session_id, f"[Facebook customer: {who}] {user_text}", agent, modules.customer_tools("business"),
                      extra=extra, recent=context.recent_count())


def fallback_text(psid: str) -> str:
    try:
        msgs = json.load(open(os.path.join(CONFIG_DIR, "fallback.json"), encoding="utf-8"))
    except (OSError, ValueError):
        msgs = {}
    return msgs.get(customers.language(psid), msgs.get("en") or "Sorry, I cannot answer right now. We will get back to you shortly.")


def _graph_post(payload: dict) -> None:
    try:
        requests.post(f"{GRAPH_URL}/me/messages", params={"access_token": FB_PAGE_ACCESS_TOKEN}, json=payload, timeout=10)
    except Exception:
        pass


def _customer_name(psid: str):
    try:
        r = requests.get(f"{GRAPH_URL}/{psid}", params={"fields": "first_name,last_name", "access_token": FB_PAGE_ACCESS_TOKEN}, timeout=10)
        if r.status_code == 200:
            d = r.json()
            return f"{d.get('first_name', '')} {d.get('last_name', '')}".strip() or None
    except Exception:
        pass
    return None


MAX_IMAGES = 3


def handle_message(psid: str, user_text: str, images=()) -> None:
    with _psid_lock(psid):                      # one message at a time per customer, in order
        try:
            for url in list(images)[:MAX_IMAGES]:   # pictures are read first: barcode scanner, then OCR
                user_text += "\n" + vision.describe(vision.analyze(psid, url=url))
            name = _customer_name(psid) or customers.name_of(psid)
            customers.ensure(psid, name)        # 1. memory file (created on first contact, name kept fresh)
            extra = context.build(psid, name, user_text)
            append_message(psid, "user", user_text, name=name)   # 2. (after the context: the gap and recent chats exclude it)
            set_context(psid=psid, is_owner=False, name=name)   # 3.
            _graph_post({"recipient": {"id": psid}, "sender_action": "typing_on"})
            reply, failed = call_agent(psid, user_text, name, extra)        # 4.
            if (failed or not reply) and not get_context()["replied"]:
                reply, failed = call_agent(psid, user_text, name, extra)    # one retry
            already_sent = get_context()["replied"]
            if (failed or not reply) and not already_sent:
                orders.publish("alert", level="error", psid=psid, name=name,
                               message=f"The agent could not answer {name or psid}; a fallback message was sent.")
                reply = fallback_text(psid)
            if reply and not already_sent:                      # 5. (fb_send_reply also stores the message in the chat)
                for part in _chunks(reply):
                    fb_send_reply(part, recipient_id=psid)
        except Exception as e:
            print(f"[fb] {psid}: failed: {e}")
        finally:
            clear_context()


# ---------- Webhook: verification (GET) and incoming messages (POST) ----------
@fb_router.get("/webhook")
async def verify(
    hub_mode: str = Query(None, alias="hub.mode"),
    hub_verify_token: str = Query(None, alias="hub.verify_token"),
    hub_challenge: str = Query(None, alias="hub.challenge"),
):
    if hub_mode == "subscribe" and hub_verify_token == FB_VERIFY_TOKEN:
        return PlainTextResponse(hub_challenge)
    return PlainTextResponse("Forbidden", status_code=403)


@fb_router.post("/webhook")
async def webhook(req: Request):
    raw = await req.body()
    if not _signature_ok(raw, req.headers.get("x-hub-signature-256", "")):
        return PlainTextResponse("Forbidden", status_code=403)
    try:
        body = json.loads(raw or b"{}")
    except ValueError:
        return JSONResponse({"status": "ignored"})
    if body.get("object") != "page":
        return JSONResponse({"status": "ignored"})

    for entry in body.get("entry", []):
        for event in entry.get("messaging", []):
            msg = event.get("message")
            if not msg or msg.get("is_echo") or "delivery" in event or "read" in event:
                continue
            if not _first_time(msg.get("mid", "")):
                continue
            user_text, images = msg.get("text", ""), []
            for att in msg.get("attachments", []):
                url = (att.get("payload") or {}).get("url")
                if att.get("type") == "image" and url:
                    user_text += f" [user sent an image: {url}]"
                    images.append(url)
                else:
                    user_text += f" [user sent {att.get('type')}]"
            _pool.submit(handle_message, event["sender"]["id"], user_text.strip() or "(attachment)", images)
    return JSONResponse({"status": "ok"})      # answer Facebook at once; the reply is sent from the worker


# ---------- Owner endpoint (local only: the tunnel guard in main.py blocks it from the internet) ----------
_OWNER = {"id": None}


@fb_router.get("/api/fb-owner")
def owner_chat(text: str):
    """Owner asks the business agent something, e.g. /api/fb-owner?text=what's the status?"""
    agent = _agent_key()
    if not _OWNER["id"] or agent_chat.load(_OWNER["id"]) is None:
        _OWNER["id"] = agent_chat.new_session(agent)["id"]
    clear_context()
    reply, _ = _run_agent(_OWNER["id"], f"[FB Business — owner question] {text}", agent)
    return JSONResponse({"reply": reply})


@fb_router.get("/fb", response_class=HTMLResponse)
def fb_status_page():
    return f"""<html><body style="font-family:sans-serif;padding:40px">
<h1>FB Business trigger</h1>
<p>Webhook URL: <code>/webhook</code> · answering agent: <code>{_agent_key()}</code></p>
<p>Owner chat (local only): <code>/api/fb-owner?text=your question</code></p>
</body></html>"""
