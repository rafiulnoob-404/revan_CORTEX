"""websearch tool (sync): Google search via Playwright, strict schema, JSON output.

Headless first; on a captcha/consent page, relaunch headed and give a human
60 s to solve it. Titles and links are returned exactly as Google shows them.
"""
from __future__ import annotations

import os
import random
import threading
from urllib.parse import quote_plus

from playwright.sync_api import sync_playwright

from .base import ToolError, error_result, first_line, tool, with_error

NAME = "websearch"
DESCRIPTION = (
    "Search Google. Returns JSON: the AI Overview text (null if none) and a list of "
    "result titles and links, exactly as Google shows them."
)

INPUT_SCHEMA = {
    "type": "object",
    "properties": {
        "query": {"type": "string", "minLength": 1, "maxLength": 500,
                  "description": "Search query"},
        "max_search": {"type": "integer", "minimum": 1, "maximum": 10,
                       "description": "Number of results to return (1 to 10)"},
    },
    "required": ["query", "max_search"],
    "additionalProperties": False,
}

OUTPUT_SCHEMA = with_error({
    "type": "object",
    "properties": {
        "ok": {"type": "boolean", "const": True},
        "query": {"type": "string"},
        "ai_overview": {"type": ["string", "null"]},
        "result_count": {"type": "integer", "minimum": 0, "maximum": 10},
        "results": {
            "type": "array",
            "maxItems": 10,
            "items": {
                "type": "object",
                "properties": {
                    "position": {"type": "integer", "minimum": 1},
                    "title": {"type": "string"},
                    "link": {"type": "string"},
                },
                "required": ["position", "title", "link"],
                "additionalProperties": False,
            },
        },
    },
    "required": ["ok", "query", "ai_overview", "result_count", "results"],
    "additionalProperties": False,
})

PROFILE_DIR = (
    os.environ.get("GOOGLE_SEARCH_PROFILE_DIR")
    or os.environ.get("PROFILE_DIR")
    or os.path.join(os.path.expanduser("~"), ".local", "share", "persistent-chromium-profile")
)

MANUAL_VERIFICATION_WAIT_S = 60
_POLL_S = 2
AI_OVERVIEW_WAIT_S = 6

_search_lock = threading.Lock()  # one search at a time (shared Chromium profile)

_VERIFICATION_MARKERS = (
    "our systems have detected unusual traffic",
    "unusual traffic from your computer network",
    "sorry, but your computer or network may be sending automated queries",
)
_CONSENT_MARKERS = ("before you continue to google", "before you continue")
_CONSENT_BUTTON_SELECTORS = (
    "#L2AGLb",
    "button:has-text('Accept all')",
    "button:has-text('I agree')",
    "button:has-text('Reject all')",
    "div[role='button']:has-text('Accept all')",
)

_RESULT_EXTRACT_JS = """
() => {
    const out = [];
    document.querySelectorAll('h3').forEach(h3 => {
        if (h3.closest('[data-subtree="aimc"]')) return;
        let a = h3.closest('a');
        if (!a) {
            let node = h3.parentElement;
            for (let i = 0; i < 4 && node && !a; i++) {
                a = node.querySelector('a[href]');
                node = node.parentElement;
            }
        }
        const title = (h3.innerText || '').trim();
        if (a && a.href && title) out.push({title, link: a.href});
    });
    return out;
}
"""

_AI_OVERVIEW_EXTRACT_JS = """
() => {
    const el = document.querySelector('div[data-subtree="aimc"]');
    if (!el) return null;
    const text = (el.innerText || '').trim();
    return text || null;
}
"""


def _try_dismiss_consent(page) -> None:
    for selector in _CONSENT_BUTTON_SELECTORS:
        try:
            locator = page.locator(selector).first
            if locator.count() > 0 and locator.is_visible(timeout=1_000):
                locator.click(timeout=3_000)
                page.wait_for_timeout(1_500)
                return
        except Exception:
            continue


def _page_has_verification(page) -> bool:
    body = page.locator("body").inner_text(timeout=10_000).lower()
    return (
        any(m in body for m in _VERIFICATION_MARKERS)
        or any(m in body for m in _CONSENT_MARKERS)
        or "consent.google.com" in page.url
    )


def _wait_until_resolved(page) -> None:
    waited = 0
    while waited < MANUAL_VERIFICATION_WAIT_S:
        page.wait_for_timeout(_POLL_S * 1000)
        waited += _POLL_S
        if not _page_has_verification(page):
            return


def _search_once(query: str, *, headless: bool, max_search: int,
                 allow_manual_verification: bool) -> dict:
    with sync_playwright() as p:
        os.makedirs(PROFILE_DIR, exist_ok=True)
        context = p.chromium.launch_persistent_context(
            PROFILE_DIR, headless=headless, locale="en-US"
        )
        try:
            page = context.pages[0] if context.pages else context.new_page()
            page.goto(
                "https://www.google.com/search?q=" + quote_plus(query),
                wait_until="domcontentloaded",
                timeout=45_000,
            )
            page.wait_for_timeout(random.randint(2_000, 4_000))
            _try_dismiss_consent(page)

            if _page_has_verification(page):
                if not allow_manual_verification:
                    raise ToolError("verification_required",
                                    "Google returned a verification page.")
                _wait_until_resolved(page)
                _try_dismiss_consent(page)
                if _page_has_verification(page):
                    raise ToolError(
                        "verification_timeout",
                        f"Verification page still present after the "
                        f"{MANUAL_VERIFICATION_WAIT_S}s manual-solve window.",
                    )

            page.wait_for_timeout(AI_OVERVIEW_WAIT_S * 1000)
            ai_overview = page.evaluate(_AI_OVERVIEW_EXTRACT_JS)
            raw = page.evaluate(_RESULT_EXTRACT_JS)
            return {"ai_overview": ai_overview, "results": raw[:max_search]}
        finally:
            context.close()


def run(args: dict) -> dict:
    query = args["query"].strip()
    max_search = args["max_search"]
    if not query:
        return error_result("invalid_arguments", "Search query is empty.")

    with _search_lock:
        try:
            data = _search_once(query, headless=True, max_search=max_search,
                                allow_manual_verification=False)
        except Exception:
            try:
                data = _search_once(query, headless=False, max_search=max_search,
                                    allow_manual_verification=True)
            except ToolError as e:
                return error_result(e.code, e.message)
            except Exception as e:
                return error_result("search_failed", first_line(e))

    results = [
        {"position": i, "title": r["title"], "link": r["link"]}
        for i, r in enumerate(data["results"], 1)
    ]
    return {
        "ok": True,
        "query": query,
        "ai_overview": data["ai_overview"],
        "result_count": len(results),
        "results": results,
    }


@tool(NAME, DESCRIPTION, INPUT_SCHEMA, OUTPUT_SCHEMA)
def websearch(query: str, max_search: int = 10, ctx=None) -> dict:
    return run({"query": query, "max_search": max_search})
