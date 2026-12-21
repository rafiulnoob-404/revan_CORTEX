#!/usr/bin/env python3
"""Migrate prompts, tests, module.json and structure.txt to the merged tool names.

Run from the agent repo root:
    python migrate_merged_tools.py
    python migrate_merged_tools.py --root /path/to/agent

Creates a .pre_merged_tools.bak backup beside each changed file (only once).
The script deliberately preserves the negative test that fb_get_orders is not
registered; customer order access is now checked through csv_read_rows.
"""
from __future__ import annotations

import argparse
import json
import re
import shutil
from pathlib import Path


def backup(path: Path) -> None:
    bak = path.with_name(path.name + ".pre_merged_tools.bak")
    if not bak.exists():
        shutil.copy2(path, bak)


def save(path: Path, old: str, new: str) -> bool:
    if old == new:
        return False
    backup(path)
    path.write_text(new, encoding="utf-8")
    print(f"updated: {path}")
    return True


def update_business_prompt(root: Path) -> None:
    path = root / "business/prompt.md"
    if not path.exists():
        print(f"skip (not found): {path}")
        return
    old = path.read_text(encoding="utf-8")
    new_line = (
        "Tools: `fb_read_rules`, `csv_read_rows` (products: search with `query` or page rows; "
        "owner orders: filter by status/PSID), `fb_send_reply`, `fb_send_image` (product `code`), "
        "`get_customer_memory`, `get_recent_chats` (limit 0 = all), `update_customer_memory`, `place_order`. "
        "Owner only: `fb_get_status`, `find_customer`, `set_customer_terms`, `fb_get_feed`, `fb_get_comments`, "
        "`fb_create_post`, `fb_comment`, `fb_set_order_status`. `ocr` reads images/PDFs and supports owner barcode lookup. "
        "Data: `business/data/` (products/, orders/orders.csv, customers/<psid>.md, config/)."
    )
    lines = old.splitlines()
    hits = [i for i, line in enumerate(lines) if line.lstrip().startswith("Tools:")]
    if hits:
        lines[hits[0]] = new_line
        # If the old tool list wrapped onto immediately following lines, leave those
        # lines alone rather than risking deletion of unrelated prompt content.
        new = "\n".join(lines) + ("\n" if old.endswith("\n") else "")
    else:
        new = old
        for before, after in (
            ("fb_search_products", "csv_read_rows (table=products, query=...)"),
            ("fb_get_chat", "get_recent_chats"),
            ("fb_get_orders", "csv_read_rows (table=orders, status/PSID filters)"),
            ("scan_image", "ocr"),
        ):
            new = new.replace(before, after)
    save(path, old, new)


def update_orion_prompt(root: Path) -> None:
    path = root / "orion/prompt.md"
    if not path.exists():
        print(f"skip (not found): {path}")
        return
    old = path.read_text(encoding="utf-8")
    new = old.replace("fb_get_chat", "get_recent_chats")
    new = new.replace("fb_search_products", 'csv_read_rows(table="products", query=...)')
    new = new.replace("fb_get_orders", 'csv_read_rows(table="orders", status=...)')
    new = new.replace("scan_image", "ocr")
    new = new.replace(
        "a thread: get_recent_chats;",
        "a thread: get_recent_chats (use limit=0 for full history);",
    )
    save(path, old, new)


def update_business_imports(root: Path) -> None:
    """Remove imports of functions that no longer exist as registered tools."""
    path = root / "business/tools/__init__.py"
    if not path.exists():
        print(f"skip (not found): {path}")
        return
    old = path.read_text(encoding="utf-8")
    lines = old.splitlines(keepends=True)
    out = []
    for line in lines:
        if "from .order_tools import" in line:
            line = re.sub(r"\bfb_get_orders\s*,\s*", "", line)
            line = re.sub(r",\s*fb_get_orders\b", "", line)
        if "from .csv_tools import" in line:
            line = re.sub(r"\bscan_image\s*,\s*", "", line)
            line = re.sub(r",\s*scan_image\b", "", line)
            if re.search(r"from \.csv_tools import\s*(?:#.*)?$", line.strip()):
                continue
        out.append(line)
    new = "".join(out)
    save(path, old, new)


def update_module_json(root: Path) -> None:
    path = root / "business/module.json"
    if not path.exists():
        print(f"skip (not found): {path}")
        return
    old = path.read_text(encoding="utf-8")
    data = json.loads(old)
    tools = data.get("customer_tools", [])
    removed = {"fb_search_products", "fb_get_chat", "fb_get_orders", "scan_image"}
    tools = [name for name in tools if name not in removed]
    for name in ("csv_read_rows", "ocr"):
        if name not in tools:
            tools.append(name)
    data["customer_tools"] = tools
    new = json.dumps(data, ensure_ascii=False, indent=2) + "\n"
    save(path, old, new)


def update_structure(root: Path) -> None:
    path = root / "structure.txt"
    if not path.exists():
        print(f"skip (not found): {path}")
        return
    old = path.read_text(encoding="utf-8")
    pattern = re.compile(
        r"(?m)^\|\s+\|-- tools/\s+fb_common\.py \+ fb_read_rules.*\n"
        r"^\|\s+\|\s+fb_get_status, fb_get_chat, customer_memory\.py, order_tools\.py, csv_tools\.py \(csv_read_rows,\n"
        r"^\|\s+\|\s+scan_image\), fb_page_tools\.py \(feed, comments, posts: owner only\)"
    )
    replacement = (
        "|   |-- tools/           fb_common.py + fb_read_rules, fb_send_reply, fb_send_image, fb_get_status,\n"
        "|   |                    customer_memory.py (get_customer_memory, get_recent_chats), order_tools.py,\n"
        "|   |                    csv_tools.py (csv_read_rows: product search/CSV, owner orders), fb_page_tools.py\n"
        "|   |                    (feed, comments, posts: owner only)"
    )
    new, count = pattern.subn(replacement, old)
    if count == 0:
        print(f"unchanged (old tool-list block not found): {path}")
        return
    save(path, old, new)


def update_tests(root: Path) -> None:
    path = root / "tests/replay_logs.py"
    if not path.exists():
        print(f"skip (not found): {path}")
        return
    old = path.read_text(encoding="utf-8")
    new = old

    # Chat history now uses the merged recent-chat tool; its result uses count.
    new = new.replace('dispatch("fb_get_chat",', 'dispatch("get_recent_chats",')
    new = new.replace('"fb_get_chat:', '"get_recent_chats:')
    new = new.replace('fb["shown"]', 'fb["count"]')
    # The merged tool now accepts limit (1..200; 0 means all), not the old n (5..10).
    new = re.sub(r'(call\("get_recent_chats",\s*)n=', r'\1limit=', new)
    old_clamp = (
        'check("get_recent_chats clamps n to 5-10", '
        'call("get_recent_chats", limit=1)["count"] == 5 and '
        'call("get_recent_chats", limit=99)["count"] == 10)'
    )
    new_clamp = (
        'check("get_recent_chats clamps limit to 1-200", '
        'call("get_recent_chats", limit=1)["count"] <= 1 and '
        'call("get_recent_chats", limit=201)["count"] <= 200)'
    )
    new = new.replace(old_clamp, new_clamp)

    # Customer order attempt: csv_read_rows remains available for products,
    # but the orders table must still reject customer turns with owner_only.
    new = re.sub(
        r'call\("fb_get_orders",\s*status=None,\s*limit=None\)',
        'call("csv_read_rows", table="orders", start_row=None, count=None, '
        'query=None, status=None, psid=None)',
        new,
    )

    # Owner order-list test; the consolidated tool returns CSV rows, not `orders`.
    new = re.sub(
        r'lst\s*=\s*call\("fb_get_orders",\s*status="new",\s*limit=None\)',
        'lst = call("csv_read_rows", table="orders", start_row=1, count=25, '
        'query=None, status="new", psid=None)',
        new,
    )
    new = new.replace('lst["orders"]', 'lst["rows"]')

    # Product searches are now query-mode CSV reads. All non-table fields may be
    # omitted by dispatch, but passing the paging arguments keeps tests explicit.
    for query in ("keyboard", "watch"):
        before = f'dispatch("fb_search_products", {{"query": "{query}"}})'
        after = (
            'dispatch("csv_read_rows", {"table": "products", "start_row": 1, '
            f'"count": 25, "query": "{query}"}})'
        )
        new = new.replace(before, after)

    if new == old:
        print(f"unchanged (no recognized old test calls): {path}")
    else:
        save(path, old, new)
        if 'dispatch("fb_search_products"' in new or 'dispatch("fb_get_chat"' in new:
            print("warning: some old test call patterns remain; review replay_logs.py")
        if 'call("fb_get_orders"' in new:
            print("warning: some old order-test calls remain; review replay_logs.py")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path.cwd(), help="agent repository root")
    args = parser.parse_args()
    root = args.root.resolve()
    print(f"repo root: {root}")
    update_module_json(root)
    update_business_imports(root)
    update_business_prompt(root)
    update_orion_prompt(root)
    update_tests(root)
    update_structure(root)
    print("Done. Review the diff and run: python tests/replay_logs.py")


if __name__ == "__main__":
    main()
