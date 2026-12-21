"""Bash executor + the run_command tool. Everything is per chat session:
cwd = workspace/chat/<sid>, and Stop / the running process are tracked per session id."""
import os
import re
import secrets
import shutil
import signal
import subprocess
import tempfile
import threading
import time
from pathlib import Path

from shared.settings import settings
from .base import error_result, obj, ok_schema, tool

WORKSPACE = settings.workspace
SCRIPTS = settings.scripts
CHAT_ROOT = settings.chat_root

_SID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
_lock = threading.Lock()
_state: dict = {}


def valid_sid(sid) -> bool:
    return bool(sid) and bool(_SID_RE.match(str(sid)))


def chat_dir(sid: str) -> Path:
    if not valid_sid(sid):
        raise ValueError(f"invalid session id: {sid!r}")
    d = CHAT_ROOT / sid
    d.mkdir(parents=True, exist_ok=True)
    return d


def _st(sid) -> dict:
    with _lock:
        return _state.setdefault(sid or "_", {"proc": None, "stop": threading.Event()})


def _kill_tree(proc) -> None:
    """Kill the whole process group (bash + all children)."""
    if proc is None:
        return
    try:
        os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
    except Exception:
        pass
    try:
        if proc.poll() is None:
            proc.kill()
    except Exception:
        pass


def request_stop(sid) -> bool:
    """User pressed Stop for this session: set the flag and kill the running command."""
    st = _st(sid)
    st["stop"].set()
    proc = st["proc"]
    if proc is not None and proc.poll() is None:
        _kill_tree(proc)
        return True
    return False


def clear_stop(sid) -> None:
    _st(sid)["stop"].clear()


def should_stop(sid) -> bool:
    return _st(sid)["stop"].is_set()


def clamp_timeout(timeout) -> int:
    try:
        return max(1, min(int(timeout or 60), 3600))
    except (TypeError, ValueError):
        return 60


# ---------- sudo: the turn pauses until the user answers ----------

_SUDO_TOKEN = re.compile(r"(?<![\w./-])sudo(?![\w-])")
SUDO_FAILED = re.compile(r"sudo: (a password is required|a terminal is required|no tty present)", re.I)
SUDO_BAD_PW = re.compile(r"incorrect password|Sorry, try again|Authentication failure", re.I)
_sudo_lock = threading.Lock()
_sudo_pending: dict = {}     # sid -> {"id", "event", "answer"}
_sudo_saved: dict = {}       # sid -> password kept in memory only ("remember for this chat")


def needs_sudo(cmd: str) -> bool:
    return bool(_SUDO_TOKEN.search(cmd or ""))


def saved_sudo(sid):
    with _sudo_lock:
        return _sudo_saved.get(sid)


def forget_sudo(sid) -> None:
    with _sudo_lock:
        _sudo_saved.pop(sid, None)


def open_sudo(sid) -> dict:
    req = {"id": secrets.token_hex(4), "event": threading.Event(), "answer": None}
    with _sudo_lock:
        _sudo_pending[sid] = req
    return req


def pending_sudo(sid):
    with _sudo_lock:
        req = _sudo_pending.get(sid)
    return None if req is None else req["id"]


def answer_sudo(sid, req_id: str, allow: bool, password: str = "", remember: bool = False) -> bool:
    with _sudo_lock:
        req = _sudo_pending.get(sid)
        if req is None or req["id"] != req_id:
            return False
        req["answer"] = {"allow": bool(allow), "password": password or ""}
        if allow and remember and password:
            _sudo_saved[sid] = password
        req["event"].set()
    return True


def wait_sudo(sid, req: dict, limit: float):
    """Blocks until the user answers. Returns the answer dict, or None on Stop / timeout."""
    end = time.time() + limit
    try:
        while time.time() < end:
            if req["event"].wait(0.5):
                return req["answer"]
            if should_stop(sid):
                return None
        return None
    finally:
        with _sudo_lock:
            if _sudo_pending.get(sid) is req:
                _sudo_pending.pop(sid, None)


def _askpass(password: str):
    """Temp helper for `sudo -A`: the password lives in a 0600 file that is removed after the command."""
    d = tempfile.mkdtemp(prefix="cortex-sudo-")
    pw = Path(d) / "pw"
    pw.write_text(password, encoding="utf-8")
    pw.chmod(0o600)
    helper = Path(d) / "askpass.sh"
    helper.write_text(f"#!/bin/sh\ncat '{pw}'\n", encoding="utf-8")
    helper.chmod(0o700)
    return d, str(helper)


def run_cmd_struct(command: str, timeout: int = 60, sid: str | None = None, sudo_pw: str | None = None) -> dict:
    """Run a command in the session folder. Returns rc / stdout / stderr, the formatted text the agent sees,
    and stopped / timed_out flags. With sudo_pw, every `sudo` in the command uses it through SUDO_ASKPASS."""
    st = _st(sid)
    cwd = chat_dir(sid) if sid else WORKSPACE
    env = dict(os.environ, WORKSPACE=str(WORKSPACE), SCRIPTS_DIR=str(SCRIPTS), CHAT_DIR=str(cwd))
    proc = None
    tmp = None
    res = {"rc": None, "stdout": "", "stderr": "", "text": "", "stopped": False, "timed_out": False}

    try:
        if sudo_pw and needs_sudo(command):
            tmp, helper = _askpass(sudo_pw)
            env["SUDO_ASKPASS"] = helper
            command = _SUDO_TOKEN.sub("sudo -A", command)
        proc = subprocess.Popen(
            ["bash", "-c", command],
            cwd=str(cwd), env=env,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, stdin=subprocess.DEVNULL,
            text=True, encoding="utf-8", errors="replace",
            start_new_session=True,
        )
        with _lock:
            st["proc"] = proc

        try:
            stdout, stderr = proc.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            _kill_tree(proc)
            try:
                proc.communicate(timeout=5)
            except Exception:
                pass
            res.update(timed_out=True, text=f"ERROR: Command timed out after {timeout} seconds.")
            return res

        res.update(rc=proc.returncode, stdout=stdout, stderr=stderr)
        if st["stop"].is_set():
            res["stopped"] = True
            res["text"] = f"exit_code: -999 (STOPPED BY USER)\n--- STDOUT ---\n{stdout}\n--- STDERR ---\n{stderr}"
        else:
            res["text"] = f"exit_code: {proc.returncode}\n--- STDOUT ---\n{stdout}\n--- STDERR ---\n{stderr}"
        return res
    except Exception as e:
        res["text"] = f"ERROR: {e}"
        return res
    finally:
        if tmp:
            shutil.rmtree(tmp, ignore_errors=True)
        with _lock:
            if st["proc"] is proc:
                st["proc"] = None


def run_cmd_raw(command: str, timeout: int = 60, sid: str | None = None) -> str:
    return run_cmd_struct(command, timeout, sid)["text"]


def drop_session_state(sid) -> None:
    with _lock:
        _state.pop(sid, None)
    with _sudo_lock:
        _sudo_pending.pop(sid, None)
        _sudo_saved.pop(sid, None)


@tool(
    "run_command",
    "Run a bash command on the Linux machine (cwd = this chat's folder). Non-interactive only. "
    "Returns JSON: exit_code, stdout, stderr, stopped, timed_out.",
    obj({
        "cmd": {"type": "string", "minLength": 1, "description": "Bash command to run."},
        "timeout": {"type": ["integer", "null"], "minimum": 1, "maximum": 3600,
                    "description": "Seconds before the command is killed (null = 60)."},
    }),
    ok_schema({
        "exit_code": {"type": ["integer", "null"], "description": "null when timed out"},
        "stdout": {"type": "string"},
        "stderr": {"type": "string"},
        "stopped": {"type": "boolean", "description": "true if the user pressed Stop"},
        "timed_out": {"type": "boolean"},
    }),
)
def run_command(cmd: str, timeout: int | None = None, ctx=None) -> dict:
    if not str(cmd).strip():
        return error_result("empty_command", "empty command")
    res = run_cmd_struct(cmd, clamp_timeout(timeout), ctx.sid if ctx else None)
    if res["rc"] is None and not (res["timed_out"] or res["stopped"]):
        return error_result("exec_failed", res["text"].removeprefix("ERROR: "))
    return {"ok": True, "exit_code": res["rc"], "stdout": res["stdout"], "stderr": res["stderr"],
            "stopped": res["stopped"], "timed_out": res["timed_out"]}
