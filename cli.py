#!/usr/bin/env python3
"""CORTEX terminal client.

  python cli.py                 interactive chat (a new session is created on the first message)
  python cli.py -s <id>         continue a session        python cli.py --list      list sessions
  python cli.py -p "task"       one-shot                  python cli.py -v          full tool output + context

Commands: /new  /agent <name>  /sessions  /use <id|number>  /files  /help  /quit      Ctrl-C = stop the running turn"""
import argparse
import getpass
import os
import queue
import re
import sys
import threading
import time

from shared import agents, chat, modules
from shared.tools.bash_runner import answer_sudo, chat_dir, request_stop

try:
    import readline  # noqa: F401  (line editing + history)
except ImportError:
    pass


class Style:
    def __init__(self, color: bool):
        self.color = color

    def paint(self, text: str, hex_: str = "", bold: bool = False, dim: bool = False, italic: bool = False) -> str:
        if not self.color:
            return text
        codes = []
        if bold: codes.append("1")
        if dim: codes.append("2")
        if italic: codes.append("3")
        if hex_:
            r, g, b = int(hex_[1:3], 16), int(hex_[3:5], 16), int(hex_[5:7], 16)
            codes.append(f"38;2;{r};{g};{b}")
        return f"\x1b[{';'.join(codes)}m{text}\x1b[0m" if codes else text


GREEN, RED, GRAY, VIOLET, AMBER, BLUE = "#16A34A", "#DC2626", "#9CA3AF", "#7C3AED", "#D97706", "#0061A4"
WIDTH = 64


class Printer:
    """Renders events so it is always clear who is acting and which part is thinking / reasoning / output."""

    def __init__(self, style: Style, verbose: bool):
        self.s, self.verbose = style, verbose
        self.t_tool = 0.0

    def who(self, key: str) -> str:
        return self.s.paint(f"[{agents.get(key).name}]", self.color_of(key), bold=True)

    def color_of(self, key: str) -> str:
        return agents.get(key).color

    def box(self, key: str, title: str, body: str, accent: str = "", dim: bool = False, italic: bool = False):
        acc = accent or self.color_of(key)
        bar = self.s.paint("│", acc)
        head = self.s.paint(f"┌─ {title} ", acc, bold=True) + self.s.paint("─" * max(2, WIDTH - len(title) - 4), acc)
        print(f"{self.who(key)} {head}")
        for line in (body.strip() or "(empty)").splitlines():
            print(f"{bar} " + self.s.paint(line, GRAY if dim else "", dim=dim, italic=italic))
        print(self.s.paint("└" + "─" * (WIDTH - 1), acc))

    def out_lines(self, text: str, limit: int = 14, red: bool = False):
        lines = text.rstrip().splitlines() or ["(no output)"]
        shown = lines if self.verbose else lines[:limit]
        for ln in shown:
            print("      " + self.s.paint(ln, RED if red else GRAY, dim=not red))
        if len(lines) > len(shown):
            print("      " + self.s.paint(f"… +{len(lines) - len(shown)} more lines (use -v for all)", GRAY, dim=True))

    def event(self, ev: dict):
        t, k = ev.get("type"), ev.get("sender") or "revan"
        if t == "thinking":
            self.box(k, "THINKING", ev["content"], accent=VIOLET, dim=True, italic=True)
        elif t == "thought":
            self.box(k, "REASONING", ev["content"], accent=AMBER)
        elif t == "tool_start":
            self.t_tool = time.time()
            a = ev.get("args") or {}
            print(f"{self.who(k)} {self.s.paint('⚙ ' + ev['name'], bold=True)}")
            body = a.get("cmd") if ev["name"] == "run_command" else ", ".join(f"{x}={y}" for x, y in a.items())
            for i, ln in enumerate(str(body).splitlines() or [""]):
                print("      " + self.s.paint(("$ " if i == 0 and ev["name"] == "run_command" else "  ") + ln, bold=True))
        elif t == "tool_end":
            res = str(ev.get("result", ""))
            m = re.match(r"exit_code:\s*(-?\d+)", res)
            bad = (m and m.group(1) != "0") or res.startswith("ERROR")
            secs = f"{time.time() - self.t_tool:.1f}s"
            status = self.s.paint(f"✘ exit {m.group(1)}" if m and bad else ("✘ error" if bad else "✔ ok"), RED if bad else GREEN, bold=True)
            print(f"      {status} {self.s.paint(secs, GRAY, dim=True)}")
            self.out_lines(res, red=bool(bad))
        elif t == "sudo_request":
            self.box(k, "SUDO PERMISSION NEEDED", ev.get("cmd", ""), accent=AMBER)
        elif t == "sudo_resolved":
            print(f"{self.who(k)} {self.s.paint('sudo ' + str(ev.get('status')), AMBER, bold=True)}")
        elif t == "final":
            print(f"{self.who(k)} {self.s.paint('═ ANSWER ' + '═' * (WIDTH - 9), self.color_of(k), bold=True)}")
            print(ev["content"])
            print(self.s.paint("═" * (WIDTH + 12), self.color_of(k)))
        elif t == "summary_created":
            self.box(k, "SUMMARY SAVED", ev["summary"], accent=GRAY, dim=True)
        elif t == "next_context":
            if self.verbose:
                self.box(k, "CONTEXT FOR NEXT TURN", ev["summary"], accent=GRAY, dim=True)
        elif t == "stopped":
            print(f"{self.who(k)} {self.s.paint('■ STOPPED: ' + (ev.get('content') or ''), AMBER, bold=True)}")
        elif t == "error":
            print(f"{self.who(k)} {self.s.paint('✘ ERROR: ' + str(ev.get('content')), RED, bold=True)}")


def ask_sudo(sid: str, ev: dict, printer: Printer) -> None:
    """The turn is paused until this is answered. Empty password = allow without one (e.g. passwordless sudo)."""
    try:
        allow = input(printer.s.paint("Allow sudo for this command? [y/N] ", AMBER, bold=True)).strip().lower() in ("y", "yes")
        pw = getpass.getpass("sudo password (empty = none): ") if allow else ""
    except (EOFError, KeyboardInterrupt):
        allow, pw = False, ""
    answer_sudo(sid, ev["id"], allow, pw, False)


def run_turn(sid: str, text: str, printer: Printer, agent: str | None = None) -> None:
    q: queue.Queue = queue.Queue()
    done = object()

    def worker():
        try:
            for ev in chat.run_turn(sid, text, agent):
                q.put(ev)
        except Exception as e:
            q.put({"type": "error", "content": str(e), "sender": agents.get(agent).key})
        finally:
            q.put(done)

    threading.Thread(target=worker, daemon=True).start()
    stopping = False
    while True:
        try:
            ev = q.get(timeout=0.2)
        except queue.Empty:
            continue
        except KeyboardInterrupt:
            if stopping:
                raise SystemExit(130)
            stopping = True
            request_stop(sid)
            print(printer.s.paint("\n■ stopping… (Ctrl-C again to quit)", AMBER, bold=True))
            continue
        if ev is done:
            return
        printer.event(ev)
        if ev.get("type") == "sudo_request":
            ask_sudo(sid, ev, printer)


def banner(style: Style) -> None:
    print(style.paint("CORTEX CLI", bold=True))
    print(style.paint("  Sections: THINKING (model reasoning), REASONING (plan between tools), tool runs, ANSWER.  /help for commands.\n", dim=True))


def show_sessions(style: Style) -> list:
    sess = chat.list_sessions()
    if not sess:
        print("  (no sessions yet)")
    for i, m in enumerate(sess, 1):
        print(f"  {i:>2}. {style.paint(m['id'], bold=True)}  {time.strftime('%Y-%m-%d %H:%M', time.localtime(m.get('updated', 0)))}  {m.get('title') or '(empty)'}")
    return sess


def main(argv=None) -> int:
    modules.load_all()
    ap = argparse.ArgumentParser(description="CORTEX terminal client")
    ap.add_argument("-s", "--session", help="continue this session id")
    ap.add_argument("-p", "--prompt", help="one-shot: run this message and exit")
    ap.add_argument("-a", "--agent", choices=sorted(agents.AGENTS), help="agent to talk to (default: the chat's last agent, else " + agents.default().key + ")")
    ap.add_argument("--list", action="store_true", help="list sessions and exit")
    ap.add_argument("-v", "--verbose", action="store_true", help="full tool output and next-turn context")
    ap.add_argument("--no-color", action="store_true")
    a = ap.parse_args(argv)
    agent = a.agent

    style = Style(sys.stdout.isatty() and not a.no_color and not os.getenv("NO_COLOR"))
    printer = Printer(style, a.verbose)

    if a.list:
        show_sessions(style)
        return 0

    sid = a.session
    if sid and chat.load(sid) is None:
        print(f"Unknown session: {sid}")
        return 1

    def ensure() -> str:
        nonlocal sid
        if sid is None:
            sid = chat.new_session(agent)["id"]
            print(style.paint(f"session {sid}  (files: {chat_dir(sid)})", dim=True))
        return sid

    if a.prompt:
        print(style.paint("you → ", dim=True) + a.prompt)
        run_turn(ensure(), a.prompt, printer, agent)
        return 0

    banner(style)
    print(style.paint("  agents: " + ", ".join(a_.key for a_ in agents.AGENTS.values()) + "   (/agent <name> to switch)", dim=True))
    if sid:
        print(style.paint(f"continuing session {sid}", dim=True))
    while True:
        try:
            line = input(style.paint(f"{sid or 'new'} › ", bold=True)).strip()
        except EOFError:
            print()
            return 0
        except KeyboardInterrupt:
            print(style.paint("\n(use /quit to exit)", dim=True))
            continue
        if not line:
            continue
        if line.startswith("/"):
            cmd, _, arg = line[1:].partition(" ")
            cmd, arg = cmd.lower(), arg.strip()
            if cmd in ("quit", "exit", "q"):
                return 0
            elif cmd == "new":
                sid = None
                print(style.paint("new session starts with your next message", dim=True))
            elif cmd == "agent":
                if arg in agents.AGENTS:
                    agent = arg
                    print(style.paint(f"talking to {agents.get(agent).name}", dim=True))
                else:
                    print("agents: " + ", ".join(f"{k} ({v.name})" for k, v in agents.AGENTS.items()))
            elif cmd == "sessions":
                show_sessions(style)
            elif cmd == "use":
                sess = chat.list_sessions()
                target = sess[int(arg) - 1]["id"] if arg.isdigit() and 0 < int(arg) <= len(sess) else arg
                if chat.load(target):
                    sid = target
                    print(style.paint(f"switched to {sid}", dim=True))
                else:
                    print("unknown session")
            elif cmd == "files":
                if sid:
                    root = chat_dir(sid)
                    names = [str(p.relative_to(root)) for p in sorted(root.rglob("*")) if p.is_file() and not any(x.startswith(".") for x in p.relative_to(root).parts)]
                    print("\n".join("  " + n for n in names) or "  (empty)")
                else:
                    print("  (no session yet)")
            else:
                print(__doc__)
            continue
        print(style.paint("you →", dim=True))
        run_turn(ensure(), line, printer, agent)
        print()


if __name__ == "__main__":
    sys.exit(main())
