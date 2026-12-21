"""
fb_page_tools.py — the Facebook Page itself (owner only): scroll the feed, read posts and comments, publish, comment.

Graph API permissions the Page access token needs: pages_read_engagement (feed, comments), pages_manage_posts (new posts),
pages_manage_engagement (comments, replies). A missing permission comes back as a clear error naming it.
"""
import json
import mimetypes

import requests

from shared.tools.base import ToolError, obj, tool

from business import catalog
from business.tools.fb_common import FB_PAGE_ACCESS_TOKEN, FB_PAGE_ID, GRAPH_URL, is_owner_turn

_PAGE = {"id": FB_PAGE_ID or None}
POST_FIELDS = ("id,message,story,created_time,permalink_url,full_picture,from{name,id},"
               "comments.summary(true).limit(0),reactions.summary(true).limit(0)")
COMMENT_FIELDS = "id,message,from{name,id},created_time,comment_count,like_count,permalink_url"
MAX_TEXT = 5000


def _owner():
    if not is_owner_turn():
        raise ToolError("owner_only", "Page posts and comments are available to the owner only")


def _graph(method: str, path: str, need: str, **kw) -> dict:
    """One Graph call; Facebook errors become ToolError with a hint about the permission that is probably missing."""
    try:
        r = requests.request(method, f"{GRAPH_URL}/{path}", params={"access_token": FB_PAGE_ACCESS_TOKEN, **kw.pop("params", {})},
                             timeout=25, **kw)
        data = r.json()
    except Exception as e:
        raise ToolError("facebook_unreachable", str(e))
    err = data.get("error") if isinstance(data, dict) else None
    if err or not getattr(r, "ok", True):
        msg = (err or {}).get("message") or str(data)
        hint = f" (the Page token probably lacks permission {need})" if (err or {}).get("code") in (10, 200, 283, 299) else ""
        raise ToolError("facebook_error", f"{msg[:300]}{hint}")
    return data


def page_id() -> str:
    if not _PAGE["id"]:
        _PAGE["id"] = _graph("GET", "me", "pages_read_engagement", params={"fields": "id,name"})["id"]
    return _PAGE["id"]


def _count(node) -> int:
    return int(((node or {}).get("summary") or {}).get("total_count") or 0)


def _cursor(data: dict):
    paging = data.get("paging") or {}
    return (paging.get("cursors") or {}).get("after") if paging.get("next") else None


def _clip(t, n=MAX_TEXT) -> str:
    return " ".join(str(t or "").split())[:n]


@tool(
    name="fb_get_feed",
    description=(
        "OWNER ONLY. Scroll the Page's feed, newest first. Returns up to 10 posts (id, time, text, link, picture, comment "
        "and reaction counts) and next_after: pass it as `after` to scroll further down; null means the end."
    ),
    input_schema=obj({
        "limit": {"type": ["integer", "null"], "description": "Posts to return, 1-10 (default 5)"},
        "after": {"type": ["string", "null"], "description": "next_after from the previous call; null for the newest posts"},
    }),
)
def fb_get_feed(limit=None, after=None):
    _owner()
    params = {"fields": POST_FIELDS, "limit": max(1, min(int(limit or 5), 10))}
    if after:
        params["after"] = after
    d = _graph("GET", f"{page_id()}/feed", "pages_read_engagement", params=params)
    posts = [{"id": p.get("id"), "time": p.get("created_time"), "author": (p.get("from") or {}).get("name"),
              "text": _clip(p.get("message") or p.get("story")), "link": p.get("permalink_url"), "picture": p.get("full_picture"),
              "comments": _count(p.get("comments")), "reactions": _count(p.get("reactions"))} for p in d.get("data", [])]
    return {"ok": True, "posts": posts, "next_after": _cursor(d)}


@tool(
    name="fb_get_comments",
    description=(
        "OWNER ONLY. Read the comments under a post (post_id from fb_get_feed) or the replies under a comment (its id), "
        "oldest first. Returns up to 25 and next_after to continue."
    ),
    input_schema=obj({
        "target_id": {"type": "string", "description": "Post id or comment id"},
        "limit": {"type": ["integer", "null"], "description": "Comments to return, 1-25 (default 10)"},
        "after": {"type": ["string", "null"], "description": "next_after from the previous call"},
    }),
)
def fb_get_comments(target_id, limit=None, after=None):
    _owner()
    params = {"fields": COMMENT_FIELDS, "limit": max(1, min(int(limit or 10), 25)), "order": "chronological"}
    if after:
        params["after"] = after
    d = _graph("GET", f"{target_id}/comments", "pages_read_engagement", params=params)
    out = [{"id": c.get("id"), "time": c.get("created_time"), "author": (c.get("from") or {}).get("name"),
            "text": _clip(c.get("message"), 1000), "replies": c.get("comment_count", 0), "likes": c.get("like_count", 0)}
           for c in d.get("data", [])]
    return {"ok": True, "target_id": target_id, "comments": out, "next_after": _cursor(d)}


@tool(
    name="fb_create_post",
    description=(
        "OWNER ONLY. Publish a post on the Page. Pass the exact text. Pass a product `code` to attach that product's "
        "picture from the image folder, or `link` to share a URL. This is public: publish only when the owner asked for it."
    ),
    input_schema=obj({
        "message": {"type": "string", "description": "Post text, exactly as it should appear"},
        "code": {"type": ["string", "null"], "description": "Product code whose picture to attach"},
        "link": {"type": ["string", "null"], "description": "URL to share, optional"},
    }),
)
def fb_create_post(message, code=None, link=None):
    _owner()
    text = str(message or "").strip()
    if not text or len(text) > MAX_TEXT:
        raise ToolError("invalid_message", f"the post text must be 1-{MAX_TEXT} characters")
    pid = page_id()
    if code:
        row = catalog.get(code)
        src = catalog.image_source(row) if row else None
        if not row:
            raise ToolError("unknown_product", f"no product with code '{code}'")
        if not src:
            raise ToolError("no_image", f"product {row['code']} has no picture in the image folder")
        kind, ref = src
        if kind == "file":
            with open(ref, "rb") as f:
                d = _graph("POST", f"{pid}/photos", "pages_manage_posts", data={"caption": text, "published": "true"},
                           files={"source": (ref.rsplit("/", 1)[-1], f.read(), mimetypes.guess_type(ref)[0] or "image/jpeg")})
        else:
            d = _graph("POST", f"{pid}/photos", "pages_manage_posts", data={"caption": text, "url": ref, "published": "true"})
        post_id = d.get("post_id") or d.get("id")
    else:
        body = {"message": text}
        if link:
            body["link"] = link
        d = _graph("POST", f"{pid}/feed", "pages_manage_posts", data=body)
        post_id = d.get("id")
    return {"ok": True, "post_id": post_id, "link": f"https://www.facebook.com/{post_id}"}


@tool(
    name="fb_comment",
    description=(
        "OWNER ONLY. Comment on a post (post_id) or reply to a comment (comment id) as the Page. Public: use only when "
        "the owner asked for it, with the exact text."
    ),
    input_schema=obj({
        "target_id": {"type": "string", "description": "Post id or comment id to answer"},
        "message": {"type": "string", "description": "Comment text"},
    }),
)
def fb_comment(target_id, message):
    _owner()
    text = str(message or "").strip()
    if not text or len(text) > 8000:
        raise ToolError("invalid_message", "the comment must be 1-8000 characters")
    d = _graph("POST", f"{target_id}/comments", "pages_manage_engagement", data={"message": text})
    return {"ok": True, "comment_id": d.get("id")}
