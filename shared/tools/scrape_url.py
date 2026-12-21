"""scrape_url tool (sync, self-contained): URL -> clean, token-lean Markdown via Playwright.

HTML is converted inside the browser (DOM walk), so JS-rendered, CSS-hidden, lazy-loaded and
shadow-DOM content is handled on the *rendered* page. The full Markdown is cached on disk and NOT
returned; the model gets a content_id + preview and uses `searchcontent` to pull out relevant parts.
"""
from __future__ import annotations

import time

from playwright.sync_api import TimeoutError as PWTimeout
from playwright.sync_api import sync_playwright

from ._web_cache import CONTENT_ID_PATTERN, content_id_for, read_cache, write_cache
from .base import error_result, first_line, tool, with_error

NAME = "scrape_url"
DESCRIPTION = (
    "Fetch a web page in a real browser (JS-rendered content supported), convert it to "
    "clean Markdown and cache it on disk. Does NOT return the full content: returns JSON "
    "with a content_id, length and short preview. Use searchcontent with the content_id "
    "to pull out the relevant parts."
)

INPUT_SCHEMA = {
    "type": "object",
    "properties": {
        "url": {"type": "string", "minLength": 8, "maxLength": 2048,
                "pattern": "^https?://\\S+$",
                "description": "Absolute http(s) URL to fetch"},
        "selector": {"type": ["string", "null"], "minLength": 1, "maxLength": 200,
                     "description": "CSS selector to force the content root, or null for auto"},
        "locale": {"type": ["string", "null"],
                   "pattern": "^[A-Za-z]{2,3}(-[A-Za-z0-9]{2,8})*$",
                   "description": "Browser locale such as en-US or bn-BD, or null"},
        "timeout_s": {"type": ["integer", "null"], "minimum": 5, "maximum": 120,
                      "description": "Navigation timeout in seconds (null = 30)"},
        "refresh": {"type": ["boolean", "null"],
                    "description": "true bypasses the cache and re-fetches (null = false)"},
    },
    "required": ["url", "selector", "locale", "timeout_s", "refresh"],
    "additionalProperties": False,
}

OUTPUT_SCHEMA = with_error({
    "type": "object",
    "properties": {
        "ok": {"type": "boolean", "const": True},
        "content_id": {"type": "string", "pattern": CONTENT_ID_PATTERN},
        "url": {"type": "string"},
        "final_url": {"type": "string"},
        "title": {"type": "string"},
        "length_chars": {"type": "integer", "minimum": 0},
        "preview": {"type": "string", "maxLength": 500},
        "cached": {"type": "boolean"},
        "fetched_at": {"type": "integer", "description": "Unix time of the fetch"},
    },
    "required": ["ok", "content_id", "url", "final_url", "title",
                 "length_chars", "preview", "cached", "fetched_at"],
    "additionalProperties": False,
})

# Scroll through the page to trigger lazy-loaded images/content.
SCROLL_JS = r"""
async () => {
  await new Promise(done => {
    let y = 0;
    const step = Math.max(400, innerHeight * 0.8);
    const id = setInterval(() => {
      scrollBy(0, step); y += step;
      if (y >= document.documentElement.scrollHeight || y > 30000) {
        clearInterval(id); scrollTo(0, 0); done();
      }
    }, 120);
  });
}
"""

# DOM -> Markdown, runs in the page context.
EXTRACT_JS = r"""
(opts) => {
  const NOISE_TAGS = new Set(['script','style','noscript','template','svg','canvas','iframe','frame',
    'object','embed','video','audio','map','nav','aside','footer','dialog','button','input','select',
    'textarea','option']);
  const NOISE_ROLES = new Set(['banner','contentinfo','complementary','navigation','dialog',
    'alertdialog','search','menu','menubar','toolbar']);
  const STRONG = /(^|[\s_-])(adsbygoogle|advert|advertisement|cookies?|consent|gdpr|popup|modal|taboola|outbrain)($|[\s_-])/i;
  const WEAK = /(^|[\s_-])(ads?|adv|sponsored|sponsor|promo|newsletter|subscribe|share|sharing|social|breadcrumbs?|related|recommended)($|[\s_-])/i;
  const INLINE = new Set(['a','span','strong','b','em','i','u','code','small','sup','sub','mark','abbr',
    'time','cite','q','s','del','ins','img','picture','br','font','bdi','bdo','kbd','var','samp','data',
    'wbr','label','dfn']);
  const MAIN_SEL = 'article, main, [role="main"]';
  const seenImgs = new Set();
  let hasH1 = false;

  // ---------- helpers ----------
  const kids = (n) => {
    if (n.nodeType === 1) {
      if (n.tagName === 'SLOT') {
        const a = n.assignedNodes({ flatten: true });
        return a.length ? a : [...n.childNodes];
      }
      if (n.shadowRoot) return [...n.shadowRoot.childNodes];
    }
    return [...n.childNodes];
  };
  const tidy = (s) => s.replace(/[\u200b\ufeff\u00ad]/g, '')   // keep ZWJ/ZWNJ: needed by Bengali & other scripts
    .split('\n').map(l => l.replace(/[ \t\u00a0]+/g, ' ').trim()).filter(Boolean).join('\n');
  const wrap = (s, m) => {
    const core = s.trim();
    if (!core) return s;
    return (/^\s/.test(s) ? ' ' : '') + m + core + m + (/\s$/.test(s) ? ' ' : '');
  };
  const here = location.href.split('#')[0];

  const clean = (raw, isImg) => {
    if (!raw) return '';
    try {
      const u = new URL(raw.trim(), document.baseURI);
      if (u.protocol !== 'http:' && u.protocol !== 'https:') return '';
      if (!isImg) {
        if (u.hash && u.href.split('#')[0] === here) return '';   // same-page anchor
        for (const k of [...u.searchParams.keys()])
          if (/^(utm_|fbclid$|gclid$|mc_|ref_src$)/i.test(k)) u.searchParams.delete(k);
      }
      let s = u.href;
      try { s = decodeURI(s); } catch (e) {}                       // readable Bengali etc. URLs, fewer tokens
      return s.replace(/ /g, '%20').replace(/\(/g, '%28').replace(/\)/g, '%29');
    } catch (e) { return ''; }
  };

  const skip = (el) => {
    const t = el.tagName.toLowerCase();
    if (NOISE_TAGS.has(t)) return true;
    if (el.hidden || el.getAttribute('aria-hidden') === 'true') return true;
    const role = el.getAttribute('role');
    if (role && NOISE_ROLES.has(role)) return true;
    if (t === 'header' && !opts.selector && !el.closest(MAIN_SEL)) return true;
    const cs = getComputedStyle(el);
    if (cs.display === 'none' || cs.visibility === 'hidden') return true;
    const idc = (el.id || '') + ' ' + (el.getAttribute('class') || '');
    if (STRONG.test(idc)) return true;
    if (WEAK.test(idc) && (el.textContent || '').length < 3000) return true;
    return false;
  };

  const lastOf = (srcset) => {
    if (!srcset) return '';
    const parts = srcset.split(',').map(s => s.trim()).filter(Boolean);
    return parts.length ? parts[parts.length - 1].split(/\s+/)[0] : '';
  };

  const img = (n) => {
    if (skip(n)) return '';
    const w = n.naturalWidth, h = n.naturalHeight;
    if (w && h && Math.max(w, h) < 48) return '';                  // tracking pixels / icons
    const cands = [n.currentSrc, n.getAttribute('data-src'), n.getAttribute('data-lazy-src'),
      n.getAttribute('data-original'), lastOf(n.getAttribute('data-srcset')),
      lastOf(n.getAttribute('srcset')), n.getAttribute('src')];
    let src = '';
    for (const c of cands) { src = clean(c, true); if (src) break; }
    if (!src || seenImgs.has(src)) return '';
    seenImgs.add(src);
    const alt = (n.getAttribute('alt') || '').replace(/[\[\]\s]+/g, ' ').trim();
    return `![${alt}](${src})`;
  };

  // ---------- inline ----------
  const inl = (n) => kids(n).map(inline).join('');
  const inline = (n) => {
    if (n.nodeType === 3) return n.nodeValue.replace(/\s+/g, ' ');
    if (n.nodeType !== 1 || skip(n)) return '';
    const t = n.tagName.toLowerCase();
    switch (t) {
      case 'br': return '\n';
      case 'img': return img(n);
      case 'picture': { const i = n.querySelector('img'); return i ? img(i) : ''; }
      case 'strong': case 'b': return wrap(inl(n), '**');
      case 'em': case 'i': return wrap(inl(n), '*');
      case 'del': case 's': return wrap(inl(n), '~~');
      case 'code': { const s = n.textContent.replace(/\s+/g, ' ').trim(); return s ? '`' + s + '`' : ''; }
      case 'a': {
        const text = tidy(inl(n)).replace(/\n+/g, ' ');
        if (!text || /^[#¶§]$/.test(text)) return '';
        const href = clean(n.getAttribute('href'), false);
        return href ? `[${text}](${href})` : text;
      }
      default: return INLINE.has(t) ? inl(n) : ' ' + inl(n) + ' ';
    }
  };

  // ---------- blocks ----------
  const list = (el, d) => {
    const ordered = el.tagName === 'OL';
    let i = parseInt(el.getAttribute('start') || '1', 10) || 1;
    const lines = [];
    for (const li of kids(el)) {
      if (li.nodeType !== 1 || li.tagName !== 'LI' || skip(li)) continue;
      let text = ''; const nested = [];
      for (const c of kids(li)) {
        if (c.nodeType === 1 && (c.tagName === 'UL' || c.tagName === 'OL')) {
          if (!skip(c)) nested.push(list(c, d + 1));
        } else text += inline(c);
      }
      const t = tidy(text).replace(/\n+/g, ' ');
      if (t) lines.push('  '.repeat(d) + (ordered ? (i++) + '.' : '-') + ' ' + t);
      for (const n of nested) if (n) lines.push(n);
    }
    return lines.join('\n');
  };

  const table = (t) => {
    const rows = [...t.querySelectorAll('tr')].filter(r => r.closest('table') === t && !skip(r));
    const data = rows.map(r => [...r.children].filter(c => /^T[DH]$/.test(c.tagName) && !skip(c))
      .map(c => tidy(inl(c)).replace(/\n+/g, ' ').replace(/\|/g, '\\|'))).filter(r => r.length);
    const w = Math.max(0, ...data.map(r => r.length));
    if (!w) return '';
    if (w === 1) return data.map(r => r[0]).filter(Boolean).join('\n\n');   // layout table
    const out = [];
    data.forEach((r, i) => {
      out.push('| ' + r.concat(Array(w - r.length).fill('')).join(' | ') + ' |');
      if (i === 0) out.push('|' + ' --- |'.repeat(w));
    });
    return out.join('\n');
  };

  const blocks = (parent) => {
    const out = []; let buf = '';
    const flush = () => { const s = tidy(buf); if (s) out.push(s); buf = ''; };
    for (const c of kids(parent)) {
      if (c.nodeType === 3) { buf += c.nodeValue.replace(/\s+/g, ' '); continue; }
      if (c.nodeType !== 1 || skip(c)) continue;
      const t = c.tagName.toLowerCase();
      if (/^h[1-6]$/.test(t)) {
        flush();
        const s = tidy(inl(c)).replace(/\n+/g, ' ').replace(/\*+/g, '');
        if (s) { out.push('#'.repeat(+t[1]) + ' ' + s); if (t === 'h1') hasH1 = true; }
      } else if (t === 'p') {
        flush(); const s = tidy(inl(c)); if (s) out.push(s);
      } else if (t === 'ul' || t === 'ol') {
        flush(); const s = list(c, 0); if (s) out.push(s);
      } else if (t === 'pre') {
        flush();
        const code = c.querySelector('code');
        const m = ((code || c).getAttribute('class') || '').match(/(?:lang|language)-([\w+#-]+)/);
        const txt = c.textContent.replace(/\s+$/, '');
        if (txt.trim()) out.push('```' + (m ? m[1] : '') + '\n' + txt + '\n```');
      } else if (t === 'blockquote') {
        flush();
        const s = blocks(c).join('\n\n');
        if (s) out.push(s.split('\n').map(l => '> ' + l).join('\n'));
      } else if (t === 'table') {
        flush(); const s = table(c); if (s) out.push(s);
      } else if (t === 'hr') {
        flush(); out.push('---');
      } else if (INLINE.has(t)) {
        buf += inline(c);
      } else {
        flush(); out.push(...blocks(c));           // div, section, article, figure, custom elements...
      }
    }
    flush();
    return out;
  };

  // ---------- main-content root ----------
  const textLen = (e) => (e.innerText || '').length;
  const pickRoot = () => {
    if (opts.selector) { const el = document.querySelector(opts.selector); if (el) return el; }
    const bodyLen = textLen(document.body);
    const best = (sel) => [...document.querySelectorAll(sel)]
      .map(e => [e, textLen(e)]).sort((a, b) => b[1] - a[1])[0];
    let b = best('main, [role="main"]');
    if (b && b[1] > 300) return b[0];
    b = best('article');
    if (b && b[1] > 300 && b[1] > 0.5 * bodyLen) return b[0];       // lone article, not a listing page
    b = best('#content, #main, .content, .post, .entry-content, .article-body');
    if (b && b[1] > 300 && b[1] > 0.5 * bodyLen) return b[0];
    return document.body;
  };

  const root = pickRoot();
  let out = blocks(root).filter((b, i, a) => b !== a[i - 1]);
  const md = out.join('\n\n').replace(/\n{3,}/g, '\n\n').normalize('NFC');
  const title = ((document.querySelector('meta[property="og:title"]') || {}).content
    || document.title || '').replace(/\s+/g, ' ').trim();
  return { title, hasH1, md };
}
"""


def _settle(page, ms=8000):
    try:
        page.wait_for_load_state("networkidle", timeout=ms)
    except PWTimeout:
        pass


def _scrape(url, selector, timeout, locale):
    with sync_playwright() as p:
        browser = p.chromium.launch()
        try:
            ctx = browser.new_context(locale=locale, viewport={"width": 1366, "height": 900})
            ctx.route(
                "**/*",
                lambda r: r.abort() if r.request.resource_type in ("font", "media") else r.continue_(),
            )
            page = ctx.new_page()
            page.goto(url, wait_until="domcontentloaded", timeout=timeout * 1000)
            _settle(page)
            try:  # SPAs: wait until something has rendered
                page.wait_for_function(
                    "document.body && document.body.innerText.trim().length > 200", timeout=5000
                )
            except PWTimeout:
                pass
            page.evaluate(SCROLL_JS)
            _settle(page, 3000)
            data = page.evaluate(EXTRACT_JS, {"selector": selector})
            data["url"] = page.url
            return data
        finally:
            browser.close()


def _build_markdown(d: dict) -> str:
    head = [f"Source: {d['url']}"]
    if not d["hasH1"] and d["title"]:
        head.append(f"# {d['title']}")
    return "\n".join(head) + "\n\n" + d["md"] + "\n"


def run(args: dict) -> dict:
    url = args["url"].strip()
    selector = args["selector"]
    locale = args["locale"]
    cid = content_id_for(url, selector, locale)

    entry = None if args["refresh"] else read_cache(cid)
    cached = entry is not None

    if entry is None:
        try:
            d = _scrape(url, selector, args["timeout_s"], locale)
        except Exception as e:  # playwright Error / TimeoutError and anything else
            return error_result("fetch_failed", first_line(e))
        if not d["md"].strip():
            return error_result("no_content", "No content extracted; try a selector.")
        entry = {
            "requested_url": url,
            "final_url": d["url"],
            "title": d["title"],
            "markdown": _build_markdown(d),
            "fetched_at": int(time.time()),
        }
        try:
            write_cache(cid, entry)
        except OSError as e:
            return error_result("cache_write_failed", first_line(e))

    md = entry["markdown"]
    return {
        "ok": True,
        "content_id": cid,
        "url": url,
        "final_url": entry["final_url"],
        "title": entry["title"],
        "length_chars": len(md),
        "preview": md[:500].strip(),
        "cached": cached,
        "fetched_at": entry["fetched_at"],
    }


@tool(NAME, DESCRIPTION, INPUT_SCHEMA, OUTPUT_SCHEMA)
def scrape_url(url: str, selector: str | None = None, locale: str | None = None,
               timeout_s: int | None = None, refresh: bool | None = None, ctx=None) -> dict:
    return run({
        "url": url,
        "selector": selector,
        "locale": locale,
        "timeout_s": 30 if timeout_s is None else timeout_s,
        "refresh": bool(refresh),
    })
