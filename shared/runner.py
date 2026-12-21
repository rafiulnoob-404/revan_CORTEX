"""Runs a turn in a background thread. The browser polls for new events (plain JSON, no streaming),
so the turn finishes and is saved even if the page is closed."""
import threading

from . import agents, chat

WAIT = 1.0      # max seconds one poll waits for news before answering with an empty batch
_runs: dict = {}
_guard = threading.Lock()


class Run:
    def __init__(self):
        self.events: list = []
        self.cond = threading.Condition()
        self.finished = False

    def push(self, ev) -> None:
        with self.cond:
            if ev is not None:
                self.events.append(ev)
            else:
                self.finished = True
            self.cond.notify_all()


def start(sid: str, text: str, agent: str | None = None):
    """Starts a turn. Returns the Run, or None if this chat already has one running."""
    with _guard:
        old = _runs.get(sid)
        if (old and not old.finished) or chat.is_busy(sid):
            return None
        run = _runs[sid] = Run()

    def work():
        try:
            for ev in chat.run_turn(sid, text, agent):
                run.push(ev)
        except Exception as e:
            key = agents.get(agent).key
            run.push({"type": "error", "content": str(e), "sender": key})
            run.push({"type": "turn_done", "status": "error", "sender": key})
        finally:
            run.push(None)

    threading.Thread(target=work, daemon=True).start()
    return run


def poll(sid: str, after: int) -> dict:
    """Events of the latest turn from index `after` on. `done` is true once the turn has fully finished."""
    run = _runs.get(sid)
    if run is None:
        return {"events": [], "next": 0, "done": True}
    with run.cond:
        if after >= len(run.events) and not run.finished:
            run.cond.wait(WAIT)
        batch = run.events[after:]
        return {"events": batch, "next": after + len(batch), "done": run.finished and after + len(batch) >= len(run.events)}


def forget(sid: str) -> None:
    with _guard:
        _runs.pop(sid, None)
