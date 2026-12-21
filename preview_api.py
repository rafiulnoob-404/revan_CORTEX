"""Chat-file preview route: /preview/<session-id>/<path> serves a file from that chat's folder only."""
import mimetypes
import re

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse, StreamingResponse

from shared.tools.bash_runner import CHAT_ROOT, valid_sid

router = APIRouter()

# Text types we serve as plain text.
_TEXT = {".md": "text/plain", ".markdown": "text/plain", ".py": "text/plain",
         ".txt": "text/plain", ".csv": "text/plain", ".tsv": "text/plain",
         ".yml": "text/plain", ".yaml": "text/plain", ".log": "text/plain",
         ".toml": "text/plain", ".ini": "text/plain", ".sh": "text/plain"}

# Multimedia types: WITHOUT these the browser never gets the right Content-Type,
# so images/video/audio (and some PDF viewers) refuse to render inline.
_MEDIA = {
    # documents
    ".pdf": "application/pdf",
    # images
    ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
    ".gif": "image/gif", ".webp": "image/webp", ".bmp": "image/bmp",
    ".svg": "image/svg+xml", ".ico": "image/x-icon",
    # video
    ".mp4": "video/mp4", ".webm": "video/webm", ".mov": "video/quicktime",
    ".m4v": "video/x-m4v", ".ogv": "video/ogg",
    # audio
    ".mp3": "audio/mpeg", ".wav": "audio/wav", ".ogg": "audio/ogg",
    ".oga": "audio/ogg", ".m4a": "audio/mp4", ".flac": "audio/flac",
}

# Everything in here renders inline in the browser (Content-Disposition: inline).
_INLINE = {**_TEXT, **_MEDIA}

# Pages served in an isolated origin even if opened in a new tab.
_SANDBOX_CSP = "sandbox allow-scripts allow-forms allow-modals allow-popups"

_RANGE_RE = re.compile(r"^bytes=(\d*)-(\d*)$")
_CHUNK = 1024 * 1024  # 1 MiB


def _parse_range(value: str | None, size: int):
    """Return (start, end), 'unsatisfiable', or None (ignore the header)."""
    if not value:
        return None
    m = _RANGE_RE.match(value.strip())
    if not m:
        return None                      # malformed -> serve the whole file
    start_s, end_s = m.groups()
    if start_s == "" and end_s == "":
        return None
    if start_s == "":                    # suffix range: last N bytes
        suffix = int(end_s)
        if suffix <= 0 or size == 0:
            return "unsatisfiable"
        start, end = max(size - suffix, 0), size - 1
    else:
        start = int(start_s)
        end = int(end_s) if end_s else size - 1
    if start >= size or start > end:
        return "unsatisfiable"
    return start, min(end, size - 1)


def _iter_range(path, start: int, end: int):
    remaining = end - start + 1
    with open(path, "rb") as f:
        f.seek(start)
        while remaining > 0:
            data = f.read(min(_CHUNK, remaining))
            if not data:
                break
            remaining -= len(data)
            yield data


@router.get("/preview/{sid}/{path:path}")
def preview(sid: str, path: str, request: Request):
    if not valid_sid(sid):
        raise HTTPException(400, "bad session id")
    root = (CHAT_ROOT / sid).resolve()
    p = (root / path).resolve()
    if p != root and root not in p.parents:      # block ../ path traversal
        raise HTTPException(403, "outside this chat")
    if not p.is_file():
        raise HTTPException(404, "not found")

    ext = p.suffix.lower()
    # explicit map first, then stdlib guess, never None
    media_type = _INLINE.get(ext) or mimetypes.guess_type(p.name)[0] or "application/octet-stream"

    headers = {"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"}
    if ext in _INLINE:
        headers["Content-Disposition"] = "inline"
    if ext == ".pdf":
        headers["Cache-Control"] = "private, max-age=0"
    if ext in (".html", ".htm", ".svg"):
        # run page scripts in an isolated origin, even if opened in a new tab
        headers["Content-Security-Policy"] = _SANDBOX_CSP
        headers["Content-Disposition"] = "inline"

    # Range support: needed for video/audio seeking and some PDF viewers.
    size = p.stat().st_size
    headers["Accept-Ranges"] = "bytes"
    rng = _parse_range(request.headers.get("range"), size)
    if rng == "unsatisfiable":
        raise HTTPException(416, detail="range not satisfiable",
                           headers={"Content-Range": f"bytes */{size}"})
    if isinstance(rng, tuple):
        start, end = rng
        headers["Content-Range"] = f"bytes {start}-{end}/{size}"
        headers["Content-Length"] = str(end - start + 1)
        return StreamingResponse(_iter_range(p, start, end),
                                 status_code=206, media_type=media_type, headers=headers)

    return FileResponse(p, media_type=media_type, headers=headers)
