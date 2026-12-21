// chat: sessions sidebar, input handling, UI builders, event rendering (live polling + replay of saved chats)
const api = (u, o) => fetch(u, o).then(r => { if (!r.ok) throw new Error(r.status); return r.json(); });
const compactLayout = window.matchMedia('(max-width: 1100px)');
const ago = ts => { const s = Math.max(0, Date.now() / 1000 - ts); return s < 60 ? 'now' : s < 3600 ? Math.floor(s / 60) + 'm' : s < 86400 ? Math.floor(s / 3600) + 'h' : Math.floor(s / 86400) + 'd'; };

// --- Sessions: every chat has its own id, files and history ---
// --- Agents (from /api/agents): the picker next to the input chooses who answers the next message ---
const agentSelect = document.getElementById('agent-select');
const agentOf = key => AGENTS[key] || Object.values(AGENTS).find(a => a.default) || Object.values(AGENTS)[0] || { key: key || '', name: key || 'Agent', color: '#6750A4' };
function setAgent(key) {
  if (!AGENTS[key]) key = agentOf().key;
  currentAgent = key;
  agentSelect.value = key;
  agentSelect.style.setProperty('--c', agentOf(key).color);
  try { localStorage.setItem('agent', key); } catch (e) {}
}
async function loadAgents() {
  let list = [];
  try { list = await api('/api/agents'); } catch (e) { console.error('agents', e); }
  AGENTS = Object.fromEntries(list.map(a => [a.key, a]));
  agentSelect.innerHTML = list.map(a => `<option value="${escHtml(a.key)}" title="${escHtml(a.role)}">${escHtml(a.name)}</option>`).join('');
  agentSelect.hidden = list.length < 2;
  let saved = null;
  try { saved = localStorage.getItem('agent'); } catch (e) {}
  setAgent(saved);
}
agentSelect.addEventListener('change', () => setAgent(agentSelect.value));

async function ensureSession() {
  if (sessionId) return sessionId;
  const s = await api('/api/session?agent=' + encodeURIComponent(currentAgent || ''), { method: 'POST' });
  sessionId = s.id;
  window.history.replaceState(null, '', '#' + sessionId);
  return sessionId;
}
const chatList = document.getElementById('chat-list');
function renderChats(list) {
  chatList.innerHTML = list.length
    ? list.map(c => `<div class="chat-item ${c.id === sessionId ? 'active' : ''}" role="button" tabindex="0" data-id="${escHtml(c.id)}" title="${escHtml(c.title || c.id)}"><span class="ci-title">${escHtml(c.title || 'New chat')}</span><span class="ci-meta">${escHtml(ago(c.updated))}</span><button class="ci-del" data-del="${escHtml(c.id)}" title="Delete chat">${TI('trash')}</button></div>`).join('')
    : '<div class="empty-note">No chats yet</div>';
}
async function refreshChats() { try { renderChats(await api('/api/sessions')); } catch (e) { console.error('sessions', e); } }
async function deleteChat(id) {
  if (!confirm('Delete this chat and all of its files? This cannot be undone.')) return;
  try {
    const r = await fetch('/api/session/' + encodeURIComponent(id), { method: 'DELETE' });
    if (!r.ok) throw new Error(r.status === 409 ? 'This chat is still running. Stop it first.' : 'Delete failed (' + r.status + ')');
  } catch (e) { alert(e.message); return; }
  if (id === sessionId) newChat(true); else refreshChats();
}
chatList.addEventListener('click', e => {
  const del = e.target.closest('.ci-del');
  if (del) { e.stopPropagation(); deleteChat(del.dataset.del); return; }
  const b = e.target.closest('.chat-item');
  if (!b || isGenerating) return;
  openSession(b.dataset.id);
  if (compactLayout.matches) document.body.classList.add('nochats');
});
chatList.addEventListener('keydown', e => {
  const b = e.target.closest('.chat-item');
  if (b && e.target === b && (e.key === 'Enter' || e.key === ' ')) { e.preventDefault(); b.click(); }
});
function clearView() { chatContainer.innerHTML = ''; promptNav.clear(); fileView.reset(); }
function newChat(force) {
  if (isGenerating && force !== true) return;
  sessionId = null;
  window.history.replaceState(null, '', location.pathname);
  clearView();
  document.body.classList.add('landing');
  document.body.classList.remove('files');
  if (compactLayout.matches) document.body.classList.add('nochats');
  refreshChats(); refreshFiles();
  if (!compactLayout.matches) chatInput.focus({ preventScroll: true });
}
async function openSession(id) {
  if (isGenerating) return;
  let data;
  try { data = await api('/api/session/' + encodeURIComponent(id)); } catch (e) { newChat(); return; }
  sessionId = data.id;
  window.history.replaceState(null, '', '#' + sessionId);
  clearView();
  if (data.agent) setAgent(data.agent);
  document.body.classList.toggle('landing', !data.turns.length);
  const turns = data.turns;
  const running = data.busy && turns.length ? turns[turns.length - 1] : null;
  for (const t of running ? turns.slice(0, -1) : turns) {
    appendUserMessage(t.user);
    const st = newRenderState(createAgentBlock(t.agent), false);
    (t.events || []).forEach(ev => renderEvent(st, ev));
    finishRender(st);
  }
  if (running) {   // a turn is still running on the server: replay it from the start and keep polling
    appendUserMessage(running.user);
    scrollToBottom(true);
    refreshFiles(); refreshChats();
    await runTurn(newRenderState(createAgentBlock(running.agent), true), null);
    return;
  }
  scrollToBottom(true);
  refreshFiles(); refreshChats();
}

// --- File Upload Logic (into this chat's folder) ---
uploadBtn.addEventListener('click', () => fileInput.click());
fileInput.addEventListener('change', async (e) => {
  const files = Array.from(e.target.files || []);
  fileInput.value = '';
  if (!files.length) return;
  uploadBtn.disabled = true;
  const saved = [], failed = [];
  try { await ensureSession(); } catch (err) { uploadBtn.disabled = false; alert('Could not start a chat session'); return; }
  for (const f of files) {
    try {
      const r = await api(`/api/upload?session=${encodeURIComponent(sessionId)}&name=${encodeURIComponent(f.name)}`, { method: 'POST', body: f });
      saved.push(r.path);
    } catch (err) { failed.push(f.name); }
  }
  uploadBtn.disabled = false;
  if (saved.length) {
    const cur = chatInput.value;
    chatInput.value = cur + (cur ? '\n' : '') + `[Attached: ${saved.join(', ')}] `;
    chatInput.style.height = 'auto';
    chatInput.style.height = Math.min(chatInput.scrollHeight, 200) + 'px';
    refreshFiles(); refreshChats();
  }
  if (failed.length) alert('Upload failed: ' + failed.join(', '));
  chatInput.focus();
});

// --- Auto-resize Input ---
chatInput.addEventListener('input', function() {
  this.style.height = 'auto';
  this.style.height = Math.min(this.scrollHeight, 200) + 'px';
});

// --- One speaker header per turn ---
function speakerHost(block) {
  if (block._host) return block._host;
  const a = agentOf(block._agent);
  const seg = document.createElement('div');
  seg.className = 'sp-seg';
  seg.style.setProperty('--c', a.color);
  seg.innerHTML = `<div class="sp-head"><span class="sp-av">${escHtml(a.name[0])}</span><span class="sp-name">${escHtml(a.name)}</span></div><div class="sp-body"></div>`;
  block.appendChild(seg);
  block._host = seg.querySelector('.sp-body');
  return block._host;
}

// --- Enter Key to Send ---
chatInput.addEventListener('keydown', (e) => {
  if (e.key === 'Enter' && !e.shiftKey) {
    e.preventDefault();
    sendMessage();
  }
});

sendBtn.addEventListener('click', sendMessage);

stopBtn.addEventListener('click', async () => {
  if (!isGenerating || !sessionId) return;
  userStopped = true;
  stopBtn.disabled = true;
  try {
    await fetch('/api/stop', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ session: sessionId }) });
  } catch (e) {
    console.error('Stop request failed', e);
  }
});

// --- Themed tool output (code colors, diff view) ---
const extFromPath = p => ((String(p || '').split('.').pop()) || '').toLowerCase();
function firstStr(args, re, skip) {
  const k = Object.keys(args || {}).find(k => k !== 'path' && k !== skip && typeof args[k] === 'string' && re.test(k));
  return k ? { k, v: args[k] } : null;
}
function codeRows(lines, ext, nums) {
  const gut = (nums || lines.map((_, i) => i + 1)).join('\n');
  return `<div class="tool-code"><div class="gut">${gut}</div><pre>${highlightCode(lines.join('\n'), ext)}</pre></div>`;
}
function diffRows(oldS, newS, ext) {
  const a = oldS.split('\n'), b = newS.split('\n');
  let p = 0; while (p < a.length && p < b.length && a[p] === b[p]) p++;
  let s = 0; while (s < a.length - p && s < b.length - p && a[a.length - 1 - s] === b[b.length - 1 - s]) s++;
  const del = a.slice(p, a.length - s), add = b.slice(p, b.length - s);
  const before = a.slice(Math.max(0, p - 2), p), after = a.slice(a.length - s, a.length - s + 2);
  const row = (cls, sign, line) => `<div class="dl ${cls}"><span class="dm">${sign}</span><span class="dt">${highlightCode(line, ext) || ' '}</span></div>`;
  const rows = [...before.map(l => row('ctx', ' ', l)), ...del.slice(0, 150).map(l => row('del', '−', l)), ...add.slice(0, 150).map(l => row('add', '+', l)), ...after.map(l => row('ctx', ' ', l))];
  return `<div class="tool-diff"><div class="diff-sum"><b class="dm-del">−${del.length}</b> <b class="dm-add">+${add.length}</b></div><div class="diff-body">${rows.join('')}</div></div>`;
}
function renderToolOutput(name, args, result, isError) {
  args = args || {}; result = String(result == null ? '' : result);
  const ext = extFromPath(args.path);
  const cap = t => t ? `<div class="tool-cap">${escHtml(t)}</div>` : '';
  if (isError) return `<div class="tool-box err">${escHtml(result)}</div>`;

  if (name === 'fb_send_image' && /^https?:\/\//i.test(args.image_url || '')) {
    return `<div class="tool-box"><img class="tool-img" src="${escHtml(args.image_url)}" alt="${escHtml(args.caption || 'image sent')}" loading="lazy">` +
      (args.caption ? `<div class="tool-cap">${escHtml(args.caption)}</div>` : '') + `${escHtml(result)}</div>`;
  }
  if (name === 'get_customer_memory') {
    try { const j = JSON.parse(result); if (j && typeof j.markdown === 'string') return `<div class="tool-box">${escHtml(j.markdown || '(no memory file yet)')}</div>`; } catch (e) {}
  }

  if (name === 'read_file') {
    const rows = result.split('\n');
    const head = rows[0] && rows[0].startsWith('[') ? rows.shift() : '';
    const parsed = rows.map(l => l.match(/^\s*(\d+):\s?(.*)$/));
    const hits = parsed.filter(Boolean).length;
    if (hits && hits >= rows.filter(r => r.trim()).length * 0.6) {
      const keep = parsed.filter(Boolean);
      return cap(head) + codeRows(keep.map(x => x[2]), ext, keep.map(x => x[1]));
    }
  }
  if (name === 'write_file') {
    const body = firstStr(args, /^(content|text|file_text|data|code|body)/i);
    if (body) return cap(result) + codeRows(body.v.split('\n').slice(0, 400), ext);
  }
  if (name === 'edit_file') {
    const o = firstStr(args, /^(old|search|find|target|original|before|from)/i);
    const n = firstStr(args, /^(new|replace|replacement|after|to|content)/i, o && o.k);
    if (o && n) return cap(result) + diffRows(o.v, n.v, ext);
    const extra = Object.keys(args).filter(k => k !== 'path' && typeof args[k] === 'string');
    if (extra.length) return cap(result) + `<div class="tool-box">${extra.map(k => escHtml(k) + ':\n' + escHtml(args[k])).join('\n\n')}</div>`;
  }
  return `<div class="tool-box">${formatText(result)}</div>`;
}

// --- UI Builders ---
function appendUserMessage(text) {
  document.body.classList.remove('landing');
  const el = document.createElement('div');
  el.className = 'msg user';
  el.innerHTML = `<div class="bubble">${formatText(text).replace(/\[user sent an image: (https?:\/\/[^\s\]]+)\]/g,
    (m, u) => `<br><img class="md-img" src="${escHtml(u)}" alt="image sent by the customer" loading="lazy">`)}</div>`;
  addCopy(el.querySelector('.bubble'), () => text, 'out-left');
  chatContainer.appendChild(el);
  promptNav.add(text, el);
  scrollToBottom(true);
}

function createAgentBlock(agent) {
  const el = document.createElement('div');
  el.className = 'agent-block';
  el._agent = agent;
  chatContainer.appendChild(el);
  scrollToBottom();
  return el;
}

// --- Fake streaming: the text is already complete; its words fade in one after another ---
const REDUCED_MOTION = window.matchMedia && matchMedia('(prefers-reduced-motion: reduce)').matches;
const wordCount = t => (String(t).match(/\S+/g) || []).length;
function fadeIn(root) {
  if (REDUCED_MOTION) return;
  const total = wordCount(root.textContent);
  if (!total) return;
  if (total > 1500) { root.classList.add('fade-blk'); return; }
  const step = Math.min(30, 2600 / total);
  let i = 0;
  (function walk(node) {
    for (const c of Array.from(node.childNodes)) {
      if (c.nodeType === 3) {
        if (!c.nodeValue.trim()) continue;
        const frag = document.createDocumentFragment();
        c.nodeValue.split(/(\s+)/).forEach(tok => {
          if (!tok) return;
          if (/^\s+$/.test(tok)) { frag.appendChild(document.createTextNode(tok)); return; }
          const w = document.createElement('span');
          w.className = 'fw';
          w.style.animationDelay = Math.round(i++ * step) + 'ms';
          w.textContent = tok;
          frag.appendChild(w);
        });
        c.replaceWith(frag);
      } else if (c.nodeType === 1) {
        if (/^(PRE|TABLE|SVG|IMG)$/i.test(c.tagName) || c.classList.contains('katex') || c.classList.contains('katex-display')) {
          c.classList.add('fade-blk');
          c.style.animationDelay = Math.round(i * step) + 'ms';
          i += wordCount(c.textContent);
        } else walk(c);
      }
    }
  })(root);
}

// THINKING: preserve the original thinking event in a disclosure that never auto-opens.
function appendThinking(parent, text) {
  const el = document.createElement('details');
  el.className = 'think-card';
  el.open = false;
  el.innerHTML = `<summary>${TI('chev')}<span class="tk-dot"></span>Thinking</summary><div class="tk-body">${escHtml(text)}</div>`;
  el.querySelector('summary').addEventListener('click', () => { el._touched = true; });
  addCopy(el, () => text);
  parent.appendChild(el);
  scrollToBottom();
  return el;
}

// TASK UPDATE: brief user-facing progress text, kept separate from the Thinking disclosure.
function appendTaskUpdate(parent, html, live, raw) {
  const el = document.createElement('div');
  el.className = 'assistant-text task-update';
  el.innerHTML = html;
  addCopy(el, () => raw != null ? raw : el.innerText);
  parent.appendChild(el);
  if (live) fadeIn(el);
  scrollToBottom();
  return el;
}

// --- Compact tool UI: grouped "Ran commands N" rows -> "Used <tool>" rows -> COMMAND / STDOUT cards ---
const TI = id => `<svg class="ic s"><use href="/static/assets/icons/sprite.svg#s-${id}"/></svg>`;

// --- Copy: one click copies the exact text of a block (works on http:// LAN pages too, where navigator.clipboard is missing) ---
async function copyText(text) {
  text = String(text == null ? '' : text);
  try { if (navigator.clipboard && window.isSecureContext) { await navigator.clipboard.writeText(text); return true; } } catch (e) {}
  const ta = document.createElement('textarea');
  ta.value = text; ta.setAttribute('readonly', ''); ta.style.cssText = 'position:fixed;top:0;left:0;opacity:0';
  document.body.appendChild(ta); ta.select();
  let ok = false;
  try { ok = document.execCommand('copy'); } catch (e) {}
  ta.remove();
  return ok;
}
function flashCopied(btn, ok) {
  btn.classList.add(ok ? 'ok' : 'bad');
  btn.title = ok ? 'Copied' : 'Copy failed';
  setTimeout(() => { btn.classList.remove('ok', 'bad'); btn.title = 'Copy'; }, 1100);
}
// hover button in the corner of a block; `get` returns the text to copy (read at click time)
function addCopy(el, get, cls) {
  const b = document.createElement('button');
  b.type = 'button'; b.className = 'msg-cp ' + (cls || ''); b.title = 'Copy';
  b.innerHTML = TI('copy');
  b.addEventListener('click', async e => { e.preventDefault(); e.stopPropagation(); flashCopied(b, await copyText(get())); });
  el.classList.add('has-cp');
  el.appendChild(b);
  return b;
}
const fmtMs = ms => ms < 1000 ? Math.round(ms) + 'ms' : (ms / 1000).toFixed(ms < 10000 ? 1 : 0) + 's';
const BIG_ARG = /^(content|text|file_text|data|code|body|old|new|search|replace|find|before|after)/i;

function makeToolGroup(parent) {
  const el = document.createElement('div');
  el.className = 'tg collapsed';
  el.innerHTML = `<button class="tg-head">${TI('chev')}${TI('term')}<span class="tg-label">Running commands</span><span class="tg-count">0</span><i class="tg-live"></i></button><div class="tg-list"></div>`;
  const g = { el, list: el.querySelector('.tg-list'), label: el.querySelector('.tg-label'), count: el.querySelector('.tg-count'), n: 0, running: 0, cmd: 0 };
  el.querySelector('.tg-head').addEventListener('click', () => el.classList.toggle('collapsed'));
  el._g = g;
  parent.appendChild(el);
  return g;
}
function refreshGroup(g) {
  const live = g.running > 0;
  g.el.classList.toggle('live', live);
  g.label.textContent = live ? (g.cmd ? 'Running commands' : 'Using tools') : (g.cmd ? 'Ran commands' : 'Used tools');
  g.count.textContent = g.n;
}
function settleGroup(g) {
  g.el.querySelectorAll('.spin').forEach(s => { s.parentElement.innerHTML = '<span class="ms">stopped</span>'; });
  g.running = 0; refreshGroup(g);
}
function trCard(label, innerHtml, copyTextValue) {
  const c = document.createElement('div');
  c.className = 'tr-card';
  c.innerHTML = `<div class="tr-label"><span>${label}</span><button class="cp" title="Copy">${TI('copy')}</button></div><div class="tr-content">${innerHtml}</div>`;
  c.querySelector('.cp').addEventListener('click', async e => {
    e.stopPropagation();
    const b = e.currentTarget;
    flashCopied(b, await copyText(copyTextValue || ''));
  });
  return c;
}
function diffCounts(oldS, newS) {
  const a = oldS.split('\n'), b = newS.split('\n');
  let p = 0; while (p < a.length && p < b.length && a[p] === b[p]) p++;
  let s = 0; while (s < a.length - p && s < b.length - p && a[a.length - 1 - s] === b[b.length - 1 - s]) s++;
  return { del: a.length - p - s, add: b.length - p - s };
}
function addToolRow(g, name, args) {
  args = args || {};
  g.n++; g.running++; if (name === 'run_command') g.cmd++;
  refreshGroup(g);

  const row = document.createElement('div');
  row.className = 'tr collapsed';
  const path = args.path ? `<span class="file-link tr-file" data-path="${escHtml(args.path)}">${escHtml(args.path)}</span>` : '';
  const skill = (name === 'read_skill' && args.name) ? `<span class="tr-file">${escHtml(args.name)}</span>` : '';
  let stat = '';
  if (name === 'write_file') { const b = firstStr(args, /^(content|text|file_text|data|code|body)/i); if (b) stat = `<b class="st-add">+${b.v.split('\n').length}</b>`; }
  if (name === 'edit_file') {
    const o = firstStr(args, /^(old|search|find|target|original|before|from)/i);
    const n = o && firstStr(args, /^(new|replace|replacement|after|to|content)/i, o.k);
    if (o && n) { const d = diffCounts(o.v, n.v); stat = `<b class="st-add">+${d.add}</b><b class="st-del">−${d.del}</b>`; }
  }
  row.innerHTML = `<button class="tr-head">${TI('chev')}<span class="tr-name">Used ${escHtml(name)}</span>${path}${skill}${stat}<span class="tr-state"><i class="spin"></i></span></button><div class="tr-body"></div>`;
  const body = row.querySelector('.tr-body');

  // input card
  if (name === 'run_command') {
    body.appendChild(trCard('COMMAND', `<pre class="tr-pre">$ ${escHtml(args.cmd)}</pre>`, args.cmd));
  } else {
    const lines = Object.keys(args).filter(k => !(k === 'path' && ['read_file', 'write_file', 'edit_file'].includes(name)) && !(typeof args[k] === 'string' && (BIG_ARG.test(k) || args[k].length > 200)))
      .map(k => `${k}: ${typeof args[k] === 'string' ? args[k] : JSON.stringify(args[k])}`);
    if (lines.length) body.appendChild(trCard('INPUT', `<pre class="tr-pre">${escHtml(lines.join('\n'))}</pre>`, lines.join('\n')));
  }

  row.querySelector('.tr-head').addEventListener('click', e => {
    const link = e.target.closest('.file-link');
    if (link) { e.stopPropagation(); fileView.open(link.dataset.path); return; }
    row.classList.toggle('collapsed');
  });
  g.list.appendChild(row);

  return {
    finish(result, isError, ms) {
      result = String(result == null ? '' : result);
      const m = result.match(/exit_code:\s*(-?\d+)/);
      const code = m ? +m[1] : (isError ? 1 : 0);
      const t = fmtMs(ms);
      row.querySelector('.tr-state').innerHTML = isError
        ? `<span class="bad">${TI('x')}</span><span class="exit">${name === 'run_command' ? 'exit ' + code : 'error'}</span><span class="ms">${t}</span>`
        : `<span class="good">${TI('check')}</span><span class="ms">${t}</span>`;
      const label = isError ? 'ERROR' : ({ run_command: 'STDOUT', read_file: 'FILE', write_file: 'CONTENT', edit_file: 'CHANGES' }[name] || 'OUTPUT');
      const inner = name === 'run_command' && !isError ? `<pre class="tr-pre">${escHtml(result)}</pre>` : renderToolOutput(name, args, result, isError);
      body.appendChild(trCard(label, inner, result));
      g.running = Math.max(0, g.running - 1);
      if (isError) g.el.classList.add('has-err');
      refreshGroup(g);
    }
  };
}


// --- Event rendering: the same code draws a live turn and a saved chat (replay) ---
function newRenderState(block, live) {
  return { block, live, group: null, tool: null, lastTaskUpdate: null, lastTaskUpdateText: '', lastEventType: null, sudo: {} };
}
function finishRender(st) {
  st.block.querySelectorAll('.tg').forEach(el => { if (el._g && el._g.running > 0) settleGroup(el._g); });
  Object.values(st.sudo).forEach(c => { if (!c.resolved) setSudoState(c, 'expired'); });
  st.block.querySelectorAll('.think-card').forEach(el => { if (!el._touched) el.open = false; });
}

// --- Sudo: the turn is paused until the user answers ---
const SUDO_TEXT = { allowed: 'Allowed', denied: 'Denied', stopped: 'Stopped', timeout: 'Timed out', expired: 'No answer' };
function setSudoState(c, status) {
  c.resolved = true;
  c.el.classList.remove('pending');
  c.el.classList.add('done', status === 'allowed' ? 'ok' : 'no');
  c.el.querySelector('.sd-actions').innerHTML = `<span class="sd-state">${escHtml(SUDO_TEXT[status] || status)}</span>`;
  const pw = c.el.querySelector('.sd-pw'); if (pw) { pw.value = ''; pw.disabled = true; }
}
function renderSudo(st, h, ev) {
  const el = document.createElement('div');
  el.className = 'sudo-card pending';
  el.innerHTML = `<div class="sd-head">${TI('lock')}<b>sudo permission needed</b><span class="sd-wait">task paused</span></div>
    <pre class="sd-cmd">$ ${escHtml(ev.cmd)}</pre>
    <div class="sd-form"><input class="sd-pw" type="password" autocomplete="off" placeholder="sudo password (empty = passwordless)"><label class="sd-rem"><input type="checkbox" class="sd-keep"> remember for this chat</label></div>
    <div class="sd-actions"><button class="pill primary sd-allow">Allow</button><button class="pill sd-deny">Deny</button></div>`;
  const c = { el, resolved: false };
  st.sudo[ev.id] = c;
  const send = async allow => {
    const pw = el.querySelector('.sd-pw'), keep = el.querySelector('.sd-keep');
    el.querySelectorAll('button').forEach(b => { b.disabled = true; });
    try {
      const r = await api('/api/sudo', { method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ session: sessionId, id: ev.id, allow, password: allow ? pw.value : '', remember: allow && keep.checked }) });
      if (!r.ok) setSudoState(c, 'expired');
    } catch (e) { el.querySelectorAll('button').forEach(b => { b.disabled = false; }); return; }
    pw.value = '';
  };
  el.querySelector('.sd-allow').addEventListener('click', () => send(true));
  el.querySelector('.sd-deny').addEventListener('click', () => send(false));
  el.querySelector('.sd-pw').addEventListener('keydown', e => { if (e.key === 'Enter') { e.preventDefault(); send(true); } });
  h.appendChild(el);
  if (st.live) setTimeout(() => el.querySelector('.sd-pw').focus({ preventScroll: true }), 50);
}

function renderEvent(st, ev) {
  // Keep replaying archived turns even if their original agent is no longer configured.
  const t = ev.type;
  const previousEventType = st.lastEventType;
  st.lastEventType = t;
  const h = () => speakerHost(st.block);
  if (t === 'summary_created') {
    const box = document.createElement('details');
    box.className = 'ctx-box';
    box.innerHTML = `<summary>Summary created</summary><pre>${escHtml(ev.summary)}</pre>`;
    addCopy(box, () => ev.summary || '');
    h().appendChild(box);
  }
  else if (t === 'thinking') {
    st.group = null;
    st.lastTaskUpdate = null; st.lastTaskUpdateText = '';
    appendThinking(h(), ev.content || '');
  }
  else if (t === 'thought') {
    st.group = null;
    st.lastTaskUpdate = appendTaskUpdate(h(), mdInline(ev.content), st.live, ev.content || '');
    st.lastTaskUpdateText = (ev.content || '').trim();
  }
  else if (t === 'tool_start') {
    // A progress sentence and a tool's internal output stay as separate timeline items.
    st.lastTaskUpdate = null; st.lastTaskUpdateText = '';
    if (!st.group) st.group = makeToolGroup(h());
    st.tool = { name: ev.name, args: ev.args || {}, t0: performance.now(), row: addToolRow(st.group, ev.name, ev.args) };
  }
  else if (t === 'tool_end') {
    if (st.tool) {
      const res = String(ev.result == null ? '' : ev.result);
      const isError = /^exit_code:\s*(?!0\b)-?\d+/.test(res) || res.startsWith('ERROR:');
      st.tool.row.finish(res, isError, st.live ? performance.now() - st.tool.t0 : 0);
      if (st.live) {
        refreshFiles();
        // keep an already-open file fresh; never auto-open the workspace panel
        if (!isError && st.tool.name === 'run_command') fileView.reloadActive();
      }
    }
  }
  else if (t === 'sudo_request') { renderSudo(st, h(), ev); }
  else if (t === 'sudo_resolved') { const c = st.sudo[ev.id]; if (c && !c.resolved) setSudoState(c, ev.status); }
  else if (t === 'stopped') {
    st.group = null;
    const d = document.createElement('div');
    d.className = 'stopped-note';
    d.innerHTML = '⏹️ ' + formatText(ev.content || 'Stopped by user.');
    addCopy(d, () => ev.content || 'Stopped by user.');
    h().appendChild(d);
  }
  else if (t === 'final') {
    st.group = null;
    // Only collapse an immediately repeated task update; never remove an update separated by thinking or tool events.
    if (previousEventType === 'thought' && st.lastTaskUpdate && st.lastTaskUpdateText === (ev.content || '').trim()) st.lastTaskUpdate.remove();
    const d = document.createElement('div');
    d.className = 'assistant-text';
    d.innerHTML = mdToHtml(ev.content);
    d.querySelectorAll('pre').forEach(pre => addCopy(pre, () => (pre.querySelector('code') || pre).textContent, 'code-cp'));
    h().appendChild(d);
    renderMath(d);
    if (st.live) fadeIn(d);
    addCopy(d, () => ev.content || '');          // after the fade-in so the button itself is never animated
  }
  else if (t === 'error') {
    const d = document.createElement('div');
    d.className = 'err-note';
    d.innerText = `Error: ${ev.content}`;
    addCopy(d, () => `Error: ${ev.content}`);
    h().appendChild(d);
  }
  if (st.live) scrollToBottom();
}

// --- Polling: no streaming connection; the page asks for new events and draws them as they arrive ---
const sleep = ms => new Promise(r => setTimeout(r, ms));
function setBusy(on) {
  isGenerating = on;
  sendBtn.disabled = on;
  agentSelect.disabled = on;
  stopBtn.style.display = on ? 'flex' : 'none';
  stopBtn.disabled = false;
  if (!on) {
    userStopped = false;
    if (!compactLayout.matches) chatInput.focus({ preventScroll: true });
  }
  updateJump();
}
// text = message to start (POST /api/chat); null = a turn is already running, only follow it
async function runTurn(st, text, agent) {
  const sid = sessionId;
  setBusy(true);
  try {
    if (text != null) {
      const r = await fetch('/api/chat', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ session: sid, text, agent: agent || currentAgent }) });
      if (!r.ok) throw new Error(r.status === 409 ? 'the previous turn is still running in this chat' : 'request failed (' + r.status + ')');
    }
    let after = 0, finished = false, fails = 0;
    while (!finished) {
      let r;
      try { r = await api(`/api/events?session=${encodeURIComponent(sid)}&after=${after}`); fails = 0; }
      catch (e) { if (++fails > 25) throw new Error('lost connection to the server; reopen this chat to see the result'); await sleep(1500); continue; }
      for (const ev of r.events) { if (ev.type === 'turn_done') finished = true; renderEvent(st, ev); }
      after = r.next;
      if (r.done) finished = true;
      else if (!r.events.length) await sleep(120);
    }
  } catch (err) {
    const d = document.createElement('div');
    d.className = 'err-note';
    d.innerText = `Network Error: ${err.message}`;
    st.block.appendChild(d);
  } finally {
    finishRender(st);
    setBusy(false);
    scrollToBottom();
    refreshFiles(); refreshChats();
  }
}

// --- Main Send Function ---
async function sendMessage() {
  const text = chatInput.value.trim();
  if (!text || isGenerating) return;
  try { await ensureSession(); }
  catch (e) { alert('Could not start a chat session'); return; }

  chatInput.value = '';
  chatInput.style.height = 'auto';
  appendUserMessage(text);
  userStopped = false;
  await runTurn(newRenderState(createAgentBlock(currentAgent), true), text, currentAgent);
}

// --- New chat / history sidebar toggles ---
document.getElementById('new-btn').addEventListener('click', newChat);
document.getElementById('btn-chats').addEventListener('click', () => document.body.classList.toggle('nochats'));
document.getElementById('btn-chats-close').addEventListener('click', () => document.body.classList.add('nochats'));
if (compactLayout.matches) document.body.classList.add('nochats');
const handleLayoutChange = event => {
  if (event.matches) document.body.classList.add('nochats');
  else document.body.classList.remove('nochats');
  fileView.closePanel();
};
if (compactLayout.addEventListener) compactLayout.addEventListener('change', handleLayoutChange);
else compactLayout.addListener(handleLayoutChange);
window.addEventListener('hashchange', () => {
  const id = decodeURIComponent(location.hash.slice(1));
  if (id && id !== sessionId && !isGenerating) openSession(id);
});

// --- Landing helpers ---
document.getElementById('btn-files').addEventListener('click', () => fileView.togglePanel());
document.querySelectorAll('.chip').forEach(c => c.addEventListener('click', () => {
  chatInput.value = c.dataset.p;
  chatInput.dispatchEvent(new Event('input'));
  chatInput.focus();
}));

// --- Initial load: chat list and the chat named in the URL (#<session-id>) ---
(async () => {
  await loadAgents();
  await refreshChats();
  const id = decodeURIComponent(location.hash.slice(1));
  if (id) await openSession(id); else refreshFiles();
})();

// --- Inline images: click to enlarge; a broken image becomes a link instead of an empty box ---
const lightbox = (() => {
  const el = document.createElement('div');
  el.className = 'lightbox'; el.hidden = true;
  el.innerHTML = '<img alt=""><button type="button" class="lb-close" title="Close">×</button>';
  document.body.appendChild(el);
  const img = el.querySelector('img');
  const close = () => { el.hidden = true; img.removeAttribute('src'); };
  el.addEventListener('click', close);
  document.addEventListener('keydown', e => { if (e.key === 'Escape' && !el.hidden) close(); });
  return { open(src, alt) { img.src = src; img.alt = alt || ''; el.hidden = false; } };
})();
document.addEventListener('click', e => {
  const im = e.target.closest && e.target.closest('img.md-img, img.tool-img, img.ord-img');
  if (im && im.src) { e.preventDefault(); lightbox.open(im.currentSrc || im.src, im.alt); }
});
document.addEventListener('error', e => {
  const im = e.target;
  if (!im || im.tagName !== 'IMG' || !im.matches('.md-img, .tool-img, .ord-img')) return;
  const a = document.createElement('a');
  a.className = 'img-fail';
  a.textContent = 'Image could not be loaded' + (im.alt ? ': ' + im.alt : '');
  if (/^https?:/i.test(im.src)) { a.href = im.src; a.target = '_blank'; a.rel = 'noopener'; a.textContent += ' (open link)'; }
  im.replaceWith(a);
}, true);
