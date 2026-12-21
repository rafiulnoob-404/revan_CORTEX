"""Modules: self-contained feature folders (e.g. business/) that plug into every agent automatically.

A module is a top-level folder with a `module.json`:
    {"name": "business",
     "tools": "tools",                          # package whose import registers its @tool functions
     "router": "fb_trigger:fb_router",          # optional FastAPI router(s) (one spec or a list), mounted by main.py
     "prompt": "prompt.md",                     # optional text added to EVERY agent's system prompt
     "skills": "skills",                        # optional extra skills folder
     "public_paths": ["/webhook"],              # paths that may be reached from the internet (tunnel)
     "customer_tools": ["fb_send_reply", ...]}  # tools allowed in customer-facing turns of this module

Nothing else has to be edited: tools, prompt text and skills reach all agents, present and future.
"""
import importlib
import json
import logging

from .settings import ROOT

_log = logging.getLogger(__name__)
MODULES: dict = {}


def _discover() -> None:
    for d in sorted(ROOT.iterdir()):
        f = d / "module.json"
        if d.is_dir() and f.is_file() and not d.name.startswith((".", "_")):
            meta = json.loads(f.read_text(encoding="utf-8"))
            meta["dir"] = d
            meta["name"] = meta.get("name") or d.name
            MODULES[d.name] = meta


def load_all() -> None:
    """Imports every module's tools package (registering its tools). A broken module is skipped, not fatal."""
    for key, m in MODULES.items():
        if m.get("tools") and not m.get("_loaded"):
            try:
                importlib.import_module(f"{key}.{m['tools']}")
                m["_loaded"] = True
            except Exception as e:
                _log.warning("module %s: tools not loaded: %s", key, e)


def mount(app) -> None:
    """Mounts every router a module declares: "router" is one "module:attr" spec or a list of them."""
    for key, m in MODULES.items():
        specs = m.get("router") or []
        for spec in ([specs] if isinstance(specs, str) else specs):
            try:
                mod, _, attr = spec.partition(":")
                app.include_router(getattr(importlib.import_module(f"{key}.{mod}"), attr))
            except Exception as e:
                _log.warning("module %s: router %s not mounted: %s", key, spec, e)


def prompt_text() -> str:
    """Prompt fragments of every module, appended to each agent's system prompt."""
    parts = []
    for m in MODULES.values():
        f = m["dir"] / (m.get("prompt") or "prompt.md")
        if f.is_file():
            parts.append(f.read_text(encoding="utf-8").strip())
    return "\n\n".join(parts)


def skill_dirs() -> list:
    return [m["dir"] / m["skills"] for m in MODULES.values() if m.get("skills") and (m["dir"] / m["skills"]).is_dir()]


def public_paths() -> set:
    out = set()
    for m in MODULES.values():
        out.update(m.get("public_paths") or [])
    return out


def customer_tools(key: str):
    m = MODULES.get(key) or {}
    names = m.get("customer_tools")
    return list(names) if names else None


_discover()
