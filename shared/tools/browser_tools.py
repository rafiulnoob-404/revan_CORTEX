"""Live browser tools (one persistent Chromium session across turns).

Thin registry layer over _browser_engine: navigate, interact, extract, capture+OCR,
inspect, configure, close. Large extracts are cached like scrape_url and read with searchcontent.
"""
from __future__ import annotations

import json
import time

from . import base
from ._browser_engine import TOOLS_SYNC as _E
from ._browser_engine import set_ocr_handler
from ._web_cache import content_id_for, write_cache
from .base import ToolError, error_result, first_line, obj, tool

INLINE_LIMIT = 2500
OCR_CHARS = 2000
_PATH_KEYS = ("path", "file", "file_path", "filepath", "image", "image_path", "source", "input")
_MODES = ["headed", "headless", None]
_FORMATS = ["markdown", "text", "html", "links", "tables", "pdf", None]
_ACTIONS = ["click", "fill", "select", "hover", "scroll", "press"]


def _adapt(res: dict) -> dict:
    if res.get("ok"):
        return res
    parts = [res.get("detail", ""), res.get("hint", "")]
    candidates = res.get("candidates")
    if candidates:
        parts.append("candidates: " + "; ".join(
            f'{c["index"]}:{c["tag"]} "{c["text"]}"' for c in candidates))
    message = " ".join(p for p in parts if p)[:600] or "browser error"
    return error_result(str(res.get("error", "error")), message)


def _ocr_via_registry(path: str) -> str:
    entry = base._REGISTRY.get("ocr")
    if entry is None:
        raise RuntimeError("ocr tool is not registered")
    names = entry["input_schema"].get("properties", {})
    key = next((k for k in _PATH_KEYS if k in names), None)
    if key is None:
        raise RuntimeError("ocr tool has no recognizable path argument")
    data = json.loads(base.dispatch("ocr", {key: path}))
    if not data.get("ok"):
        raise RuntimeError((data.get("error") or {}).get("message", "ocr failed"))
    for field in ("text", "content", "ocr_text", "result"):
        if isinstance(data.get(field), str):
            return data[field]
    return json.dumps({k: v for k, v in data.items() if k != "ok"}, ensure_ascii=False)


set_ocr_handler(_ocr_via_registry)


def _table_md(table: dict) -> str:
    rows = ([table["headers"]] if table["headers"] else []) + table["rows"]
    return "\n".join("| " + " | ".join(r) + " |" for r in rows)


def _deliver(url: str, selector, fmt: str, text: str, **extra) -> dict:
    if len(text) <= INLINE_LIMIT:
        return {"ok": True, "url": url, "format": fmt, "length_chars": len(text),
                "content": text, **extra}
    cid = content_id_for(url, selector, f"live-{time.time_ns()}")
    entry = {"requested_url": url, "final_url": url, "title": "", "markdown": text,
             "fetched_at": int(time.time())}
    try:
        write_cache(cid, entry)
    except OSError as e:
        raise ToolError("cache_write_failed", first_line(e))
    return {"ok": True, "url": url, "format": fmt, "length_chars": len(text),
            "content_id": cid, "preview": text[:500].strip(), **extra}


@tool(
    "browser_navigate",
    "Open a URL in the persistent live browser; keeps tabs, cookies and login state.",
    obj({
        "url": {"type": "string", "minLength": 3, "maxLength": 2048},
        "mode": {"type": ["string", "null"], "enum": _MODES},
        "new_tab": {"type": ["boolean", "null"]},
    }),
)
def browser_navigate(url: str, mode: str | None = None, new_tab: bool | None = None) -> dict:
    return _adapt(_E["browser_navigate"](url=url, mode=mode, new_tab=bool(new_tab)))


@tool(
    "browser_interact",
    "Act on the live page: click, fill, select, hover, scroll or press.",
    obj({
        "action": {"type": "string", "enum": _ACTIONS},
        "selector": {"type": ["string", "null"], "maxLength": 300},
        "target_text": {"type": ["string", "null"], "maxLength": 200},
        "text": {"type": ["string", "null"], "maxLength": 2000},
        "key": {"type": ["string", "null"], "maxLength": 40},
        "role": {"type": ["string", "null"], "maxLength": 40},
        "index": {"type": ["integer", "null"], "minimum": 0, "maximum": 50},
    }),
)
def browser_interact(action: str, selector: str | None = None, target_text: str | None = None,
                     text: str | None = None, key: str | None = None, role: str | None = None,
                     index: int | None = None) -> dict:
    return _adapt(_E["browser_interact"](
        action=action, selector=selector, target_text=target_text,
        text=text, key=key, role=role, index=index))


@tool(
    "browser_extract",
    "Read the live page as markdown, text, html, links or tables, or save it as PDF.",
    obj({
        "format": {"type": ["string", "null"], "enum": _FORMATS},
        "selector": {"type": ["string", "null"], "maxLength": 300},
    }),
)
def browser_extract(format: str | None = None, selector: str | None = None) -> dict:
    fmt = format or "markdown"
    res = _E["browser_extract"](format=fmt, selector=selector, max_chars=2_000_000)
    if not res.get("ok"):
        return _adapt(res)
    if fmt == "pdf":
        return {"ok": True, "url": res["url"], "path": res["path"], "source": res["source"]}
    content = res["content"]
    extra = {}
    if fmt == "links":
        text = "\n".join(f'{l["text"] or "-"} | {l["href"]}' for l in content)
        extra["total"] = res["total"]
    elif fmt == "tables":
        text = "\n\n".join(_table_md(t) for t in content)
        extra["total"] = res["total"]
    else:
        text = content
    return _deliver(res["url"], selector, fmt, text, **extra)


@tool(
    "browser_capture_and_ocr",
    "Screenshot the live page, full page or one element, and OCR it.",
    obj({
        "selector": {"type": ["string", "null"], "maxLength": 300},
        "full_page": {"type": ["boolean", "null"]},
        "ocr": {"type": ["boolean", "null"]},
    }),
)
def browser_capture_and_ocr(selector: str | None = None, full_page: bool | None = None,
                            ocr: bool | None = None) -> dict:
    res = _E["browser_capture_and_ocr"](
        selector=selector, full_page=bool(full_page),
        ocr=True if ocr is None else bool(ocr), max_chars=OCR_CHARS)
    if "ocr_error" in res:
        res["hint"] = "Call the ocr tool with the image path."
    return _adapt(res)


@tool(
    "browser_inspect_elements",
    "List visible buttons, inputs and links as [N] lines; use selector '@N' afterwards.",
    obj({
        "max_items": {"type": ["integer", "null"], "minimum": 1, "maximum": 150},
        "viewport_only": {"type": ["boolean", "null"]},
    }),
)
def browser_inspect_elements(max_items: int | None = None, viewport_only: bool | None = None) -> dict:
    return _adapt(_E["browser_inspect_elements"](
        max_items=40 if max_items is None else max_items,
        viewport_only=True if viewport_only is None else viewport_only))


@tool(
    "browser_configure",
    "Switch headed/headless without losing the session; block media or images.",
    obj({
        "mode": {"type": ["string", "null"], "enum": _MODES},
        "block_media": {"type": ["boolean", "null"]},
        "block_images": {"type": ["boolean", "null"]},
    }),
)
def browser_configure(mode: str | None = None, block_media: bool | None = None,
                      block_images: bool | None = None) -> dict:
    return _adapt(_E["browser_configure"](
        mode=mode, block_media=block_media, block_images=block_images))


@tool(
    "browser_close",
    "Close the live browser session. Only when the user asks.",
    obj({}),
)
def browser_close() -> dict:
    return _adapt(_E["browser_close"]())
