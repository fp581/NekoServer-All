/* The setup window's theme, as on the dashboard: two looks, each dark or light.
   Professional (quiet colours) is the one it starts with (1.1.0); the ◐ button changes to
   Moonlit Neko, the cat's colours, and back. The ☾ / ☀ button changes between dark and
   light. Both choices are remembered in this browser, for as long as it keeps them for
   this window's address (the dashboard keeps its own, in Settings).
   Loaded in the page's head, before anything is drawn, so a choice never flashes the
   other colours first. (setup.js does the rest of the page.) */
(() => {
  'use strict';
  const KEY = 'neko-theme'; // the dashboard's names and format (a JSON string)
  const LOOK_KEY = 'neko-look';
  const LOOKS = {
    professional: { dark: 'Dark', light: 'Light', name: 'Professional' },
    neko: { dark: 'Neko night', light: 'Lamplight', name: 'Moonlit Neko' }
  };
  const root = document.documentElement;

  /* The browser may refuse storage (a private window, a locked-down profile): the
     choice then lasts as long as the window. */
  function read(key) {
    try {
      return JSON.parse(localStorage.getItem(key));
    } catch {
      return null;
    }
  }
  function stored() {
    const theme = read(KEY);
    return theme === 'light' ? 'light' : 'dark';
  }
  function storedLook() {
    const look = read(LOOK_KEY);
    return look === 'neko' ? 'neko' : 'professional';
  }
  function store(key, value) {
    try {
      localStorage.setItem(key, JSON.stringify(value));
    } catch {
      /* not kept; it still applies to this window */
    }
  }

  function apply(theme, look) {
    root.dataset.nekoTheme = theme;
    root.dataset.nekoLook = look;
    // On the root itself too: no stylesheet outranks it.
    root.style.colorScheme = theme;
    const names = LOOKS[look];
    const button = document.getElementById('theme-toggle');
    if (button) {
      const to = theme === 'dark' ? 'light' : 'dark';
      button.title = 'Switch to ' + names[to];
      button.setAttribute('aria-label', 'Switch to the ' + to + ' theme (' + names[to] + ')');
    }
    const other = document.getElementById('look-toggle');
    if (other) {
      const next = LOOKS[look === 'neko' ? 'professional' : 'neko'].name;
      other.title = 'Switch to the ' + next + ' look';
      other.setAttribute('aria-label', 'Switch to the ' + next + ' look');
    }
  }

  function change(theme, look) {
    if (matchMedia('(prefers-reduced-motion: reduce)').matches) {
      apply(theme, look);
      return;
    }
    if (typeof document.startViewTransition === 'function') {
      document.startViewTransition(() => apply(theme, look));
      return;
    }
    root.classList.add('theme-easing');
    apply(theme, look);
    setTimeout(() => root.classList.remove('theme-easing'), 500);
  }
  function toggle() {
    const theme = root.dataset.nekoTheme === 'light' ? 'dark' : 'light';
    store(KEY, theme);
    change(theme, root.dataset.nekoLook);
  }
  function toggleLook() {
    const look = root.dataset.nekoLook === 'neko' ? 'professional' : 'neko';
    store(LOOK_KEY, look);
    change(root.dataset.nekoTheme, look);
  }

  apply(stored(), storedLook());
  document.addEventListener('DOMContentLoaded', () => {
    apply(root.dataset.nekoTheme, root.dataset.nekoLook);
    document.getElementById('theme-toggle').addEventListener('click', toggle);
    document.getElementById('look-toggle')?.addEventListener('click', toggleLook);
  });
})();
