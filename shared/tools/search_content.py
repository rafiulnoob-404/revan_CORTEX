"""searchcontent tool (sync): keyword search inside a page cached by scrape_url."""
from __future__ import annotations

from ._web_cache import CONTENT_ID_PATTERN, read_cache
from .base import error_result, first_line, tool, with_error

NAME = "searchcontent"
DESCRIPTION = (
    "Case-insensitive keyword search inside a page cached by scrape_url. Returns JSON "
    "with matching lines plus surrounding context (overlapping windows merged) instead "
    "of the whole page."
)

INPUT_SCHEMA = {
    "type": "object",
    "properties": {
        "content_id": {"type": "string", "pattern": CONTENT_ID_PATTERN,
                       "description": "content_id returned by scrape_url"},
        "keyword": {"type": "string", "minLength": 1, "maxLength": 200,
                    "description": "Keyword or phrase to search for"},
        "context_lines": {"type": ["integer", "null"], "minimum": 0, "maximum": 50,
                          "description": "Lines of context before/after each match (null = 5)"},
        "max_matches": {"type": ["integer", "null"], "minimum": 1, "maximum": 100,
                        "description": "Maximum number of matching lines to return (null = 20)"},
    },
    "required": ["content_id", "keyword", "context_lines", "max_matches"],
    "additionalProperties": False,
}

OUTPUT_SCHEMA = with_error({
    "type": "object",
    "properties": {
        "ok": {"type": "boolean", "const": True},
        "content_id": {"type": "string", "pattern": CONTENT_ID_PATTERN},
        "url": {"type": "string"},
        "keyword": {"type": "string"},
        "total_match_lines": {"type": "integer", "minimum": 0},
        "returned_match_lines": {"type": "integer", "minimum": 0},
        "truncated": {"type": "boolean"},
        "matches": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "match_lines": {"type": "array", "items": {"type": "integer", "minimum": 1}},
                    "start_line": {"type": "integer", "minimum": 1},
                    "end_line": {"type": "integer", "minimum": 1},
                    "text": {"type": "string"},
                },
                "required": ["match_lines", "start_line", "end_line", "text"],
                "additionalProperties": False,
            },
        },
    },
    "required": ["ok", "content_id", "url", "keyword", "total_match_lines",
                 "returned_match_lines", "truncated", "matches"],
    "additionalProperties": False,
})


def run(args: dict) -> dict:
    cid = args["content_id"]
    keyword = args["keyword"].strip()
    ctx = args["context_lines"]
    max_matches = args["max_matches"]
    if not keyword:
        return error_result("invalid_arguments", "keyword is empty.")

    try:
        entry = read_cache(cid)
    except (OSError, ValueError) as e:
        return error_result("cache_read_failed", first_line(e))
    if entry is None:
        return error_result("content_not_found",
                            f"No cached content for content_id={cid}. Run scrape_url first.")

    lines = entry["markdown"].splitlines()
    kw = keyword.lower()
    hits = [i for i, line in enumerate(lines) if kw in line.lower()]
    selected = hits[:max_matches]

    windows: list[list] = []  # [start, end, [1-based match lines]]
    for i in selected:
        s, e = max(0, i - ctx), min(len(lines) - 1, i + ctx)
        if windows and s <= windows[-1][1] + 1:
            windows[-1][1] = max(windows[-1][1], e)
            windows[-1][2].append(i + 1)
        else:
            windows.append([s, e, [i + 1]])

    return {
        "ok": True,
        "content_id": cid,
        "url": entry["final_url"],
        "keyword": keyword,
        "total_match_lines": len(hits),
        "returned_match_lines": len(selected),
        "truncated": len(hits) > len(selected),
        "matches": [
            {"match_lines": m, "start_line": s + 1, "end_line": e + 1,
             "text": "\n".join(lines[s:e + 1])}
            for s, e, m in windows
        ],
    }


@tool(NAME, DESCRIPTION, INPUT_SCHEMA, OUTPUT_SCHEMA)
def searchcontent(content_id: str, keyword: str, context_lines: int | None = None,
                  max_matches: int | None = None, ctx=None) -> dict:
    return run({
        "content_id": content_id,
        "keyword": keyword,
        "context_lines": 5 if context_lines is None else context_lines,
        "max_matches": 20 if max_matches is None else max_matches,
    })
