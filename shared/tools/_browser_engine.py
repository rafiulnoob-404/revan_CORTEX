"""Persistent, stateful Playwright browser toolset for Revan.

A single persistent BrowserContext lives on a dedicated event-loop thread, so every
tool can be awaited from any loop (FastAPI, reload, sync dispatchers) and always
hits the same tabs, cookies and DOM state.
"""
import asyncio
import atexit
import contextlib
import functools
import inspect
import json
import os
import re
import subprocess
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Optional

from playwright.async_api import (
    Error as PWError,
    Locator,
    Page,
    TimeoutError as PWTimeout,
    async_playwright,
)

HOME = Path(os.getenv("REVAN_BROWSER_HOME", "~/revan/browser")).expanduser()
PROFILE = Path(
    os.environ.get("GOOGLE_SEARCH_PROFILE_DIR")
    or os.environ.get("PROFILE_DIR")
    or os.path.join(os.path.expanduser("~"), ".local", "share", "persistent-chromium-profile")
)
COOKIE_JAR = PROFILE / "revan_cookies.json"
DEFAULT_MODE = os.getenv("REVAN_BROWSER_MODE", "headed")
CHANNEL = os.getenv("REVAN_BROWSER_CHANNEL") or None
MAX_TABS = int(os.getenv("REVAN_BROWSER_MAX_TABS", "6"))
ACTION_TIMEOUT_MS = 8000
NAV_TIMEOUT_MS = 30000
IDLE_TIMEOUT_MS = 6000
RESOLVE_WAIT_MS = 4000
VIEWPORT = {"width": 1366, "height": 768}
MODES = ("headed", "headless")
DIRS = {name: HOME / name for name in ("shots", "downloads", "extracts", "pdf")}
MAX_LINKS = 150
MAX_TABLE_ROWS = 100
MAX_TABLES = 20
KEEP_SHOTS = 40

AD_HOSTS = [
    "doubleclick.net",
    "googlesyndication.com",
    "googleadservices.com",
    "adservice.google.com",
    "google-analytics.com",
    "taboola.com",
    "outbrain.com",
    "adnxs.com",
    "criteo.com",
    "scorecardresearch.com",
    "hotjar.com",
]

_ACTIONS = ("click", "fill", "select", "hover", "scroll", "press")
_ROLES_CLICK = [
    "button", "link", "tab", "menuitem", "checkbox", "radio", "option",
    "switch", "treeitem", "menuitemcheckbox", "menuitemradio",
]
_ROLES_FILL = ["textbox", "searchbox", "combobox", "spinbutton", "listbox"]
_FILLABLE = (
    "input:not([type=hidden]), textarea, select, [contenteditable], "
    "[role=textbox], [role=searchbox], [role=combobox], [role=listbox]"
)

_BLOCKER_JS = r"""() => {
  const text = (document.body ? document.body.innerText : '').slice(0, 5000).toLowerCase();
  const vis = e => {
    const r = e.getBoundingClientRect();
    const s = getComputedStyle(e);
    return r.width > 0 && r.height > 0 && s.visibility !== 'hidden' && s.display !== 'none';
  };
  const any = q => [...document.querySelectorAll(q)].some(vis);
  const reasons = [];
  if (any('input[type=password]')) reasons.push('login_form');
  if (any('iframe[src*="recaptcha"],iframe[src*="hcaptcha"],iframe[src*="challenges.cloudflare"],.g-recaptcha,.h-captcha,.cf-turnstile')) reasons.push('captcha');
  if (/verify you are (a )?human|are you a robot|captcha|unusual traffic|press (&|and) hold/.test(text)) reasons.push('captcha');
  if (/verification code|one-time (code|password)|two-factor|2-step|authenticator app|enter the code|security code|confirm it'?s you/.test(text)) reasons.push('2fa');
  return [...new Set(reasons)];
}"""

_INSPECT_JS = r"""(o) => {
  const SEL = 'a[href],button,input:not([type=hidden]),textarea,select,summary,[role=button],[role=link],[role=tab],[role=menuitem],[role=checkbox],[role=radio],[role=switch],[role=combobox],[role=textbox],[role=searchbox],[contenteditable=""],[contenteditable=true]';
  document.querySelectorAll('[data-revan-idx]').forEach(e => e.removeAttribute('data-revan-idx'));
  const norm = s => (s || '').replace(/\s+/g, ' ').trim();
  const items = [];
  let total = 0;
  for (const e of document.querySelectorAll(SEL)) {
    const r = e.getBoundingClientRect();
    if (r.width < 2 || r.height < 2) continue;
    const s = getComputedStyle(e);
    if (s.visibility === 'hidden' || s.display === 'none') continue;
    if (o.viewportOnly && (r.bottom < 0 || r.top > innerHeight)) continue;
    total++;
    if (items.length >= o.max) continue;
    const idx = items.length + 1;
    e.setAttribute('data-revan-idx', idx);
    const tag = e.tagName.toLowerCase();
    const isField = tag === 'input' || tag === 'textarea' || tag === 'select';
    const kind = e.getAttribute('role') || (tag === 'input' ? 'input:' + (e.type || 'text') : tag);
    const assoc = e.labels && e.labels[0] ? e.labels[0].innerText : '';
    const label = norm(e.getAttribute('aria-label') || assoc || (isField ? '' : e.innerText) || e.title || e.getAttribute('alt') || '').slice(0, 60);
    let line = '[' + idx + '] ' + kind + (label ? ' "' + label + '"' : '');
    if (e.placeholder) line += ' ph="' + norm(e.placeholder).slice(0, 40) + '"';
    if (isField && e.type !== 'password' && e.type !== 'checkbox' && e.type !== 'radio' && e.value) line += ' val="' + norm(e.value).slice(0, 30) + '"';
    if (e.checked) line += ' checked';
    if (e.disabled) line += ' disabled';
    if (tag === 'a') line += ' -> ' + (e.getAttribute('href') || '').slice(0, 60);
    items.push(line);
  }
  return {
    items, total,
    y: Math.round(scrollY),
    max: Math.max(0, Math.round(document.documentElement.scrollHeight - innerHeight)),
    iframes: document.querySelectorAll('iframe').length
  };
}"""

_MD_JS = r"""(root) => {
  const SKIP = new Set(['SCRIPT','STYLE','NOSCRIPT','SVG','TEMPLATE','IFRAME','CANVAS']);
  const hidden = e => e.hidden || e.getAttribute('aria-hidden') === 'true' || getComputedStyle(e).display === 'none';
  const clean = s => s.replace(/\s+/g, ' ');
  const table = t => {
    const rows = [...t.rows].map(r => [...r.cells].map(c => clean(c.innerText).trim().replace(/\|/g, '\\|')));
    if (!rows.length) return '';
    const w = Math.max(...rows.map(r => r.length));
    const pad = r => r.concat(Array(w - r.length).fill(''));
    const [h, ...rest] = rows.map(pad);
    return '\n\n| ' + h.join(' | ') + ' |\n|' + h.map(() => '---').join('|') + '|\n' + rest.map(r => '| ' + r.join(' | ') + ' |').join('\n') + '\n\n';
  };
  const walk = n => {
    if (n.nodeType === 3) return clean(n.textContent);
    if (n.nodeType !== 1 || SKIP.has(n.tagName.toUpperCase()) || hidden(n)) return '';
    const tag = n.tagName.toLowerCase();
    const kids = () => [...n.childNodes].map(walk).join('');
    if (/^h[1-6]$/.test(tag)) return '\n\n' + '#'.repeat(+tag[1]) + ' ' + kids().trim() + '\n\n';
    switch (tag) {
      case 'br': return '\n';
      case 'hr': return '\n\n---\n\n';
      case 'li': return '\n- ' + kids().trim();
      case 'a': { const t = kids().trim(); return t && n.href ? '[' + t + '](' + n.href + ')' : t; }
      case 'strong': case 'b': { const t = kids().trim(); return t ? '**' + t + '**' : ''; }
      case 'em': case 'i': { const t = kids().trim(); return t ? '*' + t + '*' : ''; }
      case 'code': return '`' + n.textContent + '`';
      case 'pre': return '\n\n```\n' + n.innerText + '\n```\n\n';
      case 'img': return n.alt ? '![' + n.alt + ']' : '';
      case 'table': return table(n);
      case 'p': case 'blockquote': case 'ul': case 'ol': case 'section': case 'article':
      case 'div': case 'main': case 'header': case 'footer': case 'nav': case 'aside':
      case 'form': case 'fieldset': case 'dl': case 'dt': case 'dd': case 'tr':
        return '\n' + kids() + '\n';
      default: return kids();
    }
  };
  return walk(root).replace(/[ \t]+\n/g, '\n').replace(/\n{3,}/g, '\n\n').trim();
}"""

_LINKS_JS = r"""(root) => [...root.querySelectorAll('a[href]')]
  .map(a => ({text: (a.innerText || a.getAttribute('aria-label') || a.title || '').trim().replace(/\s+/g, ' ').slice(0, 100), href: a.href}))
  .filter(l => l.href && !l.href.startsWith('javascript:'))"""

_TABLES_JS = r"""(root) => {
  const tables = root.matches('table') ? [root] : [...root.querySelectorAll('table')];
  return tables.map(t => {
    const rows = [...t.rows].map(r => [...r.cells].map(c => c.innerText.replace(/\s+/g, ' ').trim()));
    const head = t.tHead && t.tHead.rows.length > 0;
    return {headers: head ? rows[0] : [], rows: head ? rows.slice(1) : rows};
  }).filter(t => t.rows.length);
}"""

_HTML_JS = r"""(e) => {
  const c = e.cloneNode(true);
  c.querySelectorAll('script,style,noscript,svg,iframe').forEach(x => x.remove());
  return c.outerHTML;
}"""

_DESCRIBE_JS = r"""(e) => ({
  tag: e.tagName.toLowerCase(),
  role: e.getAttribute('role') || '',
  text: (e.innerText || e.value || e.getAttribute('aria-label') || e.placeholder || '').trim().replace(/\s+/g, ' ').slice(0, 60),
  y: Math.round(e.getBoundingClientRect().top + scrollY)
})"""

_OCR_HANDLER: Optional[Callable[[str], Any]] = None


def set_ocr_handler(handler: Callable[[str], Any]) -> None:
    """Register the local OCR pipeline: handler(image_path) -> str | dict with 'text' (sync or async)."""
    global _OCR_HANDLER
    _OCR_HANDLER = handler


def _default_ocr(path: str) -> str:
    import pytesseract
    from PIL import Image

    return pytesseract.image_to_string(Image.open(path))


async def _run_ocr(path: Path) -> str:
    handler = _OCR_HANDLER or _default_ocr
    if inspect.iscoroutinefunction(handler):
        out = await handler(str(path))
    else:
        out = await asyncio.get_running_loop().run_in_executor(None, handler, str(path))
        if inspect.isawaitable(out):
            out = await out
    if isinstance(out, dict):
        out = out.get("text") or out.get("result") or json.dumps(out, ensure_ascii=False)
    return str(out or "").strip()


def _stamp() -> str:
    return datetime.now().strftime("%Y%m%d_%H%M%S_%f")[:-3]


def _unique(directory: Path, name: str) -> Path:
    path = directory / name
    stem, suffix, n = path.stem, path.suffix, 1
    while path.exists():
        path = directory / f"{stem}_{n}{suffix}"
        n += 1
    return path


def _prune(directory: Path, keep: int) -> None:
    files = sorted(directory.glob("*"), key=lambda p: p.stat().st_mtime, reverse=True)
    for old in files[keep:]:
        with contextlib.suppress(OSError):
            old.unlink()


def _normalize(url: str) -> str:
    url = url.strip()
    if "://" in url or re.match(r"^(about|data|file|chrome):", url):
        return url
    return "https://" + url


def _chrome_args() -> list:
    rules = ", ".join(f"MAP {prefix}{host} ~NOTFOUND" for host in AD_HOSTS for prefix in ("", "*."))
    return [
        "--disable-dev-shm-usage",
        "--disable-blink-features=AutomationControlled",
        "--disable-background-networking",
        "--disable-component-update",
        "--disable-features=Translate,MediaRouter,OptimizationHints",
        "--autoplay-policy=user-gesture-required",
        "--renderer-process-limit=3",
        "--no-first-run",
        "--no-default-browser-check",
        f"--host-resolver-rules={rules}",
    ]


def _clear_stale_lock() -> bool:
    running = subprocess.run(
        ["pgrep", "-f", f"user-data-dir={PROFILE}"], capture_output=True, text=True
    )
    if running.stdout.strip():
        return False
    removed = False
    for name in ("SingletonLock", "SingletonCookie", "SingletonSocket"):
        lock = PROFILE / name
        if lock.exists() or lock.is_symlink():
            lock.unlink(missing_ok=True)
            removed = True
    return removed


class _Browser:
    def __init__(self) -> None:
        self.pw = None
        self.ctx = None
        self.page: Optional[Page] = None
        self.mode = DEFAULT_MODE if DEFAULT_MODE in MODES else "headed"
        self.block_media = True
        self.block_images = False
        self.lock = asyncio.Lock()
        self.last_tabs: list = []
        self.last_active = 0
        self.hitl: Optional[dict] = None
        self.downloads: list = []
        self.dialogs: list = []
        self.notes: list = []
        self.downloading = 0
        self._route = None
        self._cookie_sig = ""
        self._cookie_saved = 0.0

    async def save_cookies(self, force: bool = False) -> None:
        if self.ctx is None:
            return
        now = time.monotonic()
        if not force and now - self._cookie_saved < 5:
            return
        self._cookie_saved = now
        try:
            blob = json.dumps(await self.ctx.cookies(), sort_keys=True)
        except PWError:
            return
        if blob == self._cookie_sig:
            return
        self._cookie_sig = blob
        COOKIE_JAR.parent.mkdir(parents=True, exist_ok=True)
        tmp = COOKIE_JAR.with_suffix(".tmp")
        tmp.write_text(blob, encoding="utf-8")
        os.chmod(tmp, 0o600)
        tmp.replace(COOKIE_JAR)

    async def restore_cookies(self) -> None:
        if not COOKIE_JAR.exists():
            return
        try:
            saved = json.loads(COOKIE_JAR.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        present = {(c["name"], c["domain"], c["path"]) for c in await self.ctx.cookies()}
        now = time.time()
        for cookie in saved:
            if (cookie["name"], cookie["domain"], cookie["path"]) in present:
                continue
            expires = cookie.get("expires", -1)
            if expires != -1 and expires < now:
                continue
            if expires == -1:
                cookie["expires"] = now + 30 * 86400
            with contextlib.suppress(PWError):
                await self.ctx.add_cookies([cookie])

    def _on_close(self, ctx) -> None:
        if self.ctx is ctx:
            self.ctx = None
            self.page = None

    def _attach(self, page: Page) -> None:
        page.on("dialog", lambda d: asyncio.ensure_future(self._on_dialog(d)))
        page.on("download", lambda d: asyncio.ensure_future(self._on_download(d)))

    async def _on_dialog(self, dialog) -> None:
        self.dialogs.append(f"{dialog.type}: {dialog.message[:200]}")
        with contextlib.suppress(PWError):
            await dialog.accept()

    async def _on_download(self, download) -> None:
        self.downloading += 1
        try:
            name = re.sub(r"[^\w.\- ]", "_", download.suggested_filename) or "download"
            dest = _unique(DIRS["downloads"], name)
            await download.save_as(str(dest))
            self.downloads.append({"file": str(dest), "url": download.url})
        except PWError as e:
            self.downloads.append({"error": str(e).splitlines()[0][:200], "url": download.url})
        finally:
            self.downloading -= 1

    async def _launch(self) -> None:
        if self.mode == "headed" and not (os.getenv("DISPLAY") or os.getenv("WAYLAND_DISPLAY")):
            self.mode = "headless"
            self.notes.append("No display found for headed mode; running headless.")
        if self.pw is None:
            self.pw = await async_playwright().start()
        PROFILE.mkdir(parents=True, exist_ok=True)
        headless = self.mode == "headless"
        kwargs: dict = dict(
            headless=headless,
            channel=CHANNEL,
            args=_chrome_args(),
            ignore_default_args=["--enable-automation"],
            accept_downloads=True,
        )
        if headless:
            kwargs["viewport"] = VIEWPORT
        else:
            kwargs["no_viewport"] = True
        for attempt in (1, 2):
            try:
                self.ctx = await self.pw.chromium.launch_persistent_context(str(PROFILE), **kwargs)
                break
            except PWError:
                if attempt == 1 and _clear_stale_lock():
                    continue
                raise
        self.ctx.set_default_timeout(ACTION_TIMEOUT_MS)
        self.ctx.set_default_navigation_timeout(NAV_TIMEOUT_MS)
        self.ctx.on("close", self._on_close)
        self.ctx.on("page", self._attach)
        for page in self.ctx.pages:
            self._attach(page)
        self._route = None
        self.page = None
        await self.restore_cookies()
        await self.apply_blocking()

    async def apply_blocking(self) -> None:
        if self.ctx is None:
            return
        if self._route is not None:
            with contextlib.suppress(PWError):
                await self.ctx.unroute("**/*", self._route)
            self._route = None
        blocked = set()
        if self.block_media:
            blocked |= {"media", "font"}
        if self.block_images:
            blocked.add("image")
        if not blocked:
            return

        async def route(r):
            if r.request.resource_type in blocked:
                await r.abort()
            else:
                await r.continue_()

        self._route = route
        await self.ctx.route("**/*", route)

    def live_pages(self) -> list:
        return [p for p in self.ctx.pages if not p.is_closed()] if self.ctx else []

    async def ensure(self) -> Page:
        if self.ctx is None:
            await self._launch()
            if self.last_tabs:
                await self._open_tabs(self.last_tabs, self.last_active)
        if self.page is None or self.page.is_closed():
            pages = self.live_pages()
            self.page = pages[-1] if pages else await self.ctx.new_page()
        return self.page

    async def _open_tabs(self, urls: list, active: int) -> None:
        pages = self.live_pages()
        while len(pages) < len(urls):
            pages.append(await self.ctx.new_page())

        async def go(page: Page, url: str) -> None:
            with contextlib.suppress(PWError):
                await page.goto(url, wait_until="domcontentloaded", timeout=15000)

        await asyncio.gather(*(go(p, u) for p, u in zip(pages, urls)))
        for extra in pages[len(urls):]:
            with contextlib.suppress(PWError):
                await extra.close()
        kept = pages[: len(urls)]
        if kept:
            self.page = kept[min(active, len(kept) - 1)]
            with contextlib.suppress(PWError):
                await self.page.bring_to_front()

    def tab_snapshot(self) -> tuple:
        pages = [p for p in self.live_pages() if p.url not in ("", "about:blank")]
        urls = [p.url for p in pages]
        active = pages.index(self.page) if self.page in pages else 0
        return urls, active

    def remember_tabs(self) -> None:
        urls, active = self.tab_snapshot()
        if urls:
            self.last_tabs, self.last_active = urls, active

    async def set_mode(self, mode: str) -> bool:
        if mode == self.mode:
            return False
        if self.ctx is None:
            self.mode = mode
            return True
        urls, active = self.tab_snapshot()
        await self.save_cookies(force=True)
        cookies = await self.ctx.cookies()
        old, self.ctx, self.page = self.ctx, None, None
        with contextlib.suppress(PWError):
            await old.close()
        self.mode = mode
        await self._launch()
        if cookies:
            with contextlib.suppress(PWError):
                await self.ctx.add_cookies(cookies)
        if urls:
            await self._open_tabs(urls, active)
        return True

    async def new_tab(self) -> Page:
        while len(self.live_pages()) >= MAX_TABS:
            victim = next((p for p in self.live_pages() if p is not self.page), None)
            if victim is None:
                break
            await victim.close()
        self.page = await self.ctx.new_page()
        return self.page

    async def shot(self, page: Page, prefix: str, png: bool = False,
                   locator: Optional[Locator] = None, **kw) -> Path:
        path = DIRS["shots"] / f"{prefix}_{_stamp()}.{'png' if png else 'jpg'}"
        opts: dict = {"path": str(path)}
        if not png:
            opts.update(type="jpeg", quality=60)
        if locator is not None:
            await locator.screenshot(**opts)
        else:
            await page.screenshot(**opts, **kw)
        _prune(DIRS["shots"], KEEP_SHOTS)
        return path

    async def check_hitl(self, page: Page) -> Optional[dict]:
        try:
            reasons = list(await page.evaluate(_BLOCKER_JS))
        except PWError:
            return None
        if re.search(r"/(checkpoint|two_step|2fa|challenge)", page.url) and "checkpoint" not in reasons:
            reasons.append("checkpoint")
        if not reasons:
            self.hitl = None
            return None
        key = (page.url, tuple(reasons))
        if self.hitl is None or self.hitl["key"] != key:
            shot = await self.shot(page, "hitl")
            self.hitl = {
                "key": key,
                "reasons": reasons,
                "screenshot": str(shot),
                "instruction": (
                    "Browser left open on this tab. Ask the user for the needed input "
                    "(credentials, OTP) or to solve the CAPTCHA in the visible window, then "
                    "continue with browser_interact on this same tab once they reply."
                ),
            }
        return {k: v for k, v in self.hitl.items() if k != "key"}

    async def result(self, page: Page, **extra) -> dict:
        title = ""
        with contextlib.suppress(PWError):
            title = (await page.title())[:120]
        out = {
            "ok": True,
            "url": page.url,
            "title": title,
            "tabs": len(self.live_pages()),
            "mode": self.mode,
        }
        out.update({k: v for k, v in extra.items() if v is not None})
        hitl = await self.check_hitl(page)
        if hitl:
            out["hitl"] = hitl
        if self.downloads:
            out["downloads"], self.downloads = self.downloads, []
        if self.dialogs:
            out["dialogs"], self.dialogs = self.dialogs, []
        if self.notes:
            out["notes"], self.notes = self.notes, []
        self.remember_tabs()
        return out

    async def shutdown(self) -> None:
        await self.save_cookies(force=True)
        ctx, pw = self.ctx, self.pw
        self.ctx = self.page = self.pw = self._route = None
        self.last_tabs, self.last_active, self.hitl = [], 0, None
        if ctx is not None:
            with contextlib.suppress(PWError):
                await ctx.close()
        if pw is not None:
            with contextlib.suppress(Exception):
                await pw.stop()


_LOOP: Optional[asyncio.AbstractEventLoop] = None
_BROWSER: Optional[_Browser] = None
_BOOT_LOCK = threading.Lock()


def _boot() -> None:
    with _BOOT_LOCK:
        if _LOOP is not None:
            return
        for directory in DIRS.values():
            directory.mkdir(parents=True, exist_ok=True)
        ready = threading.Event()

        def run() -> None:
            global _LOOP, _BROWSER
            loop = asyncio.new_event_loop()
            asyncio.set_event_loop(loop)
            _BROWSER = _Browser()
            _LOOP = loop
            ready.set()
            loop.run_forever()

        threading.Thread(target=run, name="revan-browser", daemon=True).start()
        ready.wait()


def B() -> _Browser:
    _boot()
    return _BROWSER


def _fail(e: BaseException) -> dict:
    raw = str(e).strip()
    detail = raw.splitlines()[0][:300] if raw else type(e).__name__
    low = raw.lower()
    if isinstance(e, ValueError):
        code, hint = "bad_args", None
    elif isinstance(e, PWTimeout):
        code = "timeout"
        hint = "Element may be hidden, disabled or covered. Try browser_inspect_elements, scroll, or a different target."
    elif "detached" in low or "not attached" in low or "context was destroyed" in low:
        code = "detached"
        hint = "Page changed during the action. Call browser_inspect_elements and retry."
    elif "executable doesn't exist" in low:
        code, hint = "not_installed", "Run: playwright install chromium"
    elif "missing x server" in low or "no display" in low:
        code, hint = "no_display", "Use mode='headless' or check WSLg (echo $DISPLAY)."
    elif "net::err" in low:
        code, hint = "navigation_failed", "Check the URL and network, then retry."
    elif "has been closed" in low or "target closed" in low or "browser closed" in low:
        code, hint = "session_closed", "Browser went away. The next call relaunches it and restores tabs."
    else:
        code, hint = "error", None
    out = {"ok": False, "error": code, "detail": detail}
    if hint:
        out["hint"] = hint
    return out


def _bad(detail: str, hint: Optional[str] = None) -> dict:
    out = {"ok": False, "error": "bad_args", "detail": detail}
    if hint:
        out["hint"] = hint
    return out


async def _guarded(fn, args, kwargs) -> dict:
    async with _BROWSER.lock:
        try:
            out = await fn(*args, **kwargs)
            await _BROWSER.save_cookies()
            return out
        except Exception as e:
            return _fail(e)


def tool(fn):
    @functools.wraps(fn)
    async def wrapper(*args, **kwargs):
        _boot()
        future = asyncio.run_coroutine_threadsafe(_guarded(fn, args, kwargs), _LOOP)
        return await asyncio.wrap_future(future)

    return wrapper


def _by_selector(page: Page, selector: str) -> Locator:
    s = selector.strip()
    if s.startswith("@") and s[1:].isdigit():
        return page.locator(f'[data-revan-idx="{s[1:]}"]')
    return page.locator(s)


def _union(locators) -> Locator:
    items = list(locators)
    out = items[0]
    for item in items[1:]:
        out = out.or_(item)
    return out


def _tiers(page: Page, action: str, target: str, role: Optional[str]) -> list:
    exact = re.compile(rf"^\s*{re.escape(target)}\s*$", re.I)
    partial = re.compile(re.escape(target), re.I)
    tiers = []
    for label, pat in (("exact", exact), ("partial", partial)):
        if action in ("fill", "select"):
            fillable = page.locator(_FILLABLE)
            roles = [role] if role else _ROLES_FILL
            tiers.append((
                f"{label}:field",
                _union([
                    page.get_by_label(pat).and_(fillable),
                    page.get_by_placeholder(pat).and_(fillable),
                    *[page.get_by_role(r, name=pat) for r in roles],
                ]),
            ))
        else:
            roles = [role] if role else _ROLES_CLICK
            tiers.append((f"{label}:role", _union(page.get_by_role(r, name=pat) for r in roles)))
            if not role:
                tiers.append((
                    f"{label}:text",
                    _union([
                        page.get_by_label(pat),
                        page.get_by_text(pat),
                        page.get_by_title(pat),
                        page.get_by_alt_text(pat),
                        page.get_by_placeholder(pat),
                    ]),
                ))
    return tiers


async def _visible(loc: Locator, limit: int = 12) -> list:
    hits = []
    for i in range(min(await loc.count(), limit)):
        el = loc.nth(i)
        if await el.is_visible():
            hits.append(el)
    return hits


async def _find(page: Page, action: str, selector, target, role) -> tuple:
    if selector:
        loc = _by_selector(page, selector)
        if target:
            loc = loc.filter(has_text=re.compile(re.escape(target), re.I))
        return await _visible(loc), "selector"
    for name, loc in _tiers(page, action, target, role):
        hits = await _visible(loc)
        if hits:
            return hits, name
    return [], None


async def _describe(el: Locator, index: Optional[int] = None) -> dict:
    info = await el.evaluate(_DESCRIBE_JS)
    if index is not None:
        info = {"index": index, **info}
    return info


async def _resolve(page: Page, action: str, selector, target, role, index) -> tuple:
    deadline = time.monotonic() + RESOLVE_WAIT_MS / 1000
    while True:
        hits, tier = await _find(page, action, selector, target, role)
        if hits or time.monotonic() >= deadline:
            break
        await asyncio.sleep(0.3)
    if not hits:
        what = selector or target
        hint = (
            "Selector index is stale. Call browser_inspect_elements again."
            if selector and selector.startswith("@")
            else "No visible match. Call browser_inspect_elements to see what is on the page, or scroll."
        )
        return None, {"ok": False, "error": "not_found", "detail": f"No visible element for {what!r}", "hint": hint}
    if index is not None:
        if 0 <= index < len(hits):
            return hits[index], None
        return None, _bad(f"index {index} out of range (0-{len(hits) - 1})")
    if len(hits) > 1:
        candidates = [await _describe(h, i) for i, h in enumerate(hits[:8])]
        return None, {
            "ok": False,
            "error": "ambiguous",
            "matches": len(hits),
            "candidates": candidates,
            "hint": "Ask the user which one, then repeat with index=N, a role, or a more specific selector.",
        }
    return hits[0], None


async def _scroll(page: Page, el: Optional[Locator], amount: Optional[str]) -> None:
    if el is not None:
        await el.scroll_into_view_if_needed()
        return
    a = (amount or "down").strip().lower()
    js = {
        "down": "window.scrollBy(0, innerHeight * 0.8)",
        "up": "window.scrollBy(0, -innerHeight * 0.8)",
        "top": "window.scrollTo(0, 0)",
        "bottom": "window.scrollTo(0, document.documentElement.scrollHeight)",
    }.get(a)
    if js is None:
        js = f"window.scrollBy(0, {int(a)})"
    await page.evaluate(js)


async def _perform(page: Page, action: str, el: Optional[Locator], text, key) -> None:
    if action == "click":
        try:
            await el.click()
        except PWError as e:
            if "intercepts pointer events" not in str(e):
                raise
            await el.evaluate("e => e.click()")
    elif action == "hover":
        await el.hover()
    elif action == "fill":
        try:
            await el.fill(text)
        except PWError as e:
            if "is not an <input>" not in str(e):
                raise
            await el.click()
            await page.keyboard.press("Control+A")
            await page.keyboard.insert_text(text)
    elif action == "select":
        tag = await el.evaluate("e => e.tagName.toLowerCase()")
        if tag == "select":
            try:
                await el.select_option(label=text)
            except PWError:
                await el.select_option(value=text)
        else:
            await el.click()
            option = page.get_by_role("option", name=re.compile(re.escape(text), re.I)).first
            await option.click()
    elif action == "press":
        await (el.press(key) if el is not None else page.keyboard.press(key))
    elif action == "scroll":
        await _scroll(page, el, text)


async def _settle(b: _Browser, page: Page, before: set) -> bool:
    await asyncio.sleep(0.5)
    waited = 0.0
    while b.downloading and waited < 15:
        await asyncio.sleep(0.25)
        waited += 0.25
    new = [p for p in b.live_pages() if p not in before]
    if new:
        b.page = new[-1]
        with contextlib.suppress(PWError):
            await b.page.bring_to_front()
            await b.page.wait_for_load_state("domcontentloaded", timeout=5000)
        return True
    with contextlib.suppress(PWError):
        await page.wait_for_load_state("domcontentloaded", timeout=2500)
    return False


def _is_stale(e: BaseException) -> bool:
    low = str(e).lower()
    return "detached" in low or "not attached" in low or "context was destroyed" in low


@tool
async def browser_navigate(url: str, mode: Optional[str] = None, new_tab: bool = False) -> dict:
    """Open a URL in the active tab (or a new tab). mode=None keeps the current mode."""
    b = B()
    if mode:
        if mode not in MODES:
            return _bad("mode must be 'headed' or 'headless'")
        await b.set_mode(mode)
    page = await b.ensure()
    if new_tab and page.url not in ("", "about:blank"):
        page = await b.new_tab()
    warning = status = None
    try:
        resp = await page.goto(_normalize(url), wait_until="domcontentloaded")
        status = resp.status if resp else None
    except PWTimeout:
        warning = "Navigation timed out; page may be partially loaded."
    except PWError as e:
        if "download is starting" not in str(e).lower():
            raise
        warning = "URL triggered a file download."
        await asyncio.sleep(1)
    with contextlib.suppress(PWError):
        await page.wait_for_load_state("networkidle", timeout=IDLE_TIMEOUT_MS)
    return await b.result(page, status=status, warning=warning)


@tool
async def browser_interact(
    action: str,
    selector: Optional[str] = None,
    target_text: Optional[str] = None,
    text: Optional[str] = None,
    key: Optional[str] = None,
    role: Optional[str] = None,
    index: Optional[int] = None,
) -> dict:
    """click | fill | select | hover | scroll | press on the live active tab."""
    action = (action or "").lower()
    if action not in _ACTIONS:
        return _bad(f"action must be one of {', '.join(_ACTIONS)}")
    if action in ("click", "fill", "select", "hover") and not (selector or target_text):
        return _bad("selector or target_text is required for this action")
    if action in ("fill", "select") and text is None:
        return _bad("text is required for this action")
    if action == "press" and not key:
        return _bad("key is required for press")
    if action == "scroll" and not (selector or target_text) and text:
        try:
            if text.strip().lower() not in ("down", "up", "top", "bottom"):
                int(text)
        except ValueError:
            return _bad("scroll text must be down, up, top, bottom or a pixel count")

    b = B()
    page = await b.ensure()
    before = set(b.live_pages())
    matched = None
    for attempt in (1, 2):
        try:
            el = None
            if selector or target_text:
                el, err = await _resolve(page, action, selector, target_text, role, index)
                if err:
                    return err
                matched = await _describe(el)
            await _perform(page, action, el, text, key)
            break
        except PWError as e:
            if attempt == 1 and _is_stale(e):
                await asyncio.sleep(0.4)
                continue
            raise
    opened = await _settle(b, page, before)
    page = await b.ensure()
    extra: dict = {"action": action, "matched": matched}
    if action == "fill":
        extra["chars"] = len(text)
    if opened:
        extra["new_tab"] = True
    if action == "scroll":
        with contextlib.suppress(PWError):
            y, mx = await page.evaluate(
                "[Math.round(scrollY), Math.max(0, Math.round(document.documentElement.scrollHeight - innerHeight))]"
            )
            extra["scroll"] = {"y": y, "max": mx}
    return await b.result(page, **extra)


def _clip(text: str, max_chars: int, ext: str) -> tuple:
    if len(text) <= max_chars:
        return text, None
    path = DIRS["extracts"] / f"extract_{_stamp()}.{ext}"
    path.write_text(text, encoding="utf-8")
    _prune(DIRS["extracts"], 30)
    return text[:max_chars], str(path)


async def _save_pdf(b: _Browser, page: Page, out: Path) -> str:
    out.parent.mkdir(parents=True, exist_ok=True)
    if b.mode == "headless":
        await page.pdf(path=str(out), format="A4", print_background=True)
        return "live"
    state = await b.ctx.storage_state()
    browser = await b.pw.chromium.launch(headless=True, channel=CHANNEL)
    try:
        ctx = await browser.new_context(storage_state=state)
        clone = await ctx.new_page()
        await clone.goto(page.url, wait_until="domcontentloaded", timeout=NAV_TIMEOUT_MS)
        with contextlib.suppress(PWError):
            await clone.wait_for_load_state("networkidle", timeout=IDLE_TIMEOUT_MS)
        await clone.pdf(path=str(out), format="A4", print_background=True)
    finally:
        await browser.close()
    return "reloaded"


@tool
async def browser_extract(
    format: str = "markdown",
    selector: Optional[str] = None,
    max_chars: int = 12000,
    path: Optional[str] = None,
) -> dict:
    """Extract markdown | text | html | links | tables from the live DOM, or save the page as pdf."""
    fmt = (format or "markdown").lower()
    if fmt not in ("markdown", "text", "html", "links", "tables", "pdf"):
        return _bad("format must be markdown, text, html, links, tables or pdf")
    b = B()
    page = await b.ensure()
    if fmt == "pdf":
        out = Path(path).expanduser() if path else DIRS["pdf"] / f"page_{_stamp()}.pdf"
        source = await _save_pdf(b, page, out)
        return {"ok": True, "format": "pdf", "path": str(out), "source": source, "url": page.url}
    loc = (_by_selector(page, selector) if selector else page.locator("body")).first
    if await loc.count() == 0:
        return {"ok": False, "error": "not_found", "detail": f"No element for {selector!r}",
                "hint": "Check the selector or call browser_inspect_elements."}
    if fmt in ("links", "tables"):
        items = await loc.evaluate(_LINKS_JS if fmt == "links" else _TABLES_JS)
        total = len(items)
        if fmt == "links":
            items = items[:MAX_LINKS]
        else:
            items = [{"headers": t["headers"], "rows": t["rows"][:MAX_TABLE_ROWS]} for t in items[:MAX_TABLES]]
        return {"ok": True, "format": fmt, "url": page.url, "total": total, "content": items}
    if fmt == "markdown":
        content = await loc.evaluate(_MD_JS)
    elif fmt == "text":
        content = await loc.inner_text()
    else:
        content = await loc.evaluate(_HTML_JS)
    ext = {"markdown": "md", "text": "txt", "html": "html"}[fmt]
    clipped, saved = _clip(content, max_chars, ext)
    out = {"ok": True, "format": fmt, "url": page.url, "content": clipped}
    if saved:
        out.update(truncated=True, total_chars=len(content), saved_to=saved)
    return out


@tool
async def browser_capture_and_ocr(
    selector: Optional[str] = None,
    full_page: bool = False,
    ocr: bool = True,
    max_chars: int = 8000,
) -> dict:
    """Screenshot the viewport, full page, or one element, then run it through the local OCR pipeline."""
    b = B()
    page = await b.ensure()
    if selector:
        loc = _by_selector(page, selector).first
        if await loc.count() == 0:
            return {"ok": False, "error": "not_found", "detail": f"No element for {selector!r}",
                    "hint": "Check the selector or call browser_inspect_elements."}
        await loc.scroll_into_view_if_needed()
        image = await b.shot(page, "capture", png=True, locator=loc)
    else:
        image = await b.shot(page, "capture", png=True, full_page=full_page)
    out: dict = {"ok": True, "image": str(image), "url": page.url}
    if ocr:
        try:
            text = await _run_ocr(image)
            clipped, saved = _clip(text, max_chars, "txt")
            out["text"] = clipped
            if saved:
                out.update(truncated=True, saved_to=saved)
        except Exception as e:
            out["ocr_error"] = str(e).splitlines()[0][:200] if str(e) else type(e).__name__
            out["hint"] = "Register the local OCR pipeline with set_ocr_handler(fn)."
    hitl = await b.check_hitl(page)
    if hitl:
        out["hitl"] = hitl
    return out


@tool
async def browser_inspect_elements(max_items: int = 80, viewport_only: bool = False) -> dict:
    """Indexed map of visible interactive elements. Use selector='@N' in browser_interact to target [N]."""
    b = B()
    page = await b.ensure()
    data = await page.evaluate(_INSPECT_JS, {"max": max(1, min(max_items, 300)), "viewportOnly": viewport_only})
    out = {
        "ok": True,
        "url": page.url,
        "shown": len(data["items"]),
        "total": data["total"],
        "scroll": {"y": data["y"], "max": data["max"]},
        "elements": data["items"],
    }
    if data["iframes"]:
        out["iframes"] = data["iframes"]
    hitl = await b.check_hitl(page)
    if hitl:
        out["hitl"] = hitl
    return out


@tool
async def browser_tabs(action: str = "list", index: Optional[int] = None, url: Optional[str] = None) -> dict:
    """list | switch | close | new tabs. close without index closes the active tab."""
    action = (action or "list").lower()
    if action not in ("list", "switch", "close", "new"):
        return _bad("action must be list, switch, close or new")
    b = B()
    page = await b.ensure()
    pages = b.live_pages()
    if action == "new":
        page = await b.new_tab()
        if url:
            with contextlib.suppress(PWTimeout):
                await page.goto(_normalize(url), wait_until="domcontentloaded")
        return await b.result(page)
    if action in ("switch", "close"):
        target = page if (action == "close" and index is None) else None
        if target is None:
            if index is None or not 0 <= index < len(pages):
                return _bad(f"index must be 0-{len(pages) - 1}")
            target = pages[index]
        if action == "switch":
            b.page = target
            with contextlib.suppress(PWError):
                await target.bring_to_front()
            return await b.result(target)
        await target.close()
        if b.page is target:
            b.page = None
        page = await b.ensure()
        return await b.result(page, closed=True)
    listing = []
    for i, p in enumerate(pages):
        title = ""
        with contextlib.suppress(PWError):
            title = (await p.title())[:80]
        listing.append({"index": i, "url": p.url, "title": title, "active": p is page})
    return {"ok": True, "tabs": listing}


@tool
async def browser_configure(
    mode: Optional[str] = None,
    block_media: Optional[bool] = None,
    block_images: Optional[bool] = None,
) -> dict:
    """Switch headed/headless without losing tabs or cookies; toggle media/image blocking."""
    b = B()
    switched = False
    if mode:
        if mode not in MODES:
            return _bad("mode must be 'headed' or 'headless'")
        switched = await b.set_mode(mode)
    if block_media is not None:
        b.block_media = bool(block_media)
    if block_images is not None:
        b.block_images = bool(block_images)
    await b.apply_blocking()
    out = {
        "ok": True,
        "mode": b.mode,
        "running": b.ctx is not None,
        "switched": switched,
        "block_media": b.block_media,
        "block_images": b.block_images,
    }
    if b.notes:
        out["notes"], b.notes = b.notes, []
    return out


@tool
async def browser_status() -> dict:
    """Session state without launching anything; re-checks the HITL blocker on the active tab."""
    b = B()
    if b.ctx is None:
        return {"ok": True, "running": False, "mode": b.mode, "restorable_tabs": len(b.last_tabs)}
    page = await b.ensure()
    hitl = await b.check_hitl(page)
    out = {
        "ok": True,
        "running": True,
        "mode": b.mode,
        "url": page.url,
        "tabs": len(b.live_pages()),
        "awaiting_human": bool(hitl),
    }
    if hitl:
        out["hitl"] = hitl
    if b.downloads:
        out["downloads"], b.downloads = b.downloads, []
    return out


@tool
async def browser_close() -> dict:
    """Terminate the session. The profile on disk (cookies, logins) is kept."""
    await B().shutdown()
    return {"ok": True, "closed": True}


def _atexit() -> None:
    if _LOOP is not None and _BROWSER is not None and _BROWSER.ctx is not None:
        with contextlib.suppress(Exception):
            asyncio.run_coroutine_threadsafe(_BROWSER.shutdown(), _LOOP).result(8)


atexit.register(_atexit)


def _spec(name: str, description: str, properties: dict, required: Optional[list] = None) -> dict:
    return {
        "name": name,
        "description": description,
        "parameters": {"type": "object", "properties": properties, "required": required or []},
    }


_S = {"type": "string"}
_I = {"type": "integer"}
_BOOL = {"type": "boolean"}

TOOL_SPECS = [
    _spec(
        "browser_navigate",
        "Open a URL in the persistent browser. Reuses the live session; never resets tabs or cookies.",
        {"url": _S, "mode": {"type": "string", "enum": list(MODES)}, "new_tab": _BOOL},
        ["url"],
    ),
    _spec(
        "browser_interact",
        "Act on the live page: click, fill, select, hover, scroll or press. Target by target_text "
        "(visible text, label, placeholder, aria-label), role, selector (CSS/XPath) or '@N' from "
        "browser_inspect_elements. On 'ambiguous', ask the user or pass index.",
        {
            "action": {"type": "string", "enum": list(_ACTIONS)},
            "selector": _S,
            "target_text": _S,
            "text": _S,
            "key": _S,
            "role": _S,
            "index": _I,
        },
        ["action"],
    ),
    _spec(
        "browser_extract",
        "Read the live DOM as markdown, text, html, links or tables, or save the page as a PDF.",
        {
            "format": {"type": "string", "enum": ["markdown", "text", "html", "links", "tables", "pdf"]},
            "selector": _S,
            "max_chars": _I,
            "path": _S,
        },
    ),
    _spec(
        "browser_capture_and_ocr",
        "Screenshot viewport, full page or one element and OCR it. Returns text and image path.",
        {"selector": _S, "full_page": _BOOL, "ocr": _BOOL, "max_chars": _I},
    ),
    _spec(
        "browser_inspect_elements",
        "Compact indexed list of visible buttons, inputs and links. Use '@N' as selector afterwards.",
        {"max_items": _I, "viewport_only": _BOOL},
    ),
    _spec(
        "browser_tabs",
        "List, switch, close or open tabs.",
        {"action": {"type": "string", "enum": ["list", "switch", "close", "new"]}, "index": _I, "url": _S},
    ),
    _spec(
        "browser_configure",
        "Switch headed/headless without losing the session, or toggle media/image blocking.",
        {"mode": {"type": "string", "enum": list(MODES)}, "block_media": _BOOL, "block_images": _BOOL},
    ),
    _spec("browser_status", "Session state; re-checks whether a login/CAPTCHA/2FA wall is still present.", {}),
    _spec("browser_close", "Close the browser session. Only when the user or agent explicitly asks.", {}),
]

TOOLS = {spec["name"]: globals()[spec["name"]] for spec in TOOL_SPECS}


def _sync(fn):
    inner = fn.__wrapped__

    @functools.wraps(inner)
    def run(*args, **kwargs):
        _boot()
        return asyncio.run_coroutine_threadsafe(_guarded(inner, args, kwargs), _LOOP).result()

    return run


TOOLS_SYNC = {name: _sync(fn) for name, fn in TOOLS.items()}
