"""Agent profiles. An agent is a folder in the project root with an `agent.json` and a `prompt.md`:

    <key>/agent.json   {"name": "Orion", "role": "...", "color": "#...", "default": false}
    <key>/prompt.md    the agent's own system prompt (use {{CORE}} to include shared/prompts/core.md)

Every agent runs on the same engine (shared/agent.py) with the same tools, skills and scripts.
Only the prompt and the model/combo differ. The model comes from OMNIROUTE_MODEL_<KEY> (e.g. OMNIROUTE_MODEL_ORION)
and falls back to OMNIROUTE_MODEL. Adding an agent = adding a folder; nothing else needs to change.
"""
import json
import os
from dataclasses import dataclass

from .settings import ROOT, settings

CORE = ROOT / "shared" / "prompts" / "core.md"
CORE_CUSTOMER = ROOT / "shared" / "prompts" / "core_customer.md"   # customer-facing turns: no bash, no workspace rules


@dataclass(frozen=True)
class Agent:
    key: str
    name: str
    role: str
    color: str
    default: bool
    model: str

    @property
    def prompt_path(self):
        return ROOT / self.key / "prompt.md"

    def public(self) -> dict:
        return {"key": self.key, "name": self.name, "role": self.role, "color": self.color, "default": self.default}


def _load() -> dict:
    found = {}
    for d in sorted(ROOT.iterdir()):
        f = d / "agent.json"
        if not (d.is_dir() and f.is_file() and (d / "prompt.md").is_file()) or d.name.startswith((".", "_")):
            continue
        meta = json.loads(f.read_text(encoding="utf-8"))
        key = d.name
        model = (os.getenv(meta.get("model_env") or f"OMNIROUTE_MODEL_{key.upper()}") or "").strip() or settings.model
        found[key] = Agent(key=key, name=meta.get("name") or key.title(), role=meta.get("role", ""),
                           color=meta.get("color", "#6750A4"), default=bool(meta.get("default")), model=model)
    if not found:
        raise RuntimeError("No agent profile found: add a folder with agent.json and prompt.md")
    return found


AGENTS: dict = _load()


def default() -> Agent:
    return next((a for a in AGENTS.values() if a.default), next(iter(AGENTS.values())))


def get(key) -> Agent:
    return AGENTS.get(key) or default()


def public() -> list:
    return [a.public() for a in AGENTS.values()]


def system_prompt(key: str, customer: bool = False, **variables) -> str:
    """The agent's prompt with {{CORE}} expanded, then every {{NAME}} variable filled in.
    customer=True (a customer-facing turn without bash) uses the customer core instead of the bash core."""
    out = get(key).prompt_path.read_text(encoding="utf-8").strip()
    out = out.replace("{{CORE}}", (CORE_CUSTOMER if customer else CORE).read_text(encoding="utf-8").strip())
    for k, v in variables.items():
        out = out.replace("{{%s}}" % k, str(v))
    return out
