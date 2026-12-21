"""
fb_send_image.py — Tool 4 (customer + owner)
Sends a product picture to a customer. The picture is chosen by PRODUCT CODE: the server finds the file in
business/data/products/images/ (named after the code) and uploads it to Messenger directly. The owner may also give a public
image URL. When Facebook cannot fetch a URL itself, the server downloads the picture and uploads it instead.
"""
import json
import mimetypes
import os

import requests

from shared.tools.base import tool, obj

from business import catalog, netfetch
from business.tools.fb_common import (FB_PAGE_ACCESS_TOKEN, GRAPH_URL, append_message, is_owner_turn, resolve_recipient,
                                      send_text, set_active)

_is_public = netfetch.is_public           # module-level names so tests can replace them
_download = netfetch.download


def _post_url(rid, url):
    return requests.post(f"{GRAPH_URL}/me/messages", params={"access_token": FB_PAGE_ACCESS_TOKEN}, timeout=20,
                         json={"recipient": {"id": rid}, "messaging_type": "RESPONSE",
                               "message": {"attachment": {"type": "image", "payload": {"url": url, "is_reusable": True}}}})


def _post_upload(rid, data, ctype):
    return requests.post(f"{GRAPH_URL}/me/messages", params={"access_token": FB_PAGE_ACCESS_TOKEN}, timeout=30,
                         data={"recipient": json.dumps({"id": rid}), "messaging_type": "RESPONSE",
                               "message": json.dumps({"attachment": {"type": "image", "payload": {"is_reusable": True}}})},
                         files={"filedata": ("image", data, ctype)})


def _err(code, message):
    return json.dumps({"ok": False, "error": {"code": code, "message": str(message)[:300]}}, ensure_ascii=False)


def _ok(method, data, **extra):
    return json.dumps({"ok": True, "method": method, **extra,
                       **{k: v for k, v in data.items() if k in ("recipient_id", "message_id")}}, ensure_ascii=False)


def _failed(data, r):
    return (not r.ok) or ("error" in data)


@tool(
    name="fb_send_image",
    description=(
        "Send a product picture to a customer on Messenger. Pass the product code from csv_read_rows; the server picks "
        "the matching picture. Optional caption "
        "(sent first as text). The owner may pass `image_url` instead of a code."
    ),
    input_schema=obj({
        "code": {"type": ["string", "null"], "description": "Product code whose picture to send"},
        "image_url": {"type": ["string", "null"], "description": "Public image URL (owner only)"},
        "caption": {"type": ["string", "null"], "description": "Optional caption text"},
        "recipient_id": {"type": ["string", "null"], "description": "Customer PSID (optional)"},
    }),
    owner_args=("recipient_id", "image_url"),
)
def fb_send_image(code=None, image_url=None, caption=None, recipient_id=None):
    """Send a picture via Messenger Send API. Returns JSON string."""
    rid = resolve_recipient(recipient_id)
    if not rid:
        return _err("no_recipient", "No customer selected: pass recipient_id.")
    owner = is_owner_turn()
    role = "owner" if owner else "agent"
    label, source = None, None
    if code:
        row = catalog.get(code)
        if not row:
            return _err("unknown_product", f"No product with code '{code}'. Use a code from csv_read_rows.")
        source = catalog.image_source(row)
        label = f"{row['name']} ({row['code']})"
        if not source:
            return _err("no_image", f"Product {row['code']} has no picture in the image folder; describe it in text instead.")
    elif image_url and owner:
        if not _is_public(image_url):
            return _err("url_not_allowed", "The image URL must be a public http(s) address.")
        source, label = ("url", image_url), image_url
    else:
        return _err("missing_code", "Pass the product code of the picture to send.")

    if caption:
        send_text(rid, caption, record=False)
    kind, ref = source
    method, last = kind, None
    try:
        if kind == "file":
            with open(ref, "rb") as f:
                blob = f.read()
            r = _post_upload(rid, blob, mimetypes.guess_type(ref)[0] or "image/jpeg")
            data = r.json()
            if _failed(data, r):
                return _err("send_failed", (data.get("error") or {}).get("message") or data)
        else:
            try:
                r = _post_url(rid, ref)
                data = r.json()
                if _failed(data, r):
                    last = (data.get("error") or {}).get("message") or str(data)
                    raise RuntimeError(last)
            except Exception as first:
                method = "upload"
                blob, ctype = _download(ref)
                r = _post_upload(rid, blob, ctype)
                data = r.json()
                if _failed(data, r):
                    return _err("send_failed", f"Facebook could not fetch the URL ({last or first}); upload also failed: "
                                f"{(data.get('error') or {}).get('message') or data}")
    except Exception as e:
        return _err("send_failed", e)
    append_message(rid, role, f"[image sent] {label} {(caption or '').strip()}".strip())
    if owner:
        set_active(rid)
    return _ok(method, data, product=label)
