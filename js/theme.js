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

// Palette picker (temporary preview widget). Cycles accent color through
// 5 options so the site owner can decide which to adopt. Winning palette
// becomes the :root --accent; this picker gets removed in a follow-up commit.
(function () {
  const PALETTES = ['green', 'amber', 'cyan', 'violet', 'ultra'];
  const root = document.documentElement;

  function currentPalette() {
    try {
      const stored = localStorage.getItem('palette');
      return PALETTES.indexOf(stored) >= 0 ? stored : 'green';
    } catch (e) { return 'green'; }
  }

  function applyPalette(name) {
    PALETTES.forEach(p => root.classList.remove('pal-' + p));
    if (name !== 'green') root.classList.add('pal-' + name);
    try { localStorage.setItem('palette', name); } catch (e) {}
    const label = document.querySelector('.palette-picker-name');
    if (label) label.textContent = name;
  }

  function initPicker() {
    if (document.querySelector('.palette-picker')) return;
    const btn = document.createElement('button');
    btn.className = 'palette-picker';
    btn.type = 'button';
    btn.setAttribute('aria-label', 'Cycle accent color palette (preview)');
    btn.innerHTML = '<span class="palette-picker-dot"></span><span class="palette-picker-name">' + currentPalette() + '</span>';
    btn.addEventListener('click', function () {
      const idx = PALETTES.indexOf(currentPalette());
      applyPalette(PALETTES[(idx + 1) % PALETTES.length]);
    });
    document.body.appendChild(btn);
  }

  applyPalette(currentPalette());

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', initPicker);
  } else {
    initPicker();
  }
})();
