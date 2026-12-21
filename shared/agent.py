"""The one engine every agent runs on. An agent differs only by its system prompt and its model (shared/agents.py);
tools, skills, scripts and modules are the same for all of them."""
import os
import shlex

from shared import agents, llm, memory, modules
from shared.settings import settings
from shared.tools import bash_runner as bash
from shared.tools import chunked, skills_tool
from shared.tools.base import get_tools

SUDO_DENIED = ("exit_code: -998 (SUDO DENIED BY USER)\n--- STDOUT ---\n\n--- STDERR ---\n"
               "The user denied sudo permission. Do not retry with sudo. Use a non-root approach or tell the user what is needed.")


def _latest_user_msg(messages: list) -> str:
    for m in reversed(messages):
        if m.get("role") == "user":
            c = m.get("content", "")
            if isinstance(c, list):
                return " ".join(p.get("text", "") for p in c if isinstance(p, dict) and p.get("type") == "text").strip()
            return str(c).strip()
    return ""


def _summary_events(ctx, user_msg: str, tools_log: list, reply: str):
    summaries = ctx.session.setdefault("summaries", [])
    summaries.append(memory.summarize(user_msg, tools_log, reply))
    yield {"type": "summary_created", "summary": summaries[-1], "sender": ctx.agent}


def _sudo_gate(ctx, cmd: str):
    """Pauses the turn and asks the user. Returns the password ('' = allowed without one) or None when denied."""
    req = bash.open_sudo(ctx.sid)
    yield {"type": "sudo_request", "id": req["id"], "cmd": cmd, "sender": ctx.agent}
    ans = bash.wait_sudo(ctx.sid, req, settings.sudo_wait)
    if ans is None:
        status = "stopped" if bash.should_stop(ctx.sid) else "timeout"
        yield {"type": "sudo_resolved", "id": req["id"], "status": status, "sender": ctx.agent}
        return None
    yield {"type": "sudo_resolved", "id": req["id"], "status": "allowed" if ans["allow"] else "denied", "sender": ctx.agent}
    return ans["password"] if ans["allow"] else None


def _run_command(ctx, args: dict):
    args = dict(args or {})
    cmd = str(args.get("cmd", "")).strip()
    yield {"type": "tool_start", "name": "run_command", "args": args, "sender": ctx.agent}
    if not cmd:
        yield {"type": "tool_end", "name": "run_command", "result": "ERROR: empty command", "sender": ctx.agent}
        return "ERROR: empty command"

    sid = ctx.sid
    timeout = bash.clamp_timeout(args.get("timeout"))
    pw = bash.saved_sudo(sid)
    asked = pw is not None
    while True:
        if not asked and bash.needs_sudo(cmd):
            pw = yield from _sudo_gate(ctx, cmd)
            asked = True
            if pw is None:
                text = SUDO_DENIED if not bash.should_stop(sid) else "exit_code: -999 (STOPPED BY USER)"
                yield {"type": "tool_end", "name": "run_command", "result": text, "sender": ctx.agent}
                return text
        res = bash.run_cmd_struct(cmd, timeout, sid, sudo_pw=pw)
        if pw and bash.SUDO_BAD_PW.search(res["stderr"]):
            bash.forget_sudo(sid)
        if not asked and not res["stopped"] and bash.SUDO_FAILED.search(res["stderr"]):
            pw = yield from _sudo_gate(ctx, cmd)
            asked = True
            if pw is not None:
                continue
        break
    yield {"type": "tool_end", "name": "run_command", "result": res["text"][:8000], "sender": ctx.agent}
    return res["text"]


def _abs(ctx, p: str) -> str:
    p = os.path.expanduser(str(p or ""))
    return p if os.path.isabs(p) else os.path.join(ctx.chat_dir, p)


def _run_ocr(ctx, args: dict):
    args = dict(args or {})
    yield {"type": "tool_start", "name": "ocr", "args": dict(args), "sender": ctx.agent}
    from shared.tools.base import dispatch
    page = args.get("page")
    call = {"path": _abs(ctx, args.get("path")), "prompt": str(args.get("prompt") or "Extract all text"),
            "page": int(page) if page not in (None, "") else None}
    try:
        result = str(dispatch("ocr", call, ctx))
    except Exception as e:
        result = f"ERROR: ocr tool failed ({e}). Report this error to the user."
    yield {"type": "tool_end", "name": "ocr", "result": result[:8000], "sender": ctx.agent}
    return result


def _tool_runner(ctx):
    plain = llm.default_tool_runner(ctx)

    def run(name, args):
        if name == "ocr":
            return (yield from _run_ocr(ctx, args))
        if name == "run_command":
            cmd = str((args or {}).get("cmd", "")).strip()
            if cmd == "ocr" or cmd.startswith("ocr "):
                a = dict(args)
                if "path" not in a and " " in cmd:
                    try:
                        a["path"] = next((x for x in shlex.split(cmd)[1:] if not x.startswith("-")), "")
                    except ValueError:
                        pass
                if a.get("path"):
                    return (yield from _run_ocr(ctx, a))
            return (yield from _run_command(ctx, args))
        return (yield from plain(name, args))
    return run


def run(ctx, messages: list, max_steps: int = 100):
    """One turn for ctx.agent. ctx.tools = None gives every registered tool; a list narrows it (customer-facing turns)."""
    user_msg = _latest_user_msg(messages)
    summaries = ctx.session.setdefault("summaries", [])
    customer = ctx.tools is not None            # customer-facing turn: narrowed tools, no bash
    prompt = agents.system_prompt(
        ctx.agent, customer=customer, CHAT_DIR=ctx.chat_dir, SCRIPTS_DIR=settings.scripts, WORKSPACE=settings.workspace,
        SKILLS=skills_tool.index_text(), LARGE_TOKENS=settings.large_tokens, MODULES=modules.prompt_text())
    if ctx.extra:                               # per-turn context from a module (e.g. the customer's memory)
        prompt += "\n\n" + ctx.extra
    history = [{"role": "system", "content": prompt}]
    history.extend(memory.context_messages(summaries[-ctx.recent:] if ctx.recent else summaries))
    history.append({"role": "user", "content": user_msg}) if user_msg else history.extend(messages)

    tools_log: list = []
    out = yield from llm.run_loop(ctx, history, get_tools(ctx.tools, customer=customer), max_steps, runner=_tool_runner(ctx),
                                  tools_log=tools_log, on_tool=lambda h: chunked.compact_history(ctx, h))

    if out["status"] == "stopped":
        yield {"type": "stopped", "content": "Standing by.", "sender": ctx.agent}
        yield from _summary_events(ctx, user_msg, tools_log, "Stopped by user before finishing; the work above may be partial.")
    elif out["status"] == "error":
        yield {"type": "error", "content": out["text"], "sender": ctx.agent}
    else:
        reply = out["text"] or ("Task completed." if out["status"] == "done" else "Max steps reached.")
        yield {"type": "final", "content": reply, "sender": ctx.agent}
