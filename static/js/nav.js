// prompt-jump navigator
// --- Prompt jump navigator (right edge: dashes -> hover list -> click to jump) ---
const promptNav = (() => {
  const nav = document.getElementById('prompt-nav');
  const tip = document.getElementById('pn-tip');
  const items = [];   // { text, msgEl, btn }
  const reduceMotion = window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches;
  let ticking = false;

  function add(text, msgEl) {
    const btn = document.createElement('button');
    btn.className = 'pn-item';
    const label = document.createElement('span');
    label.className = 'pn-text';
    label.textContent = text.replace(/\s+/g, ' ').trim();
    const dash = document.createElement('span');
    dash.className = 'pn-dash';
    btn.append(label, dash);
    btn.addEventListener('click', () => msgEl.scrollIntoView({ behavior: reduceMotion ? 'auto' : 'smooth', block: 'start' }));
    btn.addEventListener('mouseenter', () => {
      if (!nav.matches(':hover')) return;
      tip.textContent = text;
      tip.style.display = '-webkit-box';
      const r = btn.getBoundingClientRect();
      const nr = nav.getBoundingClientRect();
      tip.style.right = (window.innerWidth - nr.left + 8) + 'px';
      tip.style.top = Math.max(8, r.top - 6) + 'px';
    });
    btn.addEventListener('mouseleave', () => { tip.style.display = 'none'; });
    nav.appendChild(btn);
    items.push({ text, msgEl, btn });
    nav.classList.toggle('show', items.length >= 2);
    update();
  }

  function update() {
    if (!items.length) return;
    const top = chatContainer.getBoundingClientRect().top + 90;
    let active = 0;
    items.forEach((it, i) => { if (it.msgEl.getBoundingClientRect().top <= top) active = i; });
    // pinned to bottom -> last prompt
    if (chatContainer.scrollHeight - chatContainer.scrollTop - chatContainer.clientHeight < 4) active = items.length - 1;
    items.forEach((it, i) => it.btn.classList.toggle('active', i === active));
    items[active].btn.scrollIntoView({ block: 'nearest' });
  }

  chatContainer.addEventListener('scroll', () => {
    if (ticking) return;
    ticking = true;
    requestAnimationFrame(() => { ticking = false; update(); });
  }, { passive: true });
  nav.addEventListener('mouseleave', () => { tip.style.display = 'none'; });

  function clear() { nav.innerHTML = ''; items.length = 0; nav.classList.remove('show'); tip.style.display = 'none'; }
  return { add, update, clear };
})();

