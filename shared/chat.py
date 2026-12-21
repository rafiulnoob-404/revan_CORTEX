"""Chat sessions and one-turn orchestration, shared by main.py (web) and cli.py (terminal)."""
import json
import os
import secrets
import shutil
import threading
import time
from dataclasses import dataclass
from pathlib import Path

from shared import agents
from shared.tools.bash_runner import CHAT_ROOT, chat_dir, clear_stop, drop_session_state, valid_sid

_SESSION, _META = ".session.json", ".meta.json"


@dataclass
class Ctx:
    sid: str
    chat_dir: Path
    session: dict
    agent: str = ""            # key of the agent running this turn (shared/agents.py)
    tools: list | None = None   # None = every registered tool; a list narrows it for this turn
    extra: str = ""             # text a module appends to this turn's system prompt (e.g. the customer's memory)
    recent: int | None = None   # None = every stored turn summary; N = only the last N (long customer chats)


def _write(path: Path, data: dict) -> None:
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, path)


def save(sess: dict) -> None:
    sess["updated"] = time.time()
    d = chat_dir(sess["id"])
    _write(d / _SESSION, sess)
    _write(d / _META, {"id": sess["id"], "title": sess.get("title", ""), "agent": sess.get("agent", ""),
                       "created": sess["created"], "updated": sess["updated"]})


def new_session(agent: str | None = None) -> dict:
    sid = time.strftime("%y%m%d-%H%M%S") + "-" + secrets.token_hex(2)
    sess = {"id": sid, "title": "", "agent": agents.get(agent).key, "created": time.time(), "updated": time.time(),
            "threads": {}, "summaries": [], "turns": []}
    save(sess)
    return sess


def load(sid: str):
    if not valid_sid(sid):
        return None
    f = CHAT_ROOT / sid / _SESSION
    if not f.is_file():
        return None
    try:
        return json.loads(f.read_text(encoding="utf-8"))
    except Exception:
        return None


def list_sessions() -> list:
    out = []
    for d in CHAT_ROOT.iterdir():
        f = d / _META
        if d.is_dir() and f.is_file():
            try:
                out.append(json.loads(f.read_text(encoding="utf-8")))
            except Exception:
                pass
    return sorted(out, key=lambda m: m.get("updated", 0), reverse=True)


def view(sid: str):
    s = load(sid)
    return None if s is None else {"id": s["id"], "title": s.get("title", ""), "agent": s.get("agent") or agents.default().key,
            "turns": s["turns"], "busy": is_busy(sid)}


_locks: dict = {}
_locks_guard = threading.Lock()


def _lock(sid: str) -> threading.Lock:
    with _locks_guard:
        return _locks.setdefault(sid, threading.Lock())


def is_busy(sid: str) -> bool:
    return _lock(sid).locked()


def delete_session(sid: str) -> bool:
    """Deletes the chat and its whole workspace folder. Refused while a turn is running."""
    if not valid_sid(sid) or not (CHAT_ROOT / sid).is_dir():
        return False
    lock = _lock(sid)
    if not lock.acquire(blocking=False):
        return False
    try:
        shutil.rmtree(CHAT_ROOT / sid, ignore_errors=True)
        drop_session_state(sid)
    finally:
        lock.release()
    with _locks_guard:
        _locks.pop(sid, None)
    return True


def run_turn(sid: str, text: str, agent: str | None = None, tools: list | None = None,
             extra: str = "", recent: int | None = None):
    """One user message -> an agent (the given one, else the chat's last one, else the default).
    Yields events, records the turn and ends with a `turn_done` event.
    One turn per session at a time, so state never races a generation that is still running."""
    from shared import agent as engine

    sess = load(sid)
    body = (text or "").strip()
    key = agents.get(agent or (sess or {}).get("agent")).key
    if sess is None:
        yield {"type": "error", "content": f"Unknown session: {sid}", "sender": key}
        return
    if not body:
        yield {"type": "error", "content": "Empty message.", "sender": key}
        return
    lock = _lock(sid)
    if not lock.acquire(blocking=False):
        yield {"type": "error", "content": "The previous turn is still running in this chat.", "sender": key}
        return

    try:
        ctx = Ctx(sid, chat_dir(sid), sess, key, tools, extra, recent)
        clear_stop(sid)
        sess["agent"] = key
        thread = sess["threads"].setdefault(key, [])
        thread.append({"role": "user", "content": body})
        if not sess.get("title"):
            sess["title"] = body[:48]
        turn = {"agent": key, "user": text, "events": [], "ts": time.time()}
        sess["turns"].append(turn)
        save(sess)
        status = "done"

        def record(ev):
            ev.setdefault("sender", key)
            turn["events"].append(ev)
            if ev["type"] in ("final", "stopped"):
                thread.append({"role": "assistant", "content": ev.get("content") or ""})
            if ev["type"] in ("tool_end", "final", "stopped", "error", "sudo_resolved"):
                save(sess)
            return ev

        try:
            for ev in engine.run(ctx, list(thread)):
                yield record(ev)
                if ev["type"] == "error":
                    status = "error"
                elif ev["type"] == "stopped":
                    status = "stopped"
        except Exception as e:
            status = "error"
            yield record({"type": "error", "content": str(e), "sender": key})
        finally:
            if status == "error" and thread and thread[-1].get("role") == "user":
                thread.pop()            # a failed turn leaves no orphan user message behind
            save(sess)
        yield {"type": "turn_done", "status": status, "sender": key}
    finally:
        lock.release()
