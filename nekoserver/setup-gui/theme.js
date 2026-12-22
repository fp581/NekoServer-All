/* The setup window's theme, as on the dashboard: two looks, each dark or light.
   Professional (quiet colours) is the one it starts with; the ◐ button changes to
   Moonlit Neko, the cat's colours, and back. The ☾ / ☀ button changes between dark and
   light. Both choices are remembered in this browser, for as long as it keeps them for
   this window's address (the dashboard keeps its own, in Settings).
   Loaded in the page's head, before anything is drawn, so a choice never flashes the
   other colours first. (setup.js does the rest of the page.) */
(() => {
  'use strict';
  const KEY = 'neko-theme'; // the dashboard's names and format (a JSON string)
  const LOOK_KEY = 'neko-look';
  // The two buttons' words, whole, for each look and the theme they switch to (the
  // dark or light theme of the look shown, and the other look).
  const THEME_BUTTON = {
    professional: {
      light: { title: 'Switch to Light', label: 'Switch to the light theme (Light)' },
      dark: { title: 'Switch to Dark', label: 'Switch to the dark theme (Dark)' }
    },
    neko: {
      light: { title: 'Switch to Lamplight', label: 'Switch to the light theme (Lamplight)' },
      dark: { title: 'Switch to Neko night', label: 'Switch to the dark theme (Neko night)' }
    }
  };
  const LOOK_BUTTON = {
    professional: 'Switch to the Moonlit Neko look',
    neko: 'Switch to the Professional look'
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
    const button = document.getElementById('theme-toggle');
    if (button) {
      const words = THEME_BUTTON[look][theme === 'dark' ? 'light' : 'dark'];
      button.title = words.title;
      button.setAttribute('aria-label', words.label);
    }
    const other = document.getElementById('look-toggle');
    if (other) {
      other.title = LOOK_BUTTON[look];
      other.setAttribute('aria-label', LOOK_BUTTON[look]);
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
