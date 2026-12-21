"""Cleans model output before it reaches a customer: invisible-space floods, empty or malformed replies."""
import re

_SPACE = "\u00a0\u2000\u2001\u2002\u2003\u2004\u2005\u2006\u2007\u2008\u2009\u200a\u202f\u205f\u3000"
_ZERO = "\u200b\u200c\u200d\u2060\ufeff"
_ODD_RUN = re.compile(f"[{_SPACE}{_ZERO}]+")
_BLANKS = re.compile(r"\n{3,}")
_TRAIL = re.compile(r"[ \t]+\n")
MAX_ODD_RATIO = 0.3


def clean(text: str) -> str:
    """Odd spaces become one normal space, zero-width characters vanish, blank-line runs shrink."""
    t = str(text or "").replace("\r\n", "\n")
    t = re.sub(f"[{_ZERO}]", "", t)
    t = re.sub(f"[ \\t]*[{_SPACE}][ \\t{_SPACE}]*", " ", t)       # a run that contains an odd space becomes one space
    t = _TRAIL.sub("\n", t)
    return _BLANKS.sub("\n\n", t).strip()


def degenerate(raw: str) -> bool:
    """True for a reply that is mostly invisible/odd space characters (a known model failure) or empty after cleaning."""
    raw = str(raw or "")
    if not clean(raw):
        return True
    if not raw:
        return False
    odd = sum(len(m.group(0)) for m in _ODD_RUN.finditer(raw))
    return len(raw) >= 40 and odd / len(raw) > MAX_ODD_RATIO
