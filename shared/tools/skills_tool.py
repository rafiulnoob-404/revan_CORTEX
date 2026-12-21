"""Skill mode: <skills root>/<name>/skill.md files (front matter name + short description, body loaded on demand).
Roots: shared/skills/ plus the skills folder of every module (shared/modules.py)."""
import re

from shared import modules
from shared.settings import settings
from .base import ToolError, obj, ok_schema, tool

_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,48}$")
MAX_DESC = 240


def _parse(text: str):
    m = re.match(r"^---\s*\n(.*?)\n---\s*\n?(.*)$", text, re.S)
    if not m:
        return {}, text
    meta = {}
    for line in m.group(1).splitlines():
        k, sep, v = line.partition(":")
        if sep:
            meta[k.strip().lower()] = v.strip()
    return meta, m.group(2)


def _short(desc: str) -> str:
    lines = [ln.strip() for ln in desc.splitlines() if ln.strip()][:2]
    return " ".join(lines)[:MAX_DESC]


def _roots() -> list:
    return [settings.skills, *modules.skill_dirs()]


def skill_index() -> list:
    """(name, folder, short description); the folder is unique across all roots (first root wins)."""
    out, seen = [], set()
    for root in _roots():
        if not root.is_dir():
            continue
        for d in sorted(root.iterdir()):
            f = d / "skill.md"
            if d.is_dir() and not d.name.startswith(("_", ".")) and f.is_file() and d.name not in seen:
                seen.add(d.name)
                meta, _ = _parse(f.read_text(encoding="utf-8", errors="replace"))
                out.append((meta.get("name") or d.name, d.name, _short(meta.get("description", ""))))
    return out


def _skill_file(folder: str):
    return next((r / folder / "skill.md" for r in _roots() if (r / folder / "skill.md").is_file()), None)


def index_text() -> str:
    items = skill_index()
    return "\n".join(f"- {n}: {d}" for n, _, d in items) if items else "(no skills installed)"


@tool(
    "list_skills",
    "List installed skills with a one or two line description each. Returns JSON.",
    obj({"query": {"type": ["string", "null"], "maxLength": 100,
                   "description": "Case-insensitive text to filter by name/description, or null for all skills."}}),
    ok_schema({"skills": {"type": "array", "items": obj({
        "name": {"type": "string"}, "folder": {"type": "string"}, "description": {"type": "string"},
    })}}),
)
def list_skills(query: str | None = None) -> dict:
    q = (query or "").strip().lower()
    return {"ok": True, "skills": [{"name": n, "folder": f, "description": d}
                                   for n, f, d in skill_index() if not q or q in f"{n} {d}".lower()]}


@tool(
    "read_skill",
    "Load the full instructions of one skill by name (see list_skills). Returns JSON with the skill text in `content`.",
    obj({"name": {"type": "string", "minLength": 1, "maxLength": 100, "description": "Skill name or folder."}}),
    ok_schema({"name": {"type": "string"}, "content": {"type": "string"}}),
)
def read_skill(name: str) -> dict:
    key = next((folder for n, folder, _ in skill_index() if name in (n, folder)), None)
    if key is None or not _NAME.match(key):
        raise ToolError("unknown_skill", f"unknown skill '{name}'. Available:\n{index_text()}")
    _, body = _parse(_skill_file(key).read_text(encoding="utf-8", errors="replace"))
    return {"ok": True, "name": key, "content": body.strip()}
