// workspace file list + preview viewer
// --- Refresh File Tree ---
async function refreshFiles() {
  if (!sessionId) { fileView.setFiles('Workspace is empty'); return; }
  try {
    const res = await fetch('/api/files?session=' + encodeURIComponent(sessionId), { cache: 'no-store' });
    const data = await res.json();
    fileView.setFiles(data.tree);
  } catch (e) {
    console.error("Failed to load files", e);
  }
}


// ================= File list + viewer (preview like Claude / Cursor) =================

const fileView = (() => {
  const side = document.getElementById('side-right');
  const tree = document.getElementById('file-tree');
  const tabStrip = document.getElementById('tab-strip');
  const modeBox = document.getElementById('mode-box');
  const body = document.getElementById('view-body');
  const btnOpen = document.getElementById('btn-open');
  const st = { files: [], folders: [], tabs: [], active: null, mode: {}, text: {}, seq: 0, collapsed: new Set() };

  const IMG = ['png', 'jpg', 'jpeg', 'gif', 'webp', 'bmp', 'ico', 'avif'];
  const BIN = ['zip', 'rar', '7z', 'exe', 'dll', 'docx', 'pptx', 'xlsx', 'doc', 'xls', 'ppt', 'mp3', 'mp4', 'wav', 'mov', 'woff', 'woff2', 'ttf', 'otf', 'db', 'sqlite', 'pyc', 'bin', 'iso'];
  const COLORS = { py: '#3776AB', js: '#B58900', ts: '#3178C6', html: '#E34F26', htm: '#E34F26', css: '#1572B6', json: '#6B7280', md: '#475569', csv: '#16A34A', svg: '#D97706', txt: '#78716C', pdf: '#DC2626', sh: '#4D7C0F', bat: '#4D7C0F' };

  const TRASH = '<svg class="ic s"><use href="/static/assets/icons/sprite.svg#s-trash"/></svg>';
  const norm = p => String(p || '').replace(/\\/g, '/').replace(/^.*?\bworkspace\//i, '').replace(/^\.?\//, '').trim();
  const extOf = p => (p.split('.').pop() || '').toLowerCase();
  const base = p => p.split('/').pop();
  const url = (p, fresh) => '/preview/' + encodeURIComponent(sessionId) + '/' + p.split('/').map(encodeURIComponent).join('/') + (fresh ? '?t=' + Date.now() : '');

  function kindOf(p) {
    const e = extOf(p);
    if (IMG.includes(e)) return { k: 'image', preview: true, code: false };
    if (e === 'svg') return { k: 'svg', preview: true, code: true };
    if (e === 'pdf') return { k: 'pdf', preview: true, code: false };
    if (e === 'html' || e === 'htm') return { k: 'html', preview: true, code: true };
    if (e === 'md' || e === 'markdown') return { k: 'md', preview: true, code: true };
    if (e === 'csv' || e === 'tsv') return { k: 'csv', preview: true, code: true };
    if (BIN.includes(e)) return { k: 'bin', preview: false, code: false };
    return { k: 'code', preview: false, code: true };
  }

  function parseCsv(text, sep) {
    const rows = []; let row = [], cur = '', q = false;
    for (let i = 0; i < text.length; i++) {
      const ch = text[i];
      if (q) { if (ch === '"' && text[i + 1] === '"') { cur += '"'; i++; } else if (ch === '"') q = false; else cur += ch; }
      else if (ch === '"') q = true;
      else if (ch === sep) { row.push(cur); cur = ''; }
      else if (ch === '\n') { row.push(cur.replace(/\r$/, '')); rows.push(row); row = []; cur = ''; }
      else cur += ch;
    }
    if (cur || row.length) { row.push(cur); rows.push(row); }
    return rows;
  }

  async function getText(p, fresh) {
    const r = await fetch(url(p, fresh), { cache: 'no-store' });
    if (!r.ok) throw new Error(r.status === 404 ? 'File not found (it may have been moved or deleted).' : 'Could not load file (' + r.status + ').');
    let t = await r.text();
    st.text[p] = t;
    return t;
  }

  // ---------- nested workspace tree ----------
  function parseFiles(treeText) {
    const files = [], folders = [], stack = [];
    const input = Array.isArray(treeText) ? treeText : String(treeText || '').split('\n');
    const rows = [];

    input.forEach(item => {
      if (item && typeof item === 'object') {
        const rawPath = item.path || item.name || item.file;
        if (!rawPath) return;
        const p = norm(rawPath).replace(/^\/+|\/+$/g, '').replace(/\/+/g, '/');
        if (!p || p === 'Workspace is empty') return;
        const isDirectory = item.type === 'directory' || item.type === 'dir' || item.isDirectory === true || String(rawPath).endsWith('/');
        (isDirectory ? folders : files).push({ path: p, meta: item.meta || item.size || '' });
        return;
      }

      let line = String(item || '').replace(/\r$/, '');
      if (!line.trim() || line.trim() === 'Workspace is empty') return;
      let meta = '';
      const metaMatch = line.match(/\s{2,}\(([^)]*)\)\s*$/);
      if (metaMatch) {
        meta = metaMatch[1];
        line = line.slice(0, metaMatch.index).trimEnd();
      }

      const branch = /(?:├──|└──|╰──|╭──|\|--|\\--|\+--)\s*/.exec(line);
      const isTreeRow = Boolean(branch);
      let label = line.trim();
      let depth = 0;
      if (branch) {
        const prefix = line.slice(0, branch.index);
        depth = Math.floor(prefix.length / 4);
        label = line.slice(branch.index + branch[0].length).trim();
      }
      if (!label) return;
      const explicitDirectory = /\/$/.test(label);
      let cleanLabel = norm(label).replace(/^\/+|\/+$/g, '').replace(/\/+/g, '/');
      if (!cleanLabel || /^(?:\.|workspace)$/i.test(cleanLabel)) {
        if (isTreeRow && explicitDirectory) stack[depth] = '';
        return;
      }

      let path = cleanLabel;
      if (isTreeRow) {
        const parent = stack[depth - 1] || '';
        if (parent && !cleanLabel.startsWith(parent + '/') && cleanLabel !== parent) path = parent + '/' + cleanLabel;
        for (let i = stack.length - 1; i > depth; i--) stack[i] = undefined;
        const looksLikeDirectory = explicitDirectory || (!meta && !/\.[^/]+$/.test(cleanLabel));
        if (looksLikeDirectory) stack[depth] = path;
        rows.push({ path, meta, depth, isTreeRow, isDirectory: looksLikeDirectory });
      } else {
        rows.push({ path, meta, depth: 0, isTreeRow, isDirectory: explicitDirectory });
      }
    });

    rows.forEach((row, i) => {
      if (row.isDirectory) { folders.push({ path: row.path, meta: row.meta }); return; }
      // In a tree-style listing, a node with deeper rows below it is a folder
      // even when the source does not append a trailing slash to directory names.
      const next = rows[i + 1];
      if (row.isTreeRow && next && next.isTreeRow && next.depth > row.depth) {
        folders.push({ path: row.path, meta: row.meta });
      } else {
        files.push({ path: row.path, meta: row.meta });
      }
    });
    return { files, folders };
  }

  function setFiles(treeText) {
    const parsed = parseFiles(treeText);
    st.files = parsed.files;
    st.folders = parsed.folders;
    renderList();
  }

  function makeTree() {
    const root = { name: '', path: '', children: new Map(), file: null };
    const ensureFolder = (parts) => {
      let parent = root, path = '';
      parts.forEach(name => {
        path = path ? path + '/' + name : name;
        let node = parent.children.get(name);
        if (!node) {
          node = { name, path, children: new Map(), file: null };
          parent.children.set(name, node);
        }
        parent = node;
      });
      return parent;
    };
    st.folders.forEach(folder => {
      const parts = folder.path.split('/').filter(Boolean);
      if (parts.length) ensureFolder(parts);
    });
    st.files.forEach(file => {
      const parts = file.path.split('/').filter(Boolean);
      if (!parts.length) return;
      const name = parts.pop();
      const parent = ensureFolder(parts);
      let node = parent.children.get(name);
      if (!node) {
        const path = parent.path ? parent.path + '/' + name : name;
        node = { name, path, children: new Map(), file: null };
        parent.children.set(name, node);
      }
      node.file = file;
    });
    return root.children;
  }

  function countFiles(node) {
    let total = node.file ? 1 : 0;
    node.children.forEach(child => { total += countFiles(child); });
    return total;
  }

  function renderNode(node) {
    if (node.children.size || !node.file) {
      const collapsed = st.collapsed.has(node.path);
      const folderId = 'folder-' + encodeURIComponent(node.path);
      const children = Array.from(node.children.values()).sort((a, b) => {
        const aFolder = a.children.size > 0 || !a.file;
        const bFolder = b.children.size > 0 || !b.file;
        if (aFolder !== bFolder) return aFolder ? -1 : 1;
        return a.name.localeCompare(b.name, undefined, { numeric: true, sensitivity: 'base' });
      });
      return `<div class="tree-folder${collapsed ? ' collapsed' : ''}">` +
        `<button class="folder-row" type="button" data-folder="${escHtml(node.path)}" aria-expanded="${!collapsed}" aria-controls="${escHtml(folderId)}" title="${escHtml(node.path)}">` +
        `<svg class="ic s folder-chevron" aria-hidden="true"><use href="/static/assets/icons/sprite.svg#s-chev"/></svg>` +
        `<svg class="ic s folder-icon" aria-hidden="true"><use href="/static/assets/icons/sprite.svg#s-folder"/></svg>` +
        `<span class="folder-name">${escHtml(node.name)}</span><span class="folder-count">${countFiles(node)}</span></button>` +
        `<div class="folder-children" id="${escHtml(folderId)}"${collapsed ? ' hidden' : ''}>${children.map(renderNode).join('')}</div></div>`;
    }

    const file = node.file, ext = extOf(file.path);
    const color = COLORS[ext] || (IMG.includes(ext) ? '#0E9F6E' : '#65558F');
    return `<div class="tree-file-row">` +
      `<button class="tree-item ${file.path === st.active ? 'active' : ''}" type="button" data-p="${escHtml(file.path)}" title="${escHtml(file.path)}" aria-label="Open file ${escHtml(file.path)}">` +
      `<span class="fi" style="background:${color}">${escHtml((ext || 'file').slice(0, 4))}</span>` +
      `<span class="fn">${escHtml(node.name)}</span><span class="fs">${escHtml(file.meta)}</span></button>` +
      `<button class="fi-del" type="button" data-del="${escHtml(file.path)}" title="Delete file" aria-label="Delete ${escHtml(file.path)}">${TRASH}</button></div>`;
  }

  function renderList() {
    if (!st.files.length && !st.folders.length) { tree.innerHTML = '<div class="empty-note">No files yet</div>'; return; }
    const nodes = Array.from(makeTree().values()).sort((a, b) => {
      const aFolder = a.children.size > 0 || !a.file;
      const bFolder = b.children.size > 0 || !b.file;
      if (aFolder !== bFolder) return aFolder ? -1 : 1;
      return a.name.localeCompare(b.name, undefined, { numeric: true, sensitivity: 'base' });
    });
    tree.innerHTML = nodes.map(renderNode).join('');
  }

  // ---------- tabs ----------
  function renderTabs() {
    tabStrip.innerHTML = st.tabs.map(p =>
      `<button class="vtab ${p === st.active ? 'active' : ''}" data-p="${escHtml(p)}" title="${escHtml(p)}"><span>${escHtml(base(p))}</span><i class="x" data-x="1">×</i></button>`).join('');
    const act = tabStrip.querySelector('.vtab.active');
    if (act) act.scrollIntoView({ block: 'nearest', inline: 'nearest' });
  }

  // ---------- render ----------
  async function render(fresh) {
    const p = st.active; if (!p) return;
    const seq = ++st.seq, info = kindOf(p);
    const mode = st.mode[p] || (info.preview ? 'preview' : 'code');
    modeBox.innerHTML = (info.preview && info.code)
      ? `<button class="seg ${mode === 'preview' ? 'on' : ''}" data-m="preview">Preview</button><button class="seg ${mode === 'code' ? 'on' : ''}" data-m="code">Code</button>` : '';
    btnOpen.href = url(p);
    body.className = 'view-body';
    const done = () => seq === st.seq;
    try {
      if (info.k === 'bin') {
        body.innerHTML = `<div class="view-empty"><div>${escHtml(base(p))}</div><div>No preview for this file type.</div><a class="btn" href="${url(p)}" download="${escHtml(base(p))}">Download</a></div>`;
        return;
      }
      if (mode === 'preview') {
        if (info.k === 'pdf') {
          // PDFs must not be sandboxed: the browser's built-in viewer is blocked inside a sandboxed iframe
          body.innerHTML = `<object class="frame" data="${url(p, true)}" type="application/pdf"><div class="view-empty"><div>${escHtml(base(p))}</div><div>This browser cannot show PDFs inline.</div><a class="btn" href="${url(p)}" target="_blank" rel="noopener">Open</a> <a class="btn" href="${url(p)}" download="${escHtml(base(p))}">Download</a></div></object>`;
          return;
        }
        if (info.k === 'html') { body.innerHTML = `<iframe class="frame" sandbox="allow-scripts allow-forms allow-modals allow-popups" src="${url(p, true)}"></iframe>`; return; }
        if (info.k === 'image' || info.k === 'svg') { body.innerHTML = `<div class="img-wrap"><img alt="" src="${url(p, true)}"></div>`; return; }
        const text = await getText(p, true); if (!done()) return;
        body.className = 'view-body pad fade-in';
        if (info.k === 'md') {
          body.innerHTML = `<div class="assistant-text">${mdToHtml(text)}</div>`;
          renderMath(body);
        } else {
          const rows = parseCsv(text, extOf(p) === 'tsv' ? '\t' : ',').slice(0, 501);
          const head = rows.shift() || [];
          body.innerHTML = `<div class="assistant-text"><div class="tbl-wrap"><table><thead><tr>${head.map(c => `<th>${escHtml(c)}</th>`).join('')}</tr></thead><tbody>` +
            rows.map(r => `<tr>${head.map((_, k) => `<td>${escHtml(r[k] || '')}</td>`).join('')}</tr>`).join('') + '</tbody></table></div></div>';
        }
        return;
      }
      // code view
      let text = await getText(p, true); if (!done()) return;
      let note = '';
      if (text.length > 400000) { text = text.slice(0, 400000); note = '<div class="trunc-note">Large file: showing the first 400 KB.</div>'; }
      const lines = text.split('\n').length;
      const html = lines > 4000 ? escHtml(text) : highlightCode(text, extOf(p));
      body.innerHTML = note + `<div class="code-view fade-in"><div class="gut">${Array.from({ length: lines }, (_, i) => i + 1).join('\n')}</div><pre>${html}</pre></div>`;
    } catch (e) {
      if (done()) body.innerHTML = `<div class="view-empty"><div>${escHtml(e.message)}</div></div>`;
    }
  }

  // ---------- public ----------
  function open(path, opts = {}) {
    const p = norm(path); if (!p) return;
    if (!st.tabs.includes(p)) st.tabs.push(p);
    const same = st.active === p;
    st.active = p;
    side.classList.remove('drawer-list');
    side.classList.add('open');
    renderTabs(); renderList();
    if (!same || opts.live) render(true);
    else render(false);
  }
  function isCompact() { return window.matchMedia('(max-width: 1100px)').matches; }
  function showList() {
    side.classList.remove('open', 'wide');
    if (isCompact()) {
      side.classList.add('drawer-list');
    } else {
      side.classList.remove('drawer-list');
      if (document.body.classList.contains('landing')) document.body.classList.add('files');
      else document.body.classList.remove('nofiles');
    }
    refreshFiles();
    renderList();
  }
  function closePanel() {
    side.classList.remove('open', 'wide', 'drawer-list');
    if (document.body.classList.contains('landing')) document.body.classList.remove('files');
    else document.body.classList.add('nofiles');
  }
  function togglePanel() {
    if (isCompact()) {
      const visible = side.classList.contains('drawer-list') || side.classList.contains('open');
      if (visible) closePanel();
      else showList();
      return;
    }
    if (side.classList.contains('open')) { showList(); return; }
    const visible = document.body.classList.contains('landing')
      ? document.body.classList.contains('files')
      : !document.body.classList.contains('nofiles');
    if (visible) closePanel();
    else showList();
  }

  function closeTab(p) {
    const i = st.tabs.indexOf(p); if (i < 0) return;
    st.tabs.splice(i, 1);
    delete st.mode[p]; delete st.text[p];
    if (st.active === p) st.active = st.tabs[Math.min(i, st.tabs.length - 1)] || null;
    if (!st.active) {
      body.innerHTML = '';
      if (isCompact()) { side.classList.remove('open', 'wide'); side.classList.add('drawer-list'); }
      else side.classList.remove('open', 'wide');
    }
    renderTabs(); renderList();
    if (st.active) render(false);
  }

  // events
  async function remove(p) {
    if (!sessionId || !confirm('Delete "' + p + '"? This cannot be undone.')) return;
    try {
      const r = await fetch('/api/file?session=' + encodeURIComponent(sessionId) + '&path=' + encodeURIComponent(p), { method: 'DELETE' });
      if (!r.ok) throw new Error(r.status === 404 ? 'File not found.' : 'Delete failed (' + r.status + ').');
    } catch (e) { alert(e.message); return; }
    closeTab(p);
    refreshFiles();
  }
  tree.addEventListener('click', e => {
    const folder = e.target.closest('.folder-row');
    if (folder) {
      const path = folder.dataset.folder;
      const collapsed = !st.collapsed.has(path);
      if (collapsed) st.collapsed.add(path); else st.collapsed.delete(path);
      renderList();
      return;
    }
    const del = e.target.closest('.fi-del');
    if (del) { e.stopPropagation(); remove(del.dataset.del); return; }
    const it = e.target.closest('.tree-item'); if (it) open(it.dataset.p);
  });
  tabStrip.addEventListener('click', e => {
    const tab = e.target.closest('.vtab'); if (!tab) return;
    if (e.target.dataset.x) closeTab(tab.dataset.p); else open(tab.dataset.p);
  });
  modeBox.addEventListener('click', e => { const b = e.target.closest('.seg'); if (!b) return; st.mode[st.active] = b.dataset.m; render(true); });
  document.getElementById('btn-list').addEventListener('click', showList);
  document.getElementById('btn-files-close').addEventListener('click', closePanel);
  document.getElementById('btn-wide').addEventListener('click', () => side.classList.toggle('wide'));
  document.getElementById('btn-reload').addEventListener('click', () => render(true));
  document.getElementById('btn-refresh').addEventListener('click', refreshFiles);
  document.getElementById('btn-copy').addEventListener('click', async e => {
    const p = st.active; if (!p) return;
    try { const t = st.text[p] ?? await getText(p, true); await navigator.clipboard.writeText(t); const b = e.currentTarget; b.style.color = 'var(--primary)'; setTimeout(() => b.style.color = '', 900); } catch (_) {}
  });
  document.getElementById('btn-dl').addEventListener('click', () => {
    const p = st.active; if (!p) return;
    const a = document.createElement('a'); a.href = url(p); a.download = base(p); document.body.appendChild(a); a.click(); a.remove();
  });
  document.addEventListener('keydown', e => {
    if (e.key !== 'Escape' || document.activeElement === chatInput) return;
    if (isCompact() && (side.classList.contains('open') || side.classList.contains('drawer-list'))) closePanel();
    else if (side.classList.contains('open')) showList();
  });

  // live-reload only a file that is already open; never open the panel by itself
  function reloadIfOpen(path) {
    const p = norm(path);
    if (side.classList.contains('open') && st.active === p) render(true);
  }
  function reloadActive() {
    if (side.classList.contains('open') && st.active) render(true);
  }
  function reset() {   // switching chats: forget tabs/files of the previous chat
    st.files = []; st.folders = []; st.tabs = []; st.active = null; st.mode = {}; st.text = {}; st.collapsed.clear();
    side.classList.remove('open', 'wide', 'drawer-list'); body.innerHTML = ''; renderTabs(); renderList();
  }
  return { setFiles, open, render, reloadIfOpen, reloadActive, reset, togglePanel, closePanel, showList };
})();

