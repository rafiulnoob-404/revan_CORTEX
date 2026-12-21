// orders: admin dashboard. Incoming orders arrive live (long-poll on /api/orders/events), with an unread badge, a toast,
// status controls, the receipt and the customer's memory file. Uses api(), sleep(), copyText(), flashCopied() from chat.js.
(() => {
  const $ = id => document.getElementById(id);
  const btn = $('orders-btn'), badge = $('orders-badge'), panel = $('orders-panel'), list = $('orders-list'),
        filter = $('orders-filter'), toasts = $('toasts');
  const NEXT = { new: ['confirmed', 'Confirm'], confirmed: ['shipped', 'Mark shipped'], shipped: ['delivered', 'Mark delivered'] };
  const PAY = { cod: 'Cash on delivery', advance: 'Advance' };
  const ZONE = { inside_dhaka: 'Inside Dhaka', outside_dhaka: 'Outside Dhaka', express_dhaka: 'Express Dhaka' };
  const esc = escHtml;
  const baseTitle = document.title;
  let orders = [], unread = 0, after = 0, fresh = new Set(), readTimer = null;

  const fmt = n => Number(n).toLocaleString('en-US');
  const isOpen = () => !panel.hidden;

  function setUnread(n) {
    unread = Math.max(0, n | 0);
    badge.textContent = unread; badge.hidden = !unread;
    document.title = unread ? `(${unread}) ${baseTitle}` : baseTitle;
  }

  function toast(text, kind) {
    const t = document.createElement('div');
    t.className = 'toast ' + (kind || '');
    t.textContent = text;
    t.addEventListener('click', () => { t.remove(); if (kind === 'order') openPanel(); });
    toasts.appendChild(t);
    setTimeout(() => t.remove(), kind === 'order' ? 12000 : 8000);
  }
  function beep() {
    try {
      const c = new (window.AudioContext || window.webkitAudioContext)(), o = c.createOscillator(), g = c.createGain();
      o.frequency.value = 880; g.gain.value = 0.04; o.connect(g); g.connect(c.destination); o.start();
      setTimeout(() => { o.stop(); c.close(); }, 160);
    } catch (e) {}
  }

  function card(o) {
    const items = o.items.map(i => `<li><span>${esc(i.name)} × ${i.qty}</span><span>${fmt(i.line_total)}</span></li>`).join('');
    const sums = [`<div><span>Subtotal</span><span>${fmt(o.subtotal)}</span></div>`,
      o.discount ? `<div><span>Discount (${o.discount_pct}%)</span><span>−${fmt(o.discount)}</span></div>` : '',
      `<div><span>Delivery</span><span>${fmt(o.delivery_fee)}</span></div>`,
      `<div class="tot"><span>Total (BDT)</span><span>${fmt(o.total)}</span></div>`].join('');
    const receipt = o.receipt_sent === true ? '<span class="rc ok">receipt sent ✓</span>'
      : o.receipt_sent === false ? '<span class="rc bad">receipt NOT delivered</span><button class="mini" data-act="resend">Resend</button>' : '';
    const next = NEXT[o.status];
    return `<article class="ord st-${esc(o.status)}${fresh.has(o.id) ? ' is-new' : ''}" data-id="${esc(o.id)}">
      <header><b>${esc(o.id)}</b><span class="ord-time">${esc(String(o.created).slice(0, 16))}</span><span class="ord-st">${esc(o.status)}</span></header>
      <div class="ord-who"><b>${esc(o.name)}</b> · ${esc(o.phone)}</div>
      <div class="ord-addr">${esc(o.address)}${o.address_warning ? ' <span class="warn">⚠ incomplete</span>' : ''}</div>
      <ul class="ord-items">${items}</ul>
      <div class="ord-sum">${sums}</div>
      <div class="ord-meta">${esc(PAY[o.payment] || o.payment)} · ${esc(ZONE[o.zone] || o.zone)} ${receipt}</div>
      ${o.note ? `<div class="ord-note">Note: ${esc(o.note)}</div>` : ''}
      <div class="ord-actions">
        ${next ? `<button class="pill primary" data-act="status" data-to="${next[0]}">${next[1]}</button>` : ''}
        ${o.status !== 'cancelled' && o.status !== 'delivered' ? '<button class="pill" data-act="status" data-to="cancelled">Cancel</button>' : ''}
        <button class="pill" data-act="receipt">Receipt</button>
        <button class="pill" data-act="profile">Customer file</button>
      </div></article>`;
  }

  function render() {
    const f = filter.value;
    const rows = orders.filter(o => !f || o.status === f);
    list.innerHTML = rows.length ? rows.map(card).join('') : '<div class="empty-note">No orders yet</div>';
  }

  function upsert(o) {
    const i = orders.findIndex(x => x.id === o.id);
    if (i >= 0) orders[i] = o; else orders.unshift(o);
  }

  async function loadAll() {
    const r = await api('/api/orders?limit=200');
    orders = r.orders; after = r.next; setUnread(r.unread); render();
  }

  function onEvent(ev) {
    if (ev.type === 'order_new') {
      upsert(ev.order); fresh.add(ev.order.id); setUnread(ev.unread);
      toast(`New order ${ev.order.id} · ${ev.order.name} · ${fmt(ev.order.total)} BDT`, 'order'); beep();
      if (isOpen()) scheduleRead();
    } else if (ev.type === 'order_status') {
      upsert(ev.order); setUnread(ev.unread);
    } else if (ev.type === 'alert') {
      toast(ev.message, ev.level === 'error' ? 'bad' : 'warn');
    }
    render();
  }

  async function pollLoop() {
    let fails = 0;
    for (;;) {
      try {
        const r = await api(`/api/orders/events?after=${after}`);
        if (fails >= 3) await loadAll();                  // reconnected after a long outage: do not trust missed events
        fails = 0;
        if (r.next < after) { await loadAll(); continue; }   // the server restarted: its feed starts again from 0
        after = r.next;
        r.events.forEach(onEvent);
      } catch (e) { fails++; await sleep(Math.min(10000, 1000 * fails)); }
    }
  }

  function scheduleRead() {
    clearTimeout(readTimer);
    readTimer = setTimeout(async () => {
      try { const r = await api('/api/orders/read', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}' }); setUnread(r.unread); } catch (e) {}
    }, 1500);
  }

  function openPanel() {
    panel.hidden = false; render();
    if (unread) scheduleRead();
  }
  function closePanel() { panel.hidden = true; fresh.clear(); }

  function modal(title, text) {
    const o = document.createElement('div');
    o.className = 'modal-overlay active';
    o.innerHTML = `<div class="modal-box"><div class="modal-title">${esc(title)}</div><pre class="ord-pre"></pre>
      <div class="modal-actions"><button class="pill" data-m="copy">Copy</button><button class="pill primary" data-m="close">Close</button></div></div>`;
    o.querySelector('pre').textContent = text;
    o.addEventListener('click', async e => {
      const b = e.target.closest('[data-m]');
      if (e.target === o || (b && b.dataset.m === 'close')) o.remove();
      else if (b) flashCopied(b, await copyText(text));
    });
    document.body.appendChild(o);
  }

  list.addEventListener('click', async e => {
    const b = e.target.closest('button[data-act]');
    const art = e.target.closest('.ord');
    if (!b || !art) return;
    const o = orders.find(x => x.id === art.dataset.id);
    if (!o) return;
    try {
      if (b.dataset.act === 'status') {
        if (b.dataset.to === 'cancelled' && !confirm(`Cancel order ${o.id}? The stock goes back to the catalog.`)) return;
        const r = await api(`/api/orders/${encodeURIComponent(o.id)}/status`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ status: b.dataset.to }) });
        upsert(r.order); setUnread(r.unread); render();
      } else if (b.dataset.act === 'receipt') {
        const r = await api(`/api/orders/${encodeURIComponent(o.id)}/receipt`); modal('Receipt ' + o.id, r.text);
      } else if (b.dataset.act === 'profile') {
        const r = await api('/api/customers/' + encodeURIComponent(o.psid)); modal(o.name + ' — customer file', r.markdown);
      } else if (b.dataset.act === 'resend') {
        const r = await api(`/api/orders/${encodeURIComponent(o.id)}/receipt/resend`, { method: 'POST' });
        toast(r.ok ? 'Receipt sent' : 'Could not send: ' + r.error, r.ok ? '' : 'bad');
        if (r.ok) { o.receipt_sent = true; render(); }
      }
    } catch (err) { toast('Request failed: ' + err.message, 'bad'); }
  });

  btn.addEventListener('click', () => (isOpen() ? closePanel() : openPanel()));
  $('orders-close').addEventListener('click', closePanel);
  filter.addEventListener('change', render);

  loadAll().catch(() => {}).finally(pollLoop);
})();
