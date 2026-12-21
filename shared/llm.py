"""LLM access shared by every agent: client, thinking parser and the tool loop.

Requests are plain (non-streaming). A request runs in a worker thread; when the user presses Stop the HTTP
connection is closed, so the backend stops generating and the turn ends right away.
"""
import json
import re
import threading

from openai import OpenAI

from . import agents, textclean
from .settings import settings
from shared.tools.base import dispatch
from shared.tools.bash_runner import should_stop

MAX_NUDGES = 2
MAX_CONTINUES = 3
MAX_TOOL_RETRIES = 2       # provider rejected a tool call (unknown tool, missing parameter): tell the model, try again
MAX_JUNK_RETRIES = 1       # empty / invisible-space reply: ask for a normal one once
POLL_STOP = 0.4
NUDGE = "Your last reply had no tool call and no answer. Call a tool or give the final answer now."
CONTINUE = "Continue exactly where you stopped."
FIX_TOOL = ("Your last tool call was rejected ({why}). Use only the tools you were given, with their exact names and "
            "every parameter, or answer directly without a tool.")
FIX_JUNK = "Your last reply was empty or malformed. Write the reply again as normal, readable text."
_TOOL_REJECT = re.compile(r"tool call validation failed|not in request\.tools|missing properties|tool_use_failed|"
                          r"failed to call a function|invalid tool", re.I)


def new_client() -> OpenAI:
    return OpenAI(base_url=settings.base_url, api_key=settings.api_key, timeout=settings.llm_timeout, max_retries=0)


def model(agent: str | None = None) -> str:
    return agents.get(agent).model


def ocr_model() -> str:
    return settings.ocr_model


_THINK = re.compile(r"<(think|thinking|thought|reasoning)>(.*?)(?:</\1>|$)", re.S | re.I)


def split_thinking(reasoning: str, text: str):
    found = [reasoning.strip()] if reasoning and reasoning.strip() else []

    def grab(m):
        if m.group(2).strip():
            found.append(m.group(2).strip())
        return ""

    return "\n\n".join(found), _THINK.sub(grab, text or "").strip()


def parse_message(msg):
    rc = getattr(msg, "reasoning_content", None) or getattr(msg, "reasoning", None)
    return split_thinking(rc if isinstance(rc, str) else "", msg.content or "")


class Result:
    def __init__(self):
        self.content, self.reasoning, self.finish = "", "", None
        self.calls: list = []
        self.error = None
        self.stopped = False

    def fill(self, resp) -> None:
        if not getattr(resp, "choices", None):
            raise RuntimeError("the model returned no choices")
        ch = resp.choices[0]
        msg = ch.message
        self.content = getattr(msg, "content", None) or ""
        self.reasoning = getattr(msg, "reasoning_content", None) or getattr(msg, "reasoning", None) or ""
        if not isinstance(self.reasoning, str):
            self.reasoning = ""
        for i, tc in enumerate(getattr(msg, "tool_calls", None) or []):
            fn = getattr(tc, "function", None)
            self.calls.append({"id": getattr(tc, "id", None) or f"call_{i}", "type": "function",
                               "function": {"name": (fn.name if fn else "") or "",
                                            "arguments": (fn.arguments if fn else "") or "{}"}})
        self.finish = ch.finish_reason

    def tool_calls(self) -> list:
        return self.calls


def complete(ctx, kw) -> Result:
    """One request. Returns a Result; on Stop the connection is closed and the result is marked stopped."""
    res, done, cli = Result(), threading.Event(), new_client()

    def work():
        try:
            res.fill(cli.chat.completions.create(**kw))
        except Exception as e:
            if not res.stopped:
                res.error = e
        finally:
            done.set()

    threading.Thread(target=work, daemon=True).start()
    try:
        while not done.wait(POLL_STOP):
            if should_stop(ctx.sid):
                res.stopped = True
                break
    finally:
        try:
            cli.close()          # also aborts a request that is still running after Stop
        except Exception:
            pass
    if res.error is None and not res.stopped and res.finish is None:
        res.error = RuntimeError("the backend sent no finish reason")
    return res


def default_tool_runner(ctx):
    sender = ctx.agent

    def run(name, args):
        yield {"type": "tool_start", "name": name, "args": args, "sender": sender}
        try:
            result = str(dispatch(name, args, ctx))
        except Exception as e:
            result = f"ERROR: {e}"
        yield {"type": "tool_end", "name": name, "result": result[:8000], "sender": sender}
        return result
    return run


def run_loop(ctx, history, tools, max_steps, runner=None, tools_log=None, on_tool=None):
    """Generator. Yields thinking / thought / tool_start / tool_end (and other runner) events.
    Returns {"status": done|stopped|error|max_steps, "text": ...}; "done" only after a finish reason arrived."""
    mdl = model(ctx.agent)
    runner = runner or default_tool_runner(ctx)
    nudges = continues = tool_retries = junk_retries = 0

    for _ in range(max_steps):
        if should_stop(ctx.sid):
            return {"status": "stopped", "text": ""}
        kw = dict(model=mdl, messages=history, temperature=0)
        if tools:
            kw.update(tools=tools, tool_choice="auto")
        res = complete(ctx, kw)
        if res.stopped:
            return {"status": "stopped", "text": ""}
        if res.error is not None:
            why = (str(res.error).splitlines() or [""])[0][:200]
            if _TOOL_REJECT.search(str(res.error)) and tool_retries < MAX_TOOL_RETRIES:
                tool_retries += 1
                history.append({"role": "user", "content": FIX_TOOL.format(why=why)})
                continue
            return {"status": "error", "text": f"LLM Error: {res.error}"}

        thinking, content = split_thinking(res.reasoning, res.content)
        calls = res.tool_calls()
        if thinking:
            yield {"type": "thinking", "content": thinking, "sender": ctx.agent}
        if content and calls:
            yield {"type": "thought", "content": content, "sender": ctx.agent}

        if res.finish == "length":
            history.append({"role": "assistant", "content": content})
            if calls or continues >= MAX_CONTINUES:
                return {"status": "error", "text": "LLM Error: output hit the token limit before finishing"}
            continues += 1
            history.append({"role": "user", "content": CONTINUE})
            continue

        entry = {"role": "assistant", "content": content}
        if calls:
            entry["tool_calls"] = calls
        history.append(entry)

        if not calls:
            if not content and nudges < MAX_NUDGES:
                nudges += 1
                history.append({"role": "user", "content": NUDGE})
                continue
            if textclean.degenerate(content):
                history.pop()                                   # drop the malformed reply from the context
                if junk_retries < MAX_JUNK_RETRIES:
                    junk_retries += 1
                    history.append({"role": "user", "content": FIX_JUNK})
                    continue
                return {"status": "error", "text": "LLM Error: the model kept returning a malformed reply"}
            entry["content"] = content = textclean.clean(content)
            return {"status": "done", "text": content}

        for tc in calls:
            if should_stop(ctx.sid):
                return {"status": "stopped", "text": ""}
            name = tc["function"]["name"]
            try:
                args = json.loads(tc["function"]["arguments"] or "{}")
                if not isinstance(args, dict):
                    raise ValueError("arguments must be an object")
            except Exception:
                result = f"ERROR: tool arguments for {name} were not valid JSON; call it again with valid arguments"
                history.append({"role": "tool", "tool_call_id": tc["id"], "content": result})
                continue
            result = str((yield from runner(name, args)))
            if tools_log is not None:
                tools_log.append(f"{name}({args}) -> {result}")
            history.append({"role": "tool", "tool_call_id": tc["id"], "content": result[:20000]})
            if on_tool:
                on_tool(history)
            if should_stop(ctx.sid):
                return {"status": "stopped", "text": ""}

    return {"status": "max_steps", "text": ""}
