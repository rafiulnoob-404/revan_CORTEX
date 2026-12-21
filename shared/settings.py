"""Settings: required values from .env, everything else fixed. One default model combo; agents may override it (shared/agents.py)."""
import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env", override=True)


def require(name: str) -> str:
    value = (os.getenv(name) or "").strip()
    if not value:
        raise RuntimeError(f"Missing {name} in .env")
    return value


@dataclass(frozen=True)
class Settings:
    root: Path
    base_url: str
    api_key: str
    model: str          # default model/combo; an agent may override it with OMNIROUTE_MODEL_<KEY>
    ocr_model: str
    workspace: Path
    scripts: Path
    chat_root: Path
    skills: Path
    host: str = "0.0.0.0"
    port: int = 8000
    max_upload: int = 50 * 1024 * 1024
    llm_timeout: float = 900.0
    chunk_chars: int = 14000
    large_tokens: int = 22000
    sudo_wait: float = 1800.0   # how long a turn stays paused waiting for the user's sudo answer


def _load() -> Settings:
    ws = (ROOT / "workspace").resolve()
    shared = ROOT / "shared"
    model = require("OMNIROUTE_MODEL")
    s = Settings(
        root=ROOT,
        base_url=require("OMNIROUTE_BASE_URL"),
        api_key=require("OMNIROUTE_API_KEY"),
        model=model,
        # the `ocr` tool needs a vision model; optional, falls back to the main model
        ocr_model=(os.getenv("OMNIROUTE_MODEL_OCR") or "").strip() or model,
        workspace=ws,
        scripts=shared / "scripts",
        chat_root=ws / "chat",
        skills=shared / "skills",
    )
    s.scripts.mkdir(parents=True, exist_ok=True)
    s.chat_root.mkdir(parents=True, exist_ok=True)
    return s


settings = _load()
