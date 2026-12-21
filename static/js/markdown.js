// markdown renderer + math
// --- Format Markdown & Code ---
function formatText(text) {
  if (!text) return '';
  let html = text.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
  html = html.replace(/```(\w*)\n([\s\S]*?)```/g, '<pre style="background:#000;padding:12px;border-radius:6px;overflow-x:auto;font-family:var(--font-mono);font-size:13px;border:1px solid #333;margin:8px 0;"><code>$2</code></pre>');
  html = html.replace(/`([^`\n]+)`/g, '<code style="background:#222;padding:2px 6px;border-radius:4px;font-family:var(--font-mono);font-size:13px;color:#a7f3d0;">$1</code>');
  return html.replace(/\n/g, '<br>');
}


// --- Markdown -> HTML (safe: escapes first; protects code + math) ---
function mdToHtml(src) {
  if (!src) return '';
  const esc = t => t.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
  const unesc = t => t.replace(/&lt;/g, '<').replace(/&gt;/g, '>').replace(/&amp;/g, '&');
  const stash = [];
  const hold = html => { stash.push(html); return '\u0000' + (stash.length - 1) + '\u0000'; };
  let t = esc(src.replace(/\r\n/g, '\n'));
  // fenced code
  t = t.replace(/```([^\n]*)\n([\s\S]*?)```/g, (_, lang, c) => hold('<pre' + (lang.trim() ? ' data-lang="' + lang.trim().replace(/[^\w+#-]/g, '') + '"' : '') + '><code>' + highlightCode(unesc(c).replace(/\n$/, ''), langToExt(lang)) + '</code></pre>'));
  // math (kept raw for KaTeX)
  t = t.replace(/\$\$([\s\S]+?)\$\$/g, (m, c) => hold('$$' + unesc(c) + '$$'));
  t = t.replace(/\\\(([\s\S]+?)\\\)/g, (m, c) => hold('\\(' + unesc(c) + '\\)'));
  t = t.replace(/(^|[^\\$\w])\$(?=\S)([^$\n]*?\S)\$(?!\d)/g, (m, p, c) => p + hold('$' + unesc(c) + '$'));
  // inline code
  t = t.replace(/`([^`\n]+)`/g, (_, c) => hold('<code>' + c + '</code>'));

  // images: ![alt](https://...), ![alt](/preview/<chat>/file.png), ![alt](data:image/png;base64,...) or a file of this chat
  const attr = v => String(v).replace(/&/g, '&amp;').replace(/"/g, '&quot;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
  const imgUrl = raw => {
    const src = unesc(raw);
    if (/^https?:\/\//i.test(src) || src.startsWith('/preview/') || /^data:image\/(png|jpe?g|gif|webp);base64,[A-Za-z0-9+\/=]+$/.test(src)) return src;
    if (!/^[a-z][a-z0-9+.-]*:/i.test(src) && !src.startsWith('//') && !src.split('/').includes('..') && typeof sessionId !== 'undefined' && sessionId)
      return '/preview/' + sessionId + '/' + src.replace(/^\.?\//, '').split('/').map(encodeURIComponent).join('/');
    return null;
  };
  const inline = x => x
    .replace(/!\[([^\]\n]*)\]\(([^\s)]+)\)/g, (m, alt, src) => {
      const u = imgUrl(src);
      return u ? hold('<img class="md-img" src="' + attr(u) + '" alt="' + attr(unesc(alt)) + '" loading="lazy" decoding="async">') : m;
    })
    .replace(/\*\*([^*\n]+?)\*\*/g, '<strong>$1</strong>')
    .replace(/__([^_\n]+?)__/g, '<strong>$1</strong>')
    .replace(/(^|[^*\w])\*(?!\s)([^*\n]+?)\*(?!\w)/g, '$1<em>$2</em>')
    .replace(/~~([^~\n]+?)~~/g, '<del>$1</del>')
    .replace(/\[([^\]\n]+)\]\((https?:\/\/[^\s)]+)\)/g, '<a href="$2" target="_blank" rel="noopener">$1</a>');

  const cells = line => line.trim().replace(/^\|/, '').replace(/\|$/, '').split('|').map(c => c.trim());
  const isSep = line => /^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$/.test(line) && line.includes('-');

  const lines = t.split('\n');
  const out = [];
  let i = 0;
  while (i < lines.length) {
    const ln = lines[i];
    if (!ln.trim()) { i++; continue; }
    // table
    if (ln.includes('|') && i + 1 < lines.length && isSep(lines[i + 1])) {
      const head = cells(ln);
      i += 2;
      const rows = [];
      while (i < lines.length && lines[i].includes('|') && lines[i].trim()) { rows.push(cells(lines[i])); i++; }
      out.push('<div class="tbl-wrap"><table><thead><tr>' + head.map(c => '<th>' + inline(c) + '</th>').join('') +
        '</tr></thead><tbody>' + rows.map(r => '<tr>' + head.map((_, k) => '<td>' + inline(r[k] || '') + '</td>').join('') + '</tr>').join('') +
        '</tbody></table></div>');
      continue;
    }
    let m;
    if ((m = ln.match(/^(#{1,6})\s+(.*)$/))) { out.push(`<h${m[1].length}>${inline(m[2])}</h${m[1].length}>`); i++; continue; }
    if (/^\s*([-*_])(\s*\1){2,}\s*$/.test(ln)) { out.push('<hr>'); i++; continue; }
    if (/^\s*&gt;/.test(ln)) {
      const q = [];
      while (i < lines.length && /^\s*&gt;/.test(lines[i])) { q.push(lines[i].replace(/^\s*&gt;\s?/, '')); i++; }
      out.push('<blockquote>' + q.map(inline).join('<br>') + '</blockquote>');
      continue;
    }
    if (/^\s*([-*+]|\d+[.)])\s+/.test(ln)) {
      const ordered = /^\s*\d+[.)]\s+/.test(ln);
      const items = [];
      while (i < lines.length && /^\s*([-*+]|\d+[.)])\s+/.test(lines[i])) { items.push(lines[i].replace(/^\s*([-*+]|\d+[.)])\s+/, '')); i++; }
      const tag = ordered ? 'ol' : 'ul';
      out.push(`<${tag}>` + items.map(x => '<li>' + inline(x) + '</li>').join('') + `</${tag}>`);
      continue;
    }
    const p = [];
    while (i < lines.length && lines[i].trim() && !/^(#{1,6}\s|\s*&gt;|\s*([-*+]|\d+[.)])\s)/.test(lines[i]) &&
           !(lines[i].includes('|') && i + 1 < lines.length && isSep(lines[i + 1]))) { p.push(lines[i]); i++; }
    out.push('<p>' + p.map(inline).join('<br>') + '</p>');
  }
  return out.join('').replace(/\u0000(\d+)\u0000/g, (_, k) => stash[+k]);
}
function mdInline(src) { return mdToHtml(src).replace(/^<p>|<\/p>$/g, ''); }


// --- Math (KaTeX) — loaded lazily, only when a message contains math ---
let _katex = null;
function loadKatex() {
  if (_katex) return _katex;
  _katex = new Promise((resolve, reject) => {
    const css = document.createElement('link');
    css.rel = 'stylesheet'; css.href = '/static/assets/katex/katex.min.css?v=8';
    document.head.appendChild(css);
    const add = (src, next) => { const sc = document.createElement('script'); sc.src = src; sc.onload = next; sc.onerror = reject; document.head.appendChild(sc); };
    add('/static/assets/katex/katex.min.js?v=8', () => add('/static/assets/katex/auto-render.min.js?v=8', resolve));
  });
  return _katex;
}
function renderMath(el) {
  if (!(/\$/.test(el.textContent || '') || (el.textContent || '').includes('\\('))) return;
  loadKatex().then(() => renderMathInElement(el, { delimiters: [
    { left: '$$', right: '$$', display: true },
    { left: '\\(', right: '\\)', display: false },
    { left: '$', right: '$', display: false }
  ], throwOnError: false })).catch(() => {});
}
