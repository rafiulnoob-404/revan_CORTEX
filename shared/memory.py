"""Turn memory without a model: every finished turn is stored as a short summary (real tool log + reply)."""
import re

MAX_TOOL_BULLETS = 4
REPLY_WORDS = 220
USER_WORDS = 60

_READ_ONLY = re.compile(r"list|read|view|search|find|get|cat|ls|inspect|check|status", re.I)
_TOOL_NAME = re.compile(r"^\s*([A-Za-z_][\w.\-]*)")
_CMD = re.compile(r"""['"]cmd['"]:\s*(?:'|")(.*)""")
_EXIT = re.compile(r"exit_code:\s*(-?\d+)")
_CHUNK = re.compile(r"^s\d+:[ \t]*\n", re.M)
_UA = re.compile(r"^\s*User:\s*(.*?)\n\s*(?:Tools[^\n]*:\s*\n(.*?)\n\s*)?Assistant:\s*(.*?)\s*$", re.S)


def _clip(text: str, n: int) -> str:
    w = str(text).split()
    return " ".join(w) if len(w) <= n else " ".join(w[:n]).rstrip(",;:") + "..."


def _name(item: str) -> str:
    m = _TOOL_NAME.match(str(item))
    return m.group(1) if m else ""


def _noise(item: str) -> bool:
    if not _READ_ONLY.search(_name(item)):
        return False
    return not re.search(r"ERROR|exit_code:\s*[1-9]|cancelled", str(item))


def _bullet(item: str) -> str:
    head, _, result = str(item).partition(" -> ")
    name = _name(head)
    m = _CMD.search(head)
    label = m.group(1).split("\\n")[0] if m else head[len(name):]
    label = re.sub(r"""['"]\}\)?\s*$""", "", label).strip(" ()")[:90]
    e = _EXIT.search(result)
    status = ("ok" if e.group(1) == "0" else f"exit {e.group(1)}") if e else ("ERROR" if result.startswith("ERROR") else "ok")
    return f"- {name}: {label} -> {status}"


def summarize(user_msg: str, tools_log: list, reply: str) -> str:
    tools = [_bullet(i) for i in tools_log if not _noise(i)][-MAX_TOOL_BULLETS:]
    out = f"User: {_clip(user_msg.strip(), USER_WORDS)}"
    if tools:
        out += "\n\nTools:\n" + "\n".join(tools)
    return out + f"\n\nAssistant: {_clip(reply.strip(), REPLY_WORDS)}"


def build_context(summaries: list) -> str:
    return "\n\n".join(f"s{i + 1}:\n{s}" for i, s in enumerate(summaries))


def context_messages(summaries: list) -> list:
    """Stored summaries -> chat messages (User part = user message, rest = assistant message)."""
    out: list = []
    for chunk in _CHUNK.split(build_context(summaries)):
        chunk = chunk.strip()
        if not chunk:
            continue
        m = _UA.match(chunk)
        if not m or not m.group(1).strip() or not m.group(3).strip():
            out.append({"role": "user", "content": chunk})
            continue
        user, tools, reply = (g.strip() if g else "" for g in m.groups())
        out.append({"role": "user", "content": user})
        out.append({"role": "assistant", "content": (f"Tools:\n{tools}\n\n" if tools else "") + reply})
    return out
