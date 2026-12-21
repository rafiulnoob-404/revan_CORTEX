"""Large inputs (codebases, PDFs, big files): checklist + chunked reading + per-chunk notes + final merge.
Raw chunks are cached on disk; the chat history keeps only the latest raw chunk plus short notes."""
import json
import re
import subprocess
from pathlib import Path

from shared.settings import settings
from .base import ToolError, obj, ok_schema, tool

_JOB = re.compile(r"^[A-Za-z0-9_-]{1,40}$")
_SKIP_DIRS = {".git", "node_modules", "__pycache__", ".venv", "venv", ".work", "dist", "build"}
MAX_CHUNK = 18000
MAX_FILE = 5_000_000
KIND_CHUNK = "large_chunk"          # "kind" of a large_read result; compact_history() looks for it
KIND_CLEARED = "large_chunk_cleared"

# ---------- JSON Schema pieces ----------
_JOB_PROP = {"type": "string", "pattern": "^[A-Za-z0-9_-]{1,40}$",
             "description": "Short job id (letters, digits, - or _)."}
_CHUNK_PROP = {"type": "integer", "minimum": 1, "description": "Chunk number, 1-based."}
_CHECKLIST = obj({
    "job": {"type": "string"},
    "source": {"type": "string"},
    "tokens": {"type": "integer", "minimum": 0},
    "chunks": {"type": "array", "items": obj({
        "id": {"type": "integer", "minimum": 1},
        "label": {"type": "string"},
        "noted": {"type": "boolean"},
    })},
    "merge_done": {"type": "boolean"},
    "ready_to_merge": {"type": "boolean"},
})


def _tokens(chars: int) -> int:
    return chars // 4


def _job_dir(ctx, job: str) -> Path:
    if not _JOB.match(job or ""):
        raise ToolError("invalid_job", "job must be 1-40 chars: letters, digits, _ or -")
    return Path(ctx.chat_dir) / ".work" / job


def _plan(d: Path) -> dict:
    f = d / "plan.json"
    if not f.is_file():
        raise ToolError("unknown_job", "unknown job: call large_open first")
    return json.loads(f.read_text(encoding="utf-8"))


def _save_plan(d: Path, plan: dict) -> None:
    (d / "plan.json").write_text(json.dumps(plan, ensure_ascii=False), encoding="utf-8")


def _note_file(d: Path, n: int) -> Path:
    return d / "notes" / f"{n:03d}.md"


def _checklist(d: Path, plan: dict) -> dict:
    """Writes checklist.md (human-readable copy) and returns the checklist as data."""
    n = len(plan["chunks"])
    chunks = [{"id": c["id"], "label": c["label"], "noted": _note_file(d, c["id"]).is_file()}
              for c in plan["chunks"]]
    done = all(c["noted"] for c in chunks)
    lines = [f"# Checklist: {plan['job']} ({plan['source']}) - {n} chunks, ~{plan['tokens']} tokens"]
    for c in chunks:
        lines.append(f"- [{'x' if c['noted'] else ' '}] {c['id']}. {c['label']}")
    lines.append(f"- [{'x' if plan.get('merged') else ' '}] {n + 1}. merge notes (large_merge){'' if done else ' - after all chunks'}")
    (d / "checklist.md").write_text("\n".join(lines), encoding="utf-8")
    return {"job": plan["job"], "source": plan["source"], "tokens": plan["tokens"], "chunks": chunks,
            "merge_done": bool(plan.get("merged")), "ready_to_merge": done}


def _inside_workspace(p: Path) -> bool:
    return p == settings.workspace or settings.workspace in p.parents


def _text_files(root: Path):
    for p in sorted(root.rglob("*")):
        rel = p.relative_to(root)
        if not p.is_file() or any(x in _SKIP_DIRS or x.startswith(".") for x in rel.parts) or p.stat().st_size > MAX_FILE:
            continue
        try:
            data = p.read_bytes()
        except OSError:
            continue
        if b"\x00" in data[:4096]:
            continue
        yield str(rel), data.decode("utf-8", errors="replace")


def _pdf_pages(p: Path):
    r = subprocess.run(["pdftotext", "-layout", str(p), "-"], capture_output=True, text=True)
    if r.returncode != 0:
        raise ToolError("pdf_read_failed",
                        f"pdftotext failed ({r.stderr.strip()[:200] or 'is poppler-utils installed?'})")
    pages = r.stdout.split("\f")
    if pages and not pages[-1].strip():
        pages.pop()
    for i, t in enumerate(pages, 1):
        yield f"page {i}", t


def _pieces(units, limit: int):
    """(label, text) units -> pieces no longer than `limit` characters (split by lines)."""
    for label, text in units:
        if len(text) <= limit:
            yield label, text
            continue
        buf, start, no = [], 1, 0
        size = 0
        for no, line in enumerate(text.splitlines(), 1):
            if size + len(line) + 1 > limit and buf:
                yield f"{label} lines {start}-{no - 1}", "\n".join(buf)
                buf, start, size = [], no, 0
            buf.append(line[:limit])
            size += len(line) + 1
        if buf:
            yield f"{label} lines {start}-{no}", "\n".join(buf)


def _pack(pieces, limit: int):
    cur, size = [], 0
    for label, text in pieces:
        if cur and size + len(text) > limit:
            yield cur
            cur, size = [], 0
        cur.append((label, text))
        size += len(text)
    if cur:
        yield cur


@tool(
    "large_open",
    "Start a chunked job for a codebase folder, PDF or big text file. Creates the execution checklist and "
    "returns it as JSON. Mandatory before reading anything above ~22k tokens.",
    obj({
        "path": {"type": "string", "minLength": 1,
                 "description": "File or folder, relative to this chat's folder."},
        "job": _JOB_PROP,
    }),
    ok_schema({
        "chunking_required": {"type": "boolean"},
        "tokens": {"type": "integer", "minimum": 0},
        "threshold": {"type": "integer", "description": "token count at which chunking becomes required"},
        "checklist": {"anyOf": [_CHECKLIST, {"type": "null"}]},
        "instruction": {"type": "string"},
    }),
)
def large_open(path: str, job: str, ctx=None) -> dict:
    p = (Path(ctx.chat_dir) / path).resolve()
    if not _inside_workspace(p) or not p.exists():
        raise ToolError("not_found", f"not found or outside workspace: {path}")
    d = _job_dir(ctx, job)
    if p.is_dir():
        units = _text_files(p)
    elif p.suffix.lower() == ".pdf":
        units = _pdf_pages(p)
    else:
        units = [(p.name, p.read_text(encoding="utf-8", errors="replace"))]
    limit = min(settings.chunk_chars, MAX_CHUNK)
    groups = list(_pack(_pieces(units, limit), limit))
    total = sum(len(t) for g in groups for _, t in g)
    if _tokens(total) < settings.large_tokens:
        return {"ok": True, "chunking_required": False, "tokens": _tokens(total),
                "threshold": settings.large_tokens, "checklist": None,
                "instruction": f"Small input (~{_tokens(total)} tokens, below {settings.large_tokens}): chunking not required."}
    (d / "cache").mkdir(parents=True, exist_ok=True)
    (d / "notes").mkdir(exist_ok=True)
    chunks = []
    for i, g in enumerate(groups, 1):
        body = "\n\n".join(f"### {label}\n{text}" for label, text in g)
        (d / "cache" / f"{i:03d}.txt").write_text(body, encoding="utf-8")
        labels = [lb for lb, _ in g]
        chunks.append({"id": i, "label": labels[0] if len(labels) == 1 else f"{labels[0]} .. {labels[-1]}"})
    plan = {"job": job, "source": path, "tokens": _tokens(total), "chunks": chunks, "last_read": 0, "merged": False}
    _save_plan(d, plan)
    return {"ok": True, "chunking_required": True, "tokens": _tokens(total),
            "threshold": settings.large_tokens, "checklist": _checklist(d, plan),
            "instruction": "Read chunks in order with large_read; follow the checklist."}


def _auto_note(d: Path, plan: dict, n: int) -> None:
    raw = (d / "cache" / f"{n:03d}.txt").read_text(encoding="utf-8")
    _note_file(d, n).write_text(raw[:400].strip() or "(empty chunk)", encoding="utf-8")


@tool(
    "large_read",
    "Read the next chunk of a large job. The previous chunk's raw text is dropped from context "
    "(a note is kept; if you did not save one, the chunk's first 400 characters are kept). Returns JSON; the chunk is in `text`.",
    obj({"job": _JOB_PROP, "chunk": _CHUNK_PROP}),
    ok_schema({
        "kind": {"type": "string", "const": KIND_CHUNK},
        "job": {"type": "string"},
        "chunk": {"type": "integer", "minimum": 1},
        "total": {"type": "integer", "minimum": 1},
        "label": {"type": "string"},
        "noted": {"type": "integer", "minimum": 0, "description": "chunks that already have a note"},
        "text": {"type": "string"},
    }),
)
def large_read(job: str, chunk: int, ctx=None) -> dict:
    d = _job_dir(ctx, job)
    plan = _plan(d)
    n = len(plan["chunks"])
    if not 1 <= chunk <= n:
        raise ToolError("chunk_out_of_range", f"chunk must be 1..{n}")
    last = plan.get("last_read", 0)
    if last and last != chunk and not _note_file(d, last).is_file():
        _auto_note(d, plan, last)
    plan["last_read"] = chunk
    _save_plan(d, plan)
    raw = (d / "cache" / f"{chunk:03d}.txt").read_text(encoding="utf-8")
    done = sum(_note_file(d, c["id"]).is_file() for c in plan["chunks"])
    # key order matters: compact_history() recognizes '{"ok": true, "kind": "large_chunk"...'
    return {"ok": True, "kind": KIND_CHUNK, "job": job, "chunk": chunk, "total": n,
            "label": plan["chunks"][chunk - 1]["label"], "noted": done, "text": raw}


@tool(
    "large_note",
    "Save the concise note (key facts only) for a chunk you just read. Always write the note yourself. "
    "Returns the updated checklist as JSON.",
    obj({"job": _JOB_PROP, "chunk": _CHUNK_PROP,
         "note": {"type": "string", "minLength": 1, "description": "Key facts of the chunk."}}),
    ok_schema({"checklist": _CHECKLIST}),
)
def large_note(job: str, chunk: int, note: str, ctx=None) -> dict:
    d = _job_dir(ctx, job)
    plan = _plan(d)
    if not 1 <= chunk <= len(plan["chunks"]):
        raise ToolError("chunk_out_of_range", f"chunk must be 1..{len(plan['chunks'])}")
    if not note.strip():
        raise ToolError("empty_note", "note must not be empty; write the key facts of the chunk")
    _note_file(d, chunk).write_text(note.strip(), encoding="utf-8")
    return {"ok": True, "checklist": _checklist(d, plan)}


@tool(
    "large_merge",
    "Merge all chunk notes in order into one result (also saved as <job>_merged.md). "
    "Fails and lists missing chunks if the checklist is incomplete. Returns JSON; the merged text is in `text`.",
    obj({"job": _JOB_PROP}),
    ok_schema({
        "job": {"type": "string"},
        "chunk_count": {"type": "integer", "minimum": 1},
        "merged_file": {"type": "string"},
        "truncated": {"type": "boolean"},
        "text": {"type": "string"},
    }),
)
def large_merge(job: str, ctx=None) -> dict:
    d = _job_dir(ctx, job)
    plan = _plan(d)
    missing = [c["id"] for c in plan["chunks"] if not _note_file(d, c["id"]).is_file()]
    if missing:
        raise ToolError("missing_notes", f"chunks without notes: {missing}. Finish the checklist first.")
    parts = [f"## {c['id']}. {c['label']}\n{_note_file(d, c['id']).read_text(encoding='utf-8')}" for c in plan["chunks"]]
    merged = "\n\n".join(parts)
    out_name = f"{job}_merged.md"
    (Path(ctx.chat_dir) / out_name).write_text(merged, encoding="utf-8")
    plan["merged"] = True
    _save_plan(d, plan)
    _checklist(d, plan)
    return {"ok": True, "job": job, "chunk_count": len(plan["chunks"]), "merged_file": out_name,
            "truncated": len(merged) > 18000, "text": merged[:18000]}


def _chunk_payload(m: dict):
    """Parsed large_read result if this history message is one, else None."""
    if m.get("role") != "tool":
        return None
    c = m.get("content")
    if not isinstance(c, str) or not c.startswith("{") or KIND_CHUNK not in c[:80]:
        return None
    try:
        d = json.loads(c)
    except ValueError:
        return None
    return d if isinstance(d, dict) and d.get("kind") == KIND_CHUNK else None


def compact_history(ctx, history: list) -> None:
    """Replace every raw chunk except the newest one with its note."""
    marked = [(i, d) for i, m in enumerate(history) if (d := _chunk_payload(m))]
    for i, d in marked[:-1]:
        job, n, total = d["job"], d["chunk"], d["total"]
        try:
            note = _note_file(_job_dir(ctx, job), n).read_text(encoding="utf-8")
        except (OSError, ToolError):
            note = "(no note)"
        history[i]["content"] = json.dumps(
            {"ok": True, "kind": KIND_CLEARED, "job": job, "chunk": n, "total": total,
             "note": note}, ensure_ascii=False)
