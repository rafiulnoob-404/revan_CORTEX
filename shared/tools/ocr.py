"""OCR tool: image / PDF page -> text/findings through a vision model.

CLI: python -m shared.tools.ocr -o img.png -p "read the text" [--page 39]
"""
import argparse
import base64
import mimetypes
import sys
from pathlib import Path
from typing import Tuple
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from shared import llm  # noqa: E402
from .base import dispatch, error_result, get_tools, obj, ok_schema, tool  # noqa: E402


SYSTEM_PROMPT = (
    "Role: You are the vision and quality inspector for CORTEX.\n"
    "Goal: Follow the instruction strictly for OCR or visual inspection.\n"
    "Rule: Never guess or invent unseen details; mark unclear items as [UNCERTAIN] and unreadable items as [UNREADABLE].\n"
    "Return only exact, concise findings with zero filler."
)

DESCRIPTION = (
    "Read an image file (png/jpg/webp) or ONE page of a PDF and return "
    "its text/visual findings as JSON (`text`). This is the ONLY way to do OCR: never "
    "install OCR packages (pytesseract, easyocr, ocrmypdf...) and never "
    "write your own OCR code. If this tool returns an error, report it "
    "to the user instead of improvising."
)

# Must match the `ocr` contract in revan/prompts.md rule 7 (path, prompt, page).
INPUT_SCHEMA = obj({
    "path": {"type": "string", "minLength": 1,
             "description": "Image file, or PDF when `page` is given."},
    "prompt": {"type": "string", "minLength": 1,
               "description": "What to read/extract, e.g. 'Extract all Bengali text'."},
    "page": {"type": ["integer", "null"], "minimum": 1,
             "description": "1-based page number. Required when `path` is a PDF; null for images."},
})

OUTPUT_SCHEMA = ok_schema({
    "path": {"type": "string"},
    "page": {"type": ["integer", "null"]},
    "text": {"type": "string"},
})


def _pdf_page_to_b64(pdf_path: Path, page_1based: int) -> Tuple[str, str]:
    """Rasterize one PDF page (1-based) to (mime, base64). Needs PyMuPDF."""
    try:
        import fitz  # PyMuPDF
    except ImportError:
        raise RuntimeError("pymupdf missing on tool host: pip install pymupdf")
    with fitz.open(str(pdf_path)) as doc:
        n = doc.page_count
        if not 1 <= page_1based <= n:
            raise ValueError(f"page {page_1based} out of range 1..{n}")
        pix = doc[page_1based - 1].get_pixmap(dpi=200)
        return "image/png", base64.b64encode(pix.tobytes("png")).decode("ascii")


@tool("ocr", DESCRIPTION, INPUT_SCHEMA, OUTPUT_SCHEMA)
def ocr(path: str, prompt: str, page: int | None = None, ctx=None) -> dict:
    """Read text or visual details from an image or PDF page."""
    source = str(path).strip()
    is_url = source.lower().startswith(("http://", "https://"))
    parsed = urlparse(source) if is_url else None
    p = Path(parsed.path if parsed else source).expanduser()
    is_pdf = p.suffix.lower() == ".pdf"
    if not is_url and not p.is_file():
        return error_result("file_not_found", f"File not found: {path}")

    try:
        if is_url:
            if is_pdf:
                return error_result("unsupported_url", "PDF OCR requires a local file.")
            from business import netfetch
            if not netfetch.is_public(source):
                return error_result("url_not_allowed", "Use a public http(s) image URL.")
            raw, mime = netfetch.download(source)
        elif is_pdf:
            if page is None:
                return error_result("page_required", "Pass a 1-based page for a PDF.")
            mime, raw = _pdf_page_to_b64(p, int(page))
            raw = base64.b64decode(raw)
        else:
            mime = mimetypes.guess_type(str(p))[0] or "image/jpeg"
            raw = p.read_bytes()

        resp = llm.new_client().chat.completions.create(
            model=llm.ocr_model(),
            messages=[
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": [
                    {"type": "text", "text": prompt},
                    {"type": "image_url", "image_url": {"url": f"data:{mime};base64,{base64.b64encode(raw).decode('ascii')}"}},
                ]},
            ],
            temperature=0,
        )
        text = llm.parse_message(resp.choices[0].message)[1]
        return {"ok": True, "path": path, "page": int(page) if is_pdf else None, "text": text}
    except Exception as e:
        return error_result(
            "ocr_failed",
            f"ocr tool failed ({e}). Report this error; do not improvise OCR.")


# Back-compat alias (returns plain text)
def run_ocr(image_path: str, prompt: str) -> str:
    r = ocr(image_path, prompt)
    return r["text"] if r["ok"] else "ERROR: " + r["error"]["message"]


if __name__ == "__main__":
    if sys.stdout.encoding != "utf-8":
        sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("-o", "--image", required=True)
    ap.add_argument("-p", "--prompt", required=True)
    ap.add_argument("--page", type=int, default=None, help="1-based PDF page")
    a = ap.parse_args()
    r = ocr(a.image, a.prompt, a.page)
    print(r["text"] if r["ok"] else "ERROR: " + r["error"]["message"])


# Registration helpers backed by the strict schema + dispatch()
TOOLS = get_tools(["ocr"])
TOOL = TOOLS[0]
EXECUTORS = {"ocr": lambda **args: dispatch("ocr", args)}
