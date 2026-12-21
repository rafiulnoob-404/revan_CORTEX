"""Common tools. Every module in this package registers its tools with the registry in base.py when imported.

Drop a new `*.py` file with @tool functions here and every agent gets it automatically (no lists to edit).
Core tools must import cleanly; any other module (e.g. the web tools that need Playwright) is skipped with a
warning if an optional dependency is missing, so the rest of the app still starts.
"""
import importlib
import logging
import pkgutil

from . import bash_runner, chunked, ocr, skills_tool  # noqa: F401  (core tools: must import)
from .base import dispatch, get_output_schemas, get_tools  # noqa: F401

_log = logging.getLogger(__name__)
_CORE = {"base", "bash_runner", "chunked", "ocr", "skills_tool"}

for _m in pkgutil.iter_modules(__path__):
    if _m.name.startswith("_") or _m.name in _CORE:
        continue
    try:
        importlib.import_module(f"{__name__}.{_m.name}")
    except ImportError as _e:
        _log.warning("tool module %s not loaded: %s", _m.name, _e)
