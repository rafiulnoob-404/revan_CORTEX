const THEMES = { classic: 'Classic', forest: 'Forest', blue: 'Blue' };
const themeBtn = document.getElementById('theme-btn');
const themeName = document.getElementById('theme-name');

function setTheme(t) {
  if (!THEMES[t]) t = 'classic';
  document.documentElement.dataset.theme = t;
  themeName.textContent = THEMES[t];
  try { localStorage.setItem('theme', t); } catch (e) {}
}

themeBtn.addEventListener('click', () => {
  const keys = Object.keys(THEMES);
  const cur = keys.indexOf(document.documentElement.dataset.theme);
  setTheme(keys[(cur + 1) % keys.length]);
});
setTheme(document.documentElement.dataset.theme);
