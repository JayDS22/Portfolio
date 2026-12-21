// Theme toggle: swaps the CSS variables defined under html[data-theme="dark"]
// in modern.css. The init script in each page's <head> applies the saved
// preference before render to avoid a flash; this file owns the click handler
// and keeps the button icon in sync.
(function () {
  const root = document.documentElement;

  function currentTheme() {
    return root.dataset.theme === 'dark' ? 'dark' : 'light';
  }

  function syncIcon() {
    const btn = document.getElementById('theme-toggle');
    if (!btn) return;
    const useEl = btn.querySelector('use');
    if (!useEl) return;
    // Show the destination, not the current state: in light mode show the moon
    // (click to go dark), in dark mode show the sun (click to go light).
    const dest = currentTheme() === 'dark' ? 'sun' : 'moon';
    useEl.setAttribute('href', '#i-' + dest);
    btn.setAttribute('aria-label', 'Switch to ' + (dest === 'sun' ? 'light' : 'dark') + ' theme');
  }

  function setTheme(t) {
    root.dataset.theme = t;
    try { localStorage.setItem('theme', t); } catch (e) {}
    syncIcon();
  }

  function init() {
    syncIcon();
    const btn = document.getElementById('theme-toggle');
    if (btn) btn.addEventListener('click', function () {
      setTheme(currentTheme() === 'dark' ? 'light' : 'dark');
    });
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', init);
  } else {
    init();
  }
})();

// Theme picker (temporary preview widget). Cycles the whole UI through
// 5 distinct design directions so the site owner can pick one. Winning
// theme becomes the :root default; this picker gets removed in a follow-up.
(function () {
  const THEMES = ['dark', 'paper', 'brutal', 'terminal', 'neon', 'aurora', 'plasma', 'midnight', 'ocean', 'classic'];
  const root = document.documentElement;

  function currentTheme() {
    try {
      const stored = localStorage.getItem('uitheme');
      return THEMES.indexOf(stored) >= 0 ? stored : 'dark';
    } catch (e) { return 'dark'; }
  }

  function applyTheme(name) {
    THEMES.forEach(t => root.classList.remove('theme-' + t));
    if (name !== 'dark') root.classList.add('theme-' + name);
    try { localStorage.setItem('uitheme', name); } catch (e) {}
    const label = document.querySelector('.palette-picker-name');
    if (label) label.textContent = name;
  }

  function initPicker() {
    if (document.querySelector('.palette-picker')) return;
    const btn = document.createElement('button');
    btn.className = 'palette-picker';
    btn.type = 'button';
    btn.setAttribute('aria-label', 'Cycle UI theme (preview)');
    btn.innerHTML = '<span class="palette-picker-dot"></span><span class="palette-picker-name">' + currentTheme() + '</span>';
    btn.addEventListener('click', function () {
      const idx = THEMES.indexOf(currentTheme());
      applyTheme(THEMES[(idx + 1) % THEMES.length]);
    });
    document.body.appendChild(btn);
  }

  applyTheme(currentTheme());

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', initPicker);
  } else {
    initPicker();
  }
})();
