'use strict';
/* NekoServer dashboard.
 * It shows what the server reports. The only changes it can ask for go through the
 * root control service, which checks each one: fan curves and lighting, and (with the
 * PIN) restarting a server app or closing a desktop app. Other commands are only shown
 * for you to copy. Settings and favourites stay in this browser.
 * Data: /api/status (collector, every minute), /api/live (hardware, every few
 * seconds), /api/processes (only while the Processes page is open) and /api/control.
 */

/* ---------- small helpers ---------- */
const $ = id => document.getElementById(id);
const numeric = v => typeof v === 'number' && Number.isFinite(v);
const count = v => (numeric(v) && v >= 0 ? v : 0);
const list = v => (Array.isArray(v) ? v.filter(r => r && typeof r === 'object') : []); // rows (objects)
// Lists of words (an array's drives, a restart's reasons): `list` keeps rows only and
// would drop every one of them.
const words = v => (Array.isArray(v) ? v.filter(w => typeof w === 'string' && w) : []);
const values = v => (Array.isArray(v) ? v : []); // plain numbers or words
const object = v => (v && typeof v === 'object' && !Array.isArray(v) ? v : {});
const text = (v, fallback = '') => (typeof v === 'string' && v ? v : fallback);
/* The server's time, not this device's: a phone whose clock is off by a minute must not
 * see every reading as old. Learned from each answer (X-Server-Time). */
let clockOffset = 0;
const nowSeconds = () => Date.now() / 1000 + clockOffset;
function learnClock(response) {
  const server = Number(response.headers.get('X-Server-Time'));
  if (Number.isFinite(server) && server > 0) {
    clockOffset = server - Date.now() / 1000;
  }
}
const LOCAL = ['127.0.0.1', 'localhost', '[::1]'].includes(location.hostname);
/* A phone or tablet: no right-click there, so the ⋯ button is the way to the actions. */
const TOUCH = matchMedia('(pointer: coarse)').matches;
// How to open an app's or a process's menu here, each a whole sentence.
const APP_MENU_HOW = TOUCH ? 'Tap ⋯ on an app to restart it.' : 'Right-click an app to restart it.';
const PROCESS_MENU_HOW = TOUCH
  ? 'Tap ⋯ next to a program to restart its app or close a desktop app.'
  : 'Right-click a program to restart its app or close a desktop app.';

/* ---------- commands and settings quoted in sentences ----------
 * What a person types in a terminal, or writes in a settings file, exactly as it must be
 * typed. The sentences around them are words for people; these are not, so they are
 * never reworded or translated. */
const SETUP_COMMAND = 'sudo bash install.sh';
const RECOVER_COMMAND = SETUP_COMMAND + ' --recover';
const TAILSCALE_UP_COMMAND = 'sudo tailscale up';
const SENSORS_DETECT_COMMAND = 'sudo sensors-detect';
const ACCEPTANCE_COMMAND = 'sudo python3 acceptance.py --profile full --save';
const ENABLE_SERVICE_COMMAND = 'sudo systemctl enable --now <name>';
// Setup's settings file and the settings in it (config_checks.py and setup read them).
const MY_CONFIG = 'my-config.json';
const ONBOARDING_KEY = '"onboarding"';
const STREAMING_OFF = '"streaming": false';
const RGB_OFF = '"rgb": false';
const FAN_CONTROL_OFF = '"fan_control": false';
const SECURITY_UPDATES_KEY = '"security_updates"';
const SECURITY_UPDATES_OFF = SECURITY_UPDATES_KEY + ': false';
const MONTHLY_UPDATES_OFF = '"system_updates_monthly": false';
const MAINTENANCE_KEY = 'maintenance';
const HEALTH_WAIT_KEY = 'health_wait_seconds';
// The recovery menu's choices as it shows them (runtime/src/shared.json recovery_menu,
// which the menu takes them from), for sentences that tell a person which to pick.
const MENU_DRIVES = 'Check or repair a drive';
const MENU_CHECK_DRIVE = 'Check a drive that stopped taking new files';
const MENU_FIX_COPIES = 'Fix damaged backup copies';

/* The value of the first rule whose condition holds, else the fallback: a readable
 * replacement for chains of "a ? b : c ? d : e". Rules: [[condition, value], ...]. */
function firstOf(rules, fallback) {
  for (const [condition, value] of rules) {
    if (condition) {
      return value;
    }
  }
  return fallback;
}
/* An element with its class and its text. Text marked technical() reads left to right in
 * it, and text marked asGiven() in its own direction (dir="auto"). */
function el(tag, className, content) {
  const n = document.createElement(tag);
  if (className) {
    n.className = className;
  }
  if (isMarked(content)) {
    n.textContent = content.value;
    n.dir = content.isolated === 'technical' ? 'ltr' : 'auto';
  } else if (content !== undefined && content !== null) {
    n.textContent = String(content);
  }
  return n;
}
function put(id, nodes) {
  $(id).replaceChildren(...nodes);
}
function button(label, onClick, className = 'button small secondary') {
  const b = el('button', className, label);
  b.type = 'button';
  b.addEventListener('click', onClick);
  return b;
}
function readStore(key, fallback) {
  try {
    const raw = localStorage.getItem('neko-' + key);
    return raw === null ? fallback : JSON.parse(raw);
  } catch {
    return fallback;
  }
}
function saveStore(key, value) {
  try {
    localStorage.setItem('neko-' + key, JSON.stringify(value));
    return true;
  } catch {
    return false;
  }
}
function joined(parts) {
  return parts.filter(Boolean).join(' · ');
}
/* Whole sentences said one after another in one paragraph; empty ones are left out. */
function sentences(...said) {
  return said.filter(Boolean).join(' ');
}
/* A reason the server gave, without its last full stop, for a sentence that quotes it and
 * ends or goes on after it ("Still to do: {what}."). An ellipsis stays. */
function withoutStop(reason) {
  return reason.replace(/([^.])\.$/, '$1');
}
/* ---------- words for people ----------
 * So that every sentence can be translated as one whole (WRITING.md, "Writing for
 * translation", which shows each helper with an example). The
 * page's language and writing direction are set here and nowhere else. This block is in
 * dashboard/app.js and in setup-gui/setup.js, word for word (the two pages share no file):
 * tests/test_translatable.py checks that the two copies match. */
const LOCALE = 'en-GB';
const DIRECTION = 'ltr';
const PLURALS = new Intl.PluralRules(LOCALE);
const LISTS = {
  and: { type: 'conjunction', style: 'long' },
  or: { type: 'disjunction', style: 'long' },
  plain: { type: 'unit', style: 'short' }
};
// A value's place in a sentence: '{name}'.
const MARK = /\{(\w+)\}/g;
// Unicode's invisible isolates, which keep a value's own direction inside a sentence that
// reads the other way: left to right for a technical value, its own for a given name.
const ISOLATES = { technical: ['\u2066', '\u2069'], given: ['\u2068', '\u2069'] };

/* The page's language and direction, on its root element (<html>). */
function showLanguage(root) {
  root.lang = LOCALE;
  root.dir = DIRECTION;
}
/* A value that is never translated and always reads left to right: a command, a path, an
 * address, a serial number, a setting's name, an error code. */
function technical(value) {
  return Object.freeze({ isolated: 'technical', value: String(value) });
}
/* A name a person or another app gave (a drive's label, a folder, an app's own name, a
 * family member): shown as it was given, in the direction it is written in. */
function asGiven(value) {
  return Object.freeze({ isolated: 'given', value: String(value) });
}
function isMarked(value) {
  return value !== null && typeof value === 'object' && Object.hasOwn(ISOLATES, value.isolated);
}
/* A value as text in a sentence. A marked one is set apart by the isolates only on a page
 * that reads right to left: left to right, it needs none. */
function plainValue(value) {
  if (!isMarked(value)) {
    return String(value);
  }
  if (DIRECTION === 'ltr') {
    return value.value;
  }
  const [start, end] = ISOLATES[value.isolated];
  return start + value.value + end;
}
/* A sentence with its named values put in: filled('Back up {folder}', { folder: 'Photos' }).
 * A mark that `named` does not name stays as it is. */
function filled(sentence, named) {
  return sentence.replace(MARK, (mark, key) => (Object.hasOwn(named, key) ? plainValue(named[key]) : mark));
}
/* A sentence about a number, in the form the language's plural rules choose for it. Each
 * form is a whole sentence, '{count}' standing for the number: counted(2, { one: '{count}
 * backup failed', other: '{count} backups failed' }). English has `one` and `other`; a
 * language with more forms (`two`, `few`, `many`) adds them, and `other` stands in for any
 * form not given. `named`: the sentence's other values, and `count` too, to show the number
 * some other way than as it is. */
function counted(n, forms, named) {
  return filled(forms[PLURALS.select(n)] ?? forms.other, { count: n, ...named });
}
/* A list as the language says it: listed(['A', 'B', 'C']) is "A, B and C"; with 'or',
 * "A, B or C"; 'plain' is a list that is not part of a sentence: "A, B, C". */
function listed(items, how = 'and') {
  return new Intl.ListFormat(LOCALE, LISTS[how]).format(items.map(plainValue));
}
/* ---------- end of words for people ---------- */

/* Counts said in several places, each form a whole phrase (counted()). */
const FILES = { one: '{count} file', other: '{count} files' };
const BACKUPS = { one: '{count} backup', other: '{count} backups' };

/* A sentence with its named values put in, for append(): its words as text, and a value
 * marked technical() or asGiven() in a <bdi> of its own (el above), so it keeps its
 * direction in a sentence that reads the other way. */
function filledNodes(sentence, named) {
  const parts = sentence.split(MARK).map((part, i) => (i % 2 ? markPart(part, named) : part));
  return parts.filter(part => part !== '');
}
// split() gives the sentence's words and the names in its marks by turns.
function markPart(key, named) {
  if (!Object.hasOwn(named, key)) {
    return '{' + key + '}';
  }
  return isMarked(named[key]) ? el('bdi', '', named[key]) : String(named[key]);
}

/* ---------- formatting ---------- */
function bytes(v) {
  if (!numeric(v) || v < 0) {
    return '—';
  }
  const units = ['B', 'KB', 'MB', 'GB', 'TB', 'PB'];
  let i = 0;
  while (v >= 1000 && i < units.length - 1) {
    v /= 1000;
    i++;
  }
  return v.toFixed(v >= 100 || i === 0 ? 0 : 1) + ' ' + units[i]; // never split "812 MB"
}
function rpm(v) {
  return numeric(v) ? Math.round(v) + ' RPM' : '—';
}
function degrees(v) {
  return Math.round(v) + ' °C';
}
function rate(v) {
  return numeric(v) ? bytes(v) + '/s' : '—';
}
function pct(v) {
  if (!numeric(v)) {
    return '—';
  }
  return v.toFixed(v >= 10 ? 0 : 1) + '%';
}
function ago(at) {
  if (!numeric(at) || at <= 0) {
    return 'never';
  }
  const d = nowSeconds() - at;
  if (d < -60) {
    return 'in the future (check your server’s clock)';
  }
  if (d < 60) {
    return 'just now';
  }
  if (d < 3600) {
    return Math.floor(d / 60) + ' min ago';
  }
  if (d < 86400) {
    return Math.floor(d / 3600) + ' h ago';
  }
  return counted(Math.floor(d / 86400), { one: '{count} day ago', other: '{count} days ago' });
}
function duration(s) {
  if (!numeric(s) || s < 0) {
    return '—';
  }
  if (s >= 86400) {
    return Math.floor(s / 86400) + 'd ' + Math.floor((s % 86400) / 3600) + 'h';
  }
  return Math.floor(s / 3600) + 'h ' + Math.floor((s % 3600) / 60) + 'm';
}
function clamp(v, lo = 0, hi = 100) {
  return Math.max(lo, Math.min(hi, v));
}
function linkSpeed(mbps) {
  return mbps >= 1000 ? mbps / 1000 + ' Gb/s' : mbps + ' Mb/s';
}

/* ---------- vocabulary ---------- */
/* How each app looks on the page: its icon, which group it is in, and their order. Its
 * name, description and ports are the server's to say (shared.json, which setup and the
 * runtime read; the collector puts them in each app's row), so the page keeps no copy
 * of its own that could drift from them. The two shortcuts are the page's own. */
const CATALOG = {
  jellyfin: { icon: '▶', category: 'everyday' },
  immich: { icon: '✿', category: 'everyday' },
  navidrome: { icon: '♫', category: 'everyday' },
  nextcloud: { icon: '☁', category: 'everyday' },
  seerr: { icon: '✦', category: 'everyday' },
  sonarr: { icon: '◎', category: 'manage' },
  radarr: { icon: '◉', category: 'manage' },
  bazarr: { icon: '¶', category: 'manage' },
  lidarr: { icon: '≋', category: 'manage' },
  prowlarr: { icon: '◇', category: 'manage' },
  qbittorrent: { icon: '↓', category: 'manage' },
  steam: { name: 'Steam Big Picture', description: 'Games on the TV', icon: '◈', category: 'everyday', shortcut: true },
  youtube: { name: 'YouTube', description: 'Watch in your browser', icon: '▶', category: 'everyday', shortcut: true }
};
/* An app as the page shows it: its look, with its name, description and ports from its row
 * in the readings (`app`, or the one in the current readings). */
function appSpec(id, app) {
  const look = CATALOG[id];
  if (!look || look.shortcut) {
    return look || null;
  }
  const row = app || list(state.status?.applications).find(a => a.id === id) || {};
  const port = n => (Number.isInteger(n) && n > 0 && n < 65536 ? n : null);
  return {
    ...look,
    name: text(row.name, id),
    description: text(row.description, ''),
    port: port(row.port),
    tailnet: port(row.tailnet)
  };
}
const JOB_UNITS = {
  archive: 'nekoserver-photo-preservation.service',
  database: 'nekoserver-immich-db-backup.service',
  external: 'nekoserver-photo-backup.service',
  applications: 'nekoserver-app-backup.service',
  host: 'nekoserver-host-backup.service',
  music: 'nekoserver-music-backup.service',
  monthly: 'nekoserver-maintenance.service',
  maintenance: 'nekoserver-maintenance.service',
  updates: 'nekoserver-updates.service',
  update_check: 'nekoserver-update-check.service',
  upgrade: 'nekoserver-upgrade-resume.service',
  cards: 'nekoserver-cards.service'
};
/* The service a job runs as: the status says (the weekly photo schedule runs the
   database copy, an upgrade runs as nekoserver-upgrade@<release>), else the usual one. */
function jobUnit(job) {
  const said = text(job?.unit);
  return /^nekoserver-[A-Za-z0-9@._-]{1,80}\.service$/.test(said) ? said : JOB_UNITS[job?.id] || null;
}
const LABELS = {
  pass: 'Passed',
  fail: 'Failed',
  critical: 'Urgent',
  warning: 'Needs attention',
  unknown: 'Not checked yet',
  needs_setup: 'Action required',
  stale: 'Overdue',
  partial: 'Incomplete',
  running: 'Running',
  starting: 'Starting',
  unhealthy: 'Health check failed',
  unresponsive: 'Not responding',
  healthy: 'Healthy',
  missing: 'Not found in Docker',
  exited: 'Stopped',
  paused: 'Paused',
  created: 'Not started',
  restarting: 'Restarting',
  dead: 'Stopped',
  ambiguous: 'Status unknown',
  docker_down: 'Docker not responding',
  disabled: 'Off',
  pending: 'Not finished',
  outdated: 'Out of date',
  not_set_up: 'Not set up'
};
const ROUTES = {
  home: 'Home',
  ask: 'Ask Neko',
  apps: 'Apps',
  add: 'Add apps',
  backups: 'Backups',
  restore: 'Restore',
  hardware: 'Hardware',
  sensors: 'Sensors',
  cooling: 'Fans & lights',
  processes: 'Processes',
  health: 'Server health',
  updates: 'Updates',
  media: 'Media folders',
  drives: 'Drives',
  broken: 'Broken or missing drive',
  cards: 'Backup cards',
  nest: 'Family Nest',
  themes: 'Themes',
  attention: 'Alerts',
  help: 'Help'
};
/* Pages that show live hardware readings (polled every few seconds). */
const LIVE_ROUTES = new Set(['home', 'hardware', 'sensors']);
/* Pages whose buttons change something: they read whether this device may (the PIN).
 * Ask Neko is one: asking and approving a fix need the PIN; Updates too (an update, an
 * upgrade). */
const CONTROL_ROUTES = new Set([
  'cooling',
  'apps',
  'add',
  'processes',
  'home',
  'ask',
  'restore',
  'media',
  'drives',
  'broken',
  'cards',
  'nest',
  'updates'
]);
/* Short, stable error codes. E10 to E49 come from the server; E01, E02 and E12 are
 * noticed by this page. Each says what happened (the title), then how it affects you and
 * what to do next; the code comes second, for searching and for help. serve.rs and
 * DASHBOARD.md list the same table. */
const ERRORS = {
  E01: ['Can’t reach your server', 'Check that your server is on. Away from home, turn on Tailscale on this device.'],
  E02: [
    'Your server is taking longer than usual',
    'A backup or an update may be running. This page tries again automatically.'
  ],
  E10: ['Waiting for your server’s status', 'This usually takes up to a minute after your server starts.'],
  E11: ['Couldn’t load the latest server status', 'Wait a minute. If this continues, run setup again on your server.'],
  E12: [
    'Server status is out of date',
    'No new status has arrived. Help shows how to check the service that collects it.'
  ],
  E20: [
    'Live hardware data is unavailable',
    'Other readings still update every minute. If live data doesn’t return, restart the dashboard.'
  ],
  E21: [
    'Server controls are unavailable',
    'Can’t reach the control service. PIN, fan, lighting, app and Ask Neko changes won’t work. See Help.'
  ],
  E40: ['Page not found', 'Choose a page from the menu.'],
  E41: ['Use your dashboard address', 'Open the address shown during setup, on the server or through Tailscale.'],
  E42: ['This request is not supported', 'Reload the page and try again.'],
  E43: [
    'Enter your dashboard PIN',
    'Apps, updates, Ask Neko, Restore, media, drives, cards, old backups, Family Nest and who can see this need it.'
  ],
  E44: ['Incorrect PIN', 'Check your PIN and try again. Forgot it? See “Your PIN” in DASHBOARD.md.'],
  E45: ['Too many PIN attempts', 'Wait until the time shown, then try again.'],
  E46: [
    'Couldn’t save your change',
    'Nothing changed. The system drive may be full or failing. See “Fans don’t change” in Help.'
  ],
  E47: [
    'Can’t complete this action right now',
    'Wait for the task that is running to finish, or connect the drive it needs. Then try again.'
  ],
  E48: [
    'Can’t stop this process here',
    'It is part of an app or of the system. Restart the whole app, or close a desktop app.'
  ],
  E49: [
    'Only the owner can see this',
    'If this is your server, sign this device in to Tailscale with the account your server uses.'
  ]
};
/* E21 on Fans & lights, where those are the controls that are missing. */
const FAN_CONTROLS_AWAY = [
  'Fan and lighting controls are unavailable',
  'Can’t reach the control service. Open Help to check it.'
];
class CodedError extends Error {
  constructor(code) {
    super(ERRORS[code]?.[0] || 'Error');
    this.code = ERRORS[code] ? code : 'E01';
  }
}
/* An error said as its title, with its code after it for searching and for help. */
function codeLine(code) {
  return filled('{title} ({code})', { title: ERRORS[code][0], code: technical(code) });
}

/* ---------- state ---------- */
const state = {
  route: 'home',
  status: null,
  statusError: null,
  live: null,
  liveError: null,
  processes: null,
  processError: null,
  control: null,
  controlError: null,
  history: [],
  issues: [],
  appFilter: 'all',
  processPage: 0,
  installPrompt: null,
  mine: new Set(),
  shown: new Set(), // app actions started here, and those already announced
  upgradeAsked: null, // the reading shown when an upgrade was started here
  cardsLook: null, // the Backup cards page's last look at the drives plugged in
  cardsPoll: 0, // the timer that looks again while a check or a take-back runs
  routed: false // a page has been shown (its sections, and only they, visible)
};
const savedFavorites = readStore('favorites', []);
const favorites = new Set(
  (Array.isArray(savedFavorites) ? savedFavorites : []).filter(id => Object.hasOwn(CATALOG, id))
);
const notified = new Set();

/* ---------- data ---------- */
async function getJson(path, timeoutMs = 8000, headers = {}) {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeoutMs);
  try {
    const response = await fetch(path, {
      cache: 'no-store',
      signal: controller.signal,
      credentials: 'same-origin',
      headers
    });
    learnClock(response);
    const raw = await response.text();
    if (raw.length > 6_000_000) {
      throw new CodedError('E11');
    }
    let body = null;
    try {
      body = JSON.parse(raw);
    } catch {
      throw new CodedError(response.ok ? 'E11' : 'E01');
    }
    if (!response.ok) {
      throw new CodedError(text(body?.error, 'E01'));
    }
    return body;
  } catch (error) {
    if (error instanceof CodedError) {
      throw error;
    }
    throw new CodedError(controller.signal.aborted ? 'E02' : 'E01');
  } finally {
    clearTimeout(timer);
  }
}
/* The collector lists every kind of backup NekoServer can make; one this server
 * doesn't use is only a placeholder. A backup counts once its schedule is installed
 * (even if switched off or broken) or it has ever run. */
function backupInUse(job) {
  return (
    job.timer?.installed === true ||
    numeric(job.last_success) ||
    numeric(job.last_attempt) ||
    ['running', 'pass', 'fail', 'partial', 'stale'].includes(job.status)
  );
}
function validStatus(raw) {
  if (raw?.format !== 'neko-dashboard-v1' || !numeric(raw.generated_at)) {
    throw new CodedError('E11');
  }
  const rows = (v, max = 200) => list(v).slice(0, max);
  return {
    ...raw,
    version: text(raw.version, 'unknown').slice(0, 40),
    metrics: object(raw.metrics),
    applications: rows(raw.applications, 20),
    storage: rows(raw.storage, 20),
    backups: rows(raw.backups, 30).filter(backupInUse),
    // Whether the collector listed a copy job at all, in use or not (backupsVerdict).
    backups_listed: copyJobListed(rows(raw.backups, 30)),
    alerts: rows(raw.alerts),
    integrity: rows(raw.integrity, 20),
    history: rows(raw.history, 120),
    startup: rows(raw.startup, 40),
    updates: rows(raw.updates, 20),
    waiting_updates: { ...object(raw.waiting_updates), apps: rows(raw.waiting_updates?.apps, 20) },
    nekoserver_release: object(raw.nekoserver_release),
    system_updates: object(raw.system_updates),
    media: { ...object(raw.media), checks: rows(raw.media?.checks) },
    acceptance: object(raw.acceptance),
    heartbeat: object(raw.heartbeat),
    notifications: object(raw.notifications),
    recovery: object(raw.recovery),
    tv: object(raw.tv),
    old_backups: object(raw.old_backups),
    assistant: object(raw.assistant),
    add_apps: raw.add_apps && typeof raw.add_apps === 'object' ? raw.add_apps : null
  };
}
const LOADERS = {
  status: async () => {
    state.status = validStatus(await getJson('/api/status'));
  },
  live: async () => {
    state.live = await getJson('/api/live');
    remember(state.live);
  },
  processes: async () => {
    state.processes = await getJson('/api/processes');
  },
  control: async () => {
    // When this reading was asked for: a save confirmed after that is newer than it.
    const asked = Date.now();
    state.control = await getJson('/api/control', 8000, tokenHeader());
    state.controlAsked = asked;
    announceActions();
  }
};
const ERROR_FIELD = { status: 'statusError', live: 'liveError', processes: 'processError', control: 'controlError' };
/* The server no longer takes this device for its owner's: the page is loaded again, so the
 * readings already shown leave the screen, and the server answers with its page for
 * everyone else. */
function leaveWhenNotOwner(code) {
  if (code === 'E49') {
    location.reload();
  }
}
const loading = {}; // kind: the reading on its way
const loadingNext = {}; // kind: the one asked for meanwhile, which follows it
/* A reading, then the page drawn. Asked for while one is on its way (after a change, or an
 * unlock), that one may have left before the change: one more follows it, shared by every
 * ask meanwhile. A timer's ask (`follow` false) is dropped then: the next tick comes. */
function load(kind, follow = true) {
  if (loading[kind]) {
    if (follow) {
      const next = () => {
        loadingNext[kind] = null;
        return load(kind);
      };
      loadingNext[kind] ??= loading[kind].then(next, next);
    }
    return loadingNext[kind] ?? loading[kind];
  }
  loading[kind] = (async () => {
    try {
      await LOADERS[kind]();
      state[ERROR_FIELD[kind]] = null;
    } catch (error) {
      state[ERROR_FIELD[kind]] = error.code || 'E01';
      leaveWhenNotOwner(error.code);
    } finally {
      loading[kind] = null;
      render();
    }
  })();
  return loading[kind];
}
/* A few minutes of live readings for the small charts. */
function remember(live) {
  const net = list(live.network).reduce(
    (sum, n) => [sum[0] + count(n.receive_bps), sum[1] + count(n.send_bps)],
    [0, 0]
  );
  const disk = list(live.disks).reduce((sum, d) => [sum[0] + count(d.read_bps), sum[1] + count(d.write_bps)], [0, 0]);
  state.history.push({
    at: live.generated_at,
    cpu: live.cpu?.percent,
    memory: live.memory?.percent,
    receive: net[0],
    send: net[1],
    read: disk[0],
    write: disk[1],
    gpus: Object.fromEntries(list(live.gpus).map(g => [g.id, g.percent]))
  });
  if (state.history.length > 90) {
    state.history.shift();
  }
}
/* When readings count as late: what they say themselves (late_after, decided once by the
 * collector, collect.rs), the same answer acceptance and the phone alerts use. Readings
 * from before they said so: the most it could be (a 5-minute interval). */
function statusMaxAge(s) {
  return Number.isInteger(s?.late_after) && s.late_after >= 180 && s.late_after <= 630 ? s.late_after : 630;
}
function statusStale() {
  const s = state.status;
  return !s || nowSeconds() - s.generated_at > statusMaxAge(s) || s.generated_at > nowSeconds() + 60;
}
/* Live readings are current only while their feed works and the last one is recent. */
function liveFresh() {
  const live = state.live;
  return !!live && !state.liveError && numeric(live.generated_at) && Math.abs(nowSeconds() - live.generated_at) <= 30;
}
/* The live readings to show as current, or null (the page then says what it shows). */
function currentLive() {
  return liveFresh() ? state.live : null;
}

/* ---------- shared pieces ---------- */
function badge(stateName, label) {
  return el(
    'span',
    'badge ' + (Object.hasOwn(LABELS, stateName) ? stateName : 'neutral'),
    label || LABELS[stateName] || 'Not checked yet'
  );
}
function setBadge(id, stateName, label) {
  const n = $(id);
  n.className = 'badge ' + stateName;
  n.textContent = label;
}
function meter(value, level = '') {
  const bar = el('div', 'meter ' + level),
    fill = el('span');
  fill.style.width = (numeric(value) ? clamp(value) : 0) + '%';
  bar.append(fill);
  return bar;
}
function spark(series, max, className = '') {
  const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
  svg.setAttribute('viewBox', '0 0 100 30');
  svg.setAttribute('preserveAspectRatio', 'none');
  svg.setAttribute('class', 'spark ' + className);
  svg.setAttribute('aria-hidden', 'true');
  const points = series.map((v, i) => [i, v]).filter(p => numeric(p[1]));
  if (points.length < 2) {
    return svg;
  }
  const top = max || Math.max(1, ...points.map(p => p[1]));
  const x = i => (i / (series.length - 1)) * 100;
  const y = v => 28 - clamp((v / top) * 26, 0, 26);
  const path = document.createElementNS(svg.namespaceURI, 'path');
  path.setAttribute(
    'd',
    points.map((p, i) => (i ? 'L' : 'M') + x(p[0]).toFixed(1) + ' ' + y(p[1]).toFixed(1)).join(' ')
  );
  svg.append(path);
  return svg;
}
function stat(label, value, detail, extra) {
  const card = el('article', 'stat');
  card.append(el('small', '', label), el('strong', 'stat-value', value));
  if (detail) {
    card.append(el('p', '', detail));
  }
  if (extra) {
    card.append(extra);
  }
  return card;
}
function hint(message) {
  return el('p', 'hint', message);
}
/* A long message shortened at a sentence (or else a word), never mid-word, with "Show
 * more" for the rest: the start, which says what happened, stays readable at a glance. */
const SHORT_TEXT = 200;
function shortText(words, limit = SHORT_TEXT) {
  if (words.length <= limit + 40) {
    return words;
  }
  const cut = words.slice(0, limit),
    sentence = cut.lastIndexOf('. ');
  if (sentence >= limit / 3) {
    return cut.slice(0, sentence + 1);
  }
  const space = cut.lastIndexOf(' ');
  return (space > 0 ? cut.slice(0, space) : cut).replace(/[,;:]$/, '') + '…';
}
function longText(className, words) {
  const p = el('p', className),
    short = shortText(words);
  if (short === words) {
    p.textContent = words;
    return p;
  }
  const shown = el('span', '', short),
    more = button(
      'Show more',
      () => {
        const open = more.getAttribute('aria-expanded') !== 'true';
        shown.textContent = open ? words : short;
        more.textContent = open ? 'Show less' : 'Show more';
        more.setAttribute('aria-expanded', String(open));
      },
      'more-text'
    );
  more.setAttribute('aria-expanded', 'false');
  p.append(shown, ' ', more);
  return p;
}
/* A stable name for a control that is rebuilt on refresh, so keyboard and controller
 * focus can return to it (see withFocus). */
function keyed(node, key) {
  node.dataset.focus = key;
  return node;
}
/* A fixed name for a part of the page that is not a control (data-part), so tests find
 * the part by it, never by its words, which may change. */
function marked(node, part) {
  node.dataset.part = part;
  return node;
}
/* What a control is called for withFocus: its stable name (keyed), else its kind and what
 * a screen reader says for it. */
function focusName(n) {
  return n.dataset?.focus || n.tagName + ':' + (n.getAttribute('aria-label') || n.textContent || '').trim();
}
const FOCUSABLE = 'a[href], button, input, select, textarea, [tabindex], [data-focus]';
/* Redraw, and give keyboard focus back to the same control when it was rebuilt: the one
 * with the same name (the first of several alike, the same one of them), so a keyboard
 * user on an app's ⋯ or an update's button is not sent back to the top at every refresh. */
function withFocus(draw) {
  const was = document.activeElement;
  if (!was || was === document.body) {
    draw();
    return;
  }
  const name = focusName(was);
  const alike = () => [...document.querySelectorAll(FOCUSABLE)].filter(n => focusName(n) === name);
  const which = alike().indexOf(was);
  draw();
  if (was.isConnected) {
    return; // not rebuilt: focus is still there
  }
  const again = alike();
  (again[which] || again[0])?.focus({ preventScroll: true });
}
function empty(message) {
  return el('p', 'empty', message);
}
function cardHeading(title, badgeNode) {
  const head = el('div', 'card-heading');
  head.append(el('h3', '', title), badgeNode);
  return head;
}
/* Temperature level: within 5 °C of the sensor's critical limit (or at its maximum,
 * or 85 °C when it reports neither) is hot; 15 °C below that is warm. */
function hotAt(sensor) {
  return firstOf(
    [
      [numeric(sensor.crit), sensor.crit - 5],
      [numeric(sensor.max), sensor.max]
    ],
    85
  );
}
function heat(value, sensor = {}) {
  const hot = hotAt(sensor);
  return firstOf(
    [
      [value >= hot, 'hot'],
      [value >= hot - 15, 'warm']
    ],
    ''
  );
}
const HEAT_BADGE = { hot: 'critical', warm: 'warning', '': 'pass' };

/* ---------- issues ---------- */
function integrityBad(check) {
  return ['damaged', 'both_damaged', 'disagree', 'missing'].reduce((sum, k) => sum + count(check[k]), 0);
}
/* An app's state, from its own health check where it has one (Docker's, or the app
 * check that asks it for a page). Processor use never counts: converting a video can
 * rightly keep every core busy, and that is not "not responding". */
function appState(app) {
  if (app.state !== 'running') {
    return text(app.state, 'unknown');
  }
  if (app.health === 'unhealthy' || app.health === 'starting') {
    return app.health;
  }
  if (app.responding === false) {
    return 'unresponsive';
  }
  return app.health === 'healthy' || app.responding === true ? 'healthy' : 'running';
}
const APP_OK = new Set(['running', 'healthy']);
/* An app's state in words. Docker did not answer about it ("unknown"): its state is not
 * known, which is not the same as a check that has not run yet (LABELS.unknown). */
function appStateLabel(st) {
  return (st !== 'unknown' && LABELS[st]) || LABELS.ambiguous;
}
function serverApps(s) {
  return list(s?.applications).filter(a => Object.hasOwn(CATALOG, a.id) && !CATALOG[a.id].shortcut);
}
const severity = urgent => (urgent ? 'critical' : 'warning');
/* Alerts about a drive: its guide, and the drives panel's cat. */
const STORAGE_ISSUE = /^(mount|space|smart|heat|nas|array-[a-z]+):/;
/* The jobs that update (the monthly run: backup, then updates; the update night, the
 * daily check, a NekoServer upgrade, the system updates): their guide is about updates,
 * not backups. */
const UPDATE_JOBS = new Set([
  'job:maintenance',
  'job:updates',
  'job:update_check',
  'job:upgrade',
  'job:system_updates',
  'job:system_updates_monthly'
]);
/* The alert that asks the owner who else may see the dashboard (collect.rs OWNER_CHOICE). */
const OWNER_CHOICE = 'dashboard:owner';
/* Which guide explains an alert, by its id. A step of setup that did not finish, a
 * shared folder that does not answer and Tailscale have guides of their own: the general
 * one (missing drives, stopped apps) did not help with those. */
const ALERT_GUIDES = [
  [id => UPDATE_JOBS.has(id), 'updates'],
  [id => id.startsWith('setup:'), 'setup'],
  [id => id.startsWith('tailscale:') || id === OWNER_CHOICE, 'remote'],
  [id => id.startsWith('integrity:'), 'integrity'],
  [id => id.startsWith('smart:'), 'health'],
  [id => id.startsWith('heat:'), 'drive_heat'],
  [id => STORAGE_ISSUE.test(id) || id.startsWith('share:'), 'storage'],
  [id => id === 'backups:old-kept', 'old_backups'],
  [id => id.startsWith('job:') || ['backup-key', 'backups:not-on-drive'].includes(id), 'backup'],
  [id => id.startsWith('startup:'), 'startup'],
  [id => id.startsWith('download-vpn:'), 'vpn'],
  [id => id === 'name-lookup', 'name_lookup'],
  [id => id === 'internet', 'internet'],
  [id => id === 'jellyfin:streaming-key', 'streaming'],
  [id => id.includes('heartbeat'), 'heartbeat'],
  [id => id.includes('notif'), 'notifications'],
  [id => id.includes('media') || id.startsWith('app:'), 'apps'],
  [id => id.includes('update'), 'updates']
];
function guideFor(id) {
  return ALERT_GUIDES.find(([matches]) => matches(id))?.[1] || 'general';
}
/* The service an alert is about, for the guide's log commands. */
function unitFor(id) {
  const [kind, name] = id.split(':');
  if (kind === 'job') {
    return jobUnit(list(state.status?.backups).find(b => b.id === name) || { id: name });
  }
  return kind === 'startup' ? name : null;
}
function issueCollector() {
  const rows = [],
    seen = new Set();
  const add = (id, title, detail, guide, level = 'warning', unit = null) => {
    if (seen.has(id)) {
      return;
    }
    seen.add(id);
    rows.push({ id, title, detail, guide, level, unit });
  };
  return { rows, add };
}
function alertIssues(s, add) {
  /* While a task that stops apps is at work (collect.rs task_pauses), an app's alert says this may be expected, in
   * place of the collector's advice to restart it, which waits until the task ends. */
  const paused = new Set(
    serverApps(s)
      .filter(a => a.task_pauses === true)
      .map(a => 'app:' + a.id)
  );
  for (const alert of s.alerts) {
    const raw = text(alert.id),
      id = raw.startsWith('backup:') ? 'job:' + raw.slice(7) : raw;
    const unit = unitFor(id);
    add(
      id || 'alert-' + s.alerts.indexOf(alert),
      text(alert.title, 'Your server needs attention'),
      paused.has(id)
        ? 'A backup, an update, an app being added or removed, or a drive or media folder change is running. It pauses your apps for a while, so this may be expected. They start again when it ends.'
        : text(alert.detail, 'Select View guide to see what to do.'),
      guideFor(id),
      severity(alert.level === 'critical'),
      unit
    );
  }
}
/* An app stopped on purpose: a drive it needs is missing, or the NAS check holds the
 * apps. The collector decides it (collect.rs mark_held) and its drive's alert names the
 * app, so the page shows that one alert, not one "stopped" per app. */
function heldByDrive(app) {
  return app.held === true;
}
function appIssues(s, add) {
  const apps = serverApps(s),
    notSetUp = apps.filter(a => appState(a) === 'not_set_up');
  for (const app of apps) {
    const st = appState(app);
    if (heldByDrive(app) || app.stopped_by_task === true) {
      continue; // stopped on purpose: a drive's alert says it, or it starts again by itself
    }
    // As the collector does, a reading Docker did not answer in time ("unknown") and a
    // health check still starting (an app restarted by a backup or an update) raise nothing.
    if (!APP_OK.has(st) && !['not_set_up', 'unknown', 'starting'].includes(st)) {
      add(
        'app:' + app.id,
        filled('{app} · {state}', { app: asGiven(appSpec(app.id, app).name), state: appStateLabel(st) }),
        'Try opening the app. An app can be running and still not work.',
        'apps',
        severity(['unhealthy', 'unresponsive', 'exited', 'dead'].includes(st))
      );
    }
  }
  // Setup stopped before it got to these apps: one item saying so, not one per app.
  if (notSetUp.length) {
    add(
      'setup-unfinished',
      'Setup isn’t finished yet',
      counted(
        notSetUp.length,
        {
          one: '{apps} is not set up yet. Run setup again on your server. It continues where it stopped.',
          other: '{apps} are not set up yet. Run setup again on your server. It continues where it stopped.'
        },
        { apps: listed(notSetUp.map(a => asGiven(appSpec(a.id, a).name))) }
      ),
      'setup'
    );
  }
}
const ARRAY_BADGES = {
  healthy: ['pass', 'Healthy'],
  rebuilding: ['warning', 'Rebuilding'],
  degraded: ['fail', 'Drive lost'],
  failing: ['fail', 'Drive failing'],
  warning: ['warning', LABELS.warning],
  unknown: ['unknown', LABELS.unknown]
};
function arrayShown(a) {
  const names = words(a.holds_names)
    .map(n => text(n))
    .filter(Boolean);
  const named = { array: asGiven(text(a.name, 'Drive array')), drives: listed(names, 'plain') };
  return names.length ? filled('{array} ({drives})', named) : filled('{array}', named);
}
// A drive array that lost a drive, and (while it rebuilds) how far the rebuild is.
function arrayLostIssues(a, shown, reason, add) {
  const named = { array: shown, progress: a.progress };
  add(
    'array-lost:' + a.id,
    a.status === 'rebuilding'
      ? filled('{array} has one copy fewer than usual', named)
      : filled('{array} has lost a drive', named),
    reason,
    'storage',
    'critical'
  );
  if (a.status === 'rebuilding') {
    add(
      'array-rebuild:' + a.id,
      numeric(a.progress)
        ? filled('{array} is rebuilding ({progress} % done)', named)
        : filled('{array} is rebuilding', named),
      'Keep your server on and every drive connected until it finishes.',
      'storage'
    );
  }
}
function arrayIssues(s, add) {
  for (const a of list(s.arrays)) {
    const shown = arrayShown(a),
      reason = text(a.reason, 'See Drive space and health on Server health.');
    if (a.status === 'degraded' || a.status === 'rebuilding') {
      arrayLostIssues(a, shown, reason, add);
    } else if (a.status === 'failing' || a.status === 'warning') {
      add(
        'array-errors:' + a.id,
        a.status === 'failing'
          ? filled('{array} has a failing drive', { array: shown })
          : filled('{array} reported a problem', { array: shown }),
        reason,
        'storage',
        severity(a.status === 'failing')
      );
    }
  }
}
/* The page's own alert for a drive that is not mounted as it should be, when the server
 * sent none, by its status: [title, what to do]. Each is said as what it is (driveState). */
const NEVER_FORMAT = 'Never format a drive to make this message go away.';
const DRIVE_AWAY_ALERTS = {
  wrong_drive: [
    '{name}: different drive detected',
    filled(
      'Another drive is connected in its place, or this one was reformatted or replaced. If you reformatted or replaced it on purpose, run setup again so NekoServer learns the new one: {command}. Otherwise connect the drive you chose at setup and restart your server.',
      { command: technical(SETUP_COMMAND) }
    )
  ],
  unavailable: [
    '{name} is not responding',
    'It is connected, but it did not answer when its space was checked. If this continues, check its cable and power, then restart your server. ' +
      NEVER_FORMAT
  ],
  missing: ['{name} is not connected', 'Check that the drive is plugged in and switched on. ' + NEVER_FORMAT]
};
function awayIssue(disk, name) {
  const [title, detail] = DRIVE_AWAY_ALERTS[disk.status] || DRIVE_AWAY_ALERTS.missing;
  return [filled(title, { name }), detail];
}
/* Said of a drive that is too hot (drive_health.rs HOT_ADVICE). */
const HOT_DRIVE =
  'The drive slows itself down to protect itself. Heat alone does not mean that it is failing. Check that your server’s fans turn and that air can reach the drive.';
function driveIssues(s, add) {
  arrayIssues(s, add);
  for (const disk of s.storage) {
    const name = text(disk.name, 'Drive'),
      smart = object(disk.smart);
    if (disk.status !== 'mounted') {
      add('mount:' + disk.id, ...awayIssue(disk, name), 'storage', 'critical');
    } else if (disk.read_only === true) {
      add(
        'mount:' + disk.id,
        filled('{drive} stopped taking new files', { drive: asGiven(name) }),
        filled(
          'Linux stopped writing to it after errors. The apps that save files there are stopped. To check the drive, run  {command}  and choose “{menu}”, then “{choice}”.',
          { command: technical(RECOVER_COMMAND), menu: MENU_DRIVES, choice: MENU_CHECK_DRIVE }
        ),
        'storage',
        'critical'
      );
    } else if (disk.waiting === true) {
      add(
        'mount:' + disk.id,
        filled('{drive} is waiting for your NAS', { drive: asGiven(name) }),
        'Your NAS does not answer. Check that it is switched on and connected to your network.',
        'storage',
        'warning'
      );
    } else if (count(disk.used_percent) >= 90) {
      add(
        'space:' + disk.id,
        filled('{drive} is filling up', { drive: asGiven(name) }),
        filled('{percent} used. Free some space before the next big copy.', { percent: pct(disk.used_percent) }),
        'storage'
      );
    }
    if (['fail', 'warning'].includes(smart.status)) {
      add(
        'smart:' + disk.id,
        filled(smart.status === 'fail' ? '{drive} is failing' : '{drive} may fail', { drive: asGiven(name) }),
        text(smart.reason, 'Its health check found a problem. Select View guide for what to do.'),
        'health',
        severity(smart.status === 'fail')
      );
    }
    if (smart.too_hot === true) {
      add(
        'heat:' + disk.id,
        filled('{drive} is too hot', { drive: asGiven(name) }),
        HOT_DRIVE,
        'drive_heat',
        'warning'
      );
    }
  }
}
const NOT_RUN_YET = 'Not run yet';
const NOT_ON_THIS_DRIVE = 'No backup on this drive yet';
/* The job's last completed backup is not on the drive in use now (collect.rs job_row
 * "earlier"): that drive was replaced, or its copies are gone. */
function backupElsewhere(job) {
  return !!job.earlier && typeof job.earlier === 'object';
}
/* How a job's last run ended. One that ran is "Completed": "Passed" is for a check or a
 * restore test, and a finished backup is neither. A monthly update put back as it was (the
 * apps work on their previous version) is "done in part", said as what happened. */
function jobLabel(job) {
  return firstOf(
    [
      [job.rolled_back === true, 'Update undone'],
      [job.status === 'pass', 'Completed'],
      [job.status === 'unknown' && backupElsewhere(job), NOT_ON_THIS_DRIVE],
      // No result to show: never run yet, or how the last run ended is not known.
      [job.status === 'unknown', numeric(job.last_success) ? LABELS.ambiguous : NOT_RUN_YET]
    ],
    LABELS[job.status]
  );
}
/* A job with no schedule of its own (the NekoServer upgrade runs when you choose it): the
 * server says so, and no schedule of it can be off or missing. */
function onDemand(job) {
  return job.scheduled === false;
}
/* A timer systemd was too busy to tell about is not known to be off (timer.known), and one
 * NekoServer stopped for a change to the drives starts again by itself (job.paused). */
function backupScheduleOff(job) {
  const timer = object(job.timer);
  if (job.paused === true) {
    return false;
  }
  return !onDemand(job) && timer.known !== false && (timer.installed || numeric(job.last_success)) && !timer.active;
}
function backupJobIssues(job, add) {
  const name = text(job.name, 'Backup'),
    unit = jobUnit(job);
  const scheduleOff = backupScheduleOff(job);
  // A backup out of date because its schedule is off is one problem: the schedule's alert
  // says it, with how old the last copy is; a failed run is a problem of its own.
  if (['fail', 'partial', 'stale'].includes(job.status) && !(scheduleOff && job.status === 'stale')) {
    add(
      'job:' + job.id,
      name + ' · ' + jobLabel(job),
      text(job.reason, 'Select View guide to see what happened in the last backup.'),
      guideFor('job:' + job.id),
      severity(job.status === 'fail' && job.usb_away !== true),
      unit
    );
  } // a backup that has not run yet is no problem: Home's "Getting started" says when it will
  if (scheduleOff) {
    add(
      'timer:' + job.id,
      name + ' schedule is off',
      'Its schedule is missing or stopped, so no new backups are made.' +
        (job.status === 'stale' && text(job.reason) ? ' ' + text(job.reason) : ''),
      'backup',
      'warning',
      unit
    );
  }
}
function backupIssues(s, add) {
  for (const job of s.backups) {
    if (job.status === 'disabled') {
      continue;
    } // its app is switched off: nothing to do
    if (job.blocked) {
      continue;
    } // waits for a missing drive: its alert says so
    backupJobIssues(job, add);
  }
}
/* A backup that is set up and has not run yet (nothing went wrong: its first run is still
 * to come). */
function firstRun(job) {
  return (
    object(job.timer).installed &&
    !numeric(job.last_success) &&
    job.status === 'unknown' &&
    !job.blocked &&
    !backupElsewhere(job) &&
    !COPIES_NOTHING.has(job.id)
  );
}
/* When the first of them is due, or null. */
function firstDue(jobs) {
  const due = jobs
    .map(j => object(j.timer).next_run_at)
    .filter(t => numeric(t) && t > 0)
    .sort((a, b) => a - b);
  return due.length ? due[0] : null;
}
/* The server check is still to do (never run, unfinished, or made for other settings);
 * a check that found a problem is an issue instead. */
const CHECK_TO_DO = new Set(['unknown', 'pending', 'outdated']);
/* What a new server still has to do, none of it a problem, so it is not counted as
 * "things that need a look": its first backups, and finishing the server check. Shown on
 * Home as "Getting started"; it goes away once they are done. */
function gettingStarted(s) {
  const parts = [],
    all = copyJobs(list(s?.backups)),
    jobs = all.filter(firstRun);
  if (jobs.length && noCopyYet(all)) {
    const due = firstDue(jobs);
    parts.push(
      due
        ? counted(
            jobs.length,
            { one: 'Your first backup is due {time}.', other: 'Your first backups start {time}.' },
            { time: localTime(due) }
          )
        : counted(jobs.length, {
            one: 'Your first backup runs on its schedule.',
            other: 'Your first backups run on their schedule.'
          })
    );
  }
  if (CHECK_TO_DO.has(s?.acceptance?.status ?? 'unknown')) {
    parts.push('Finish the server check in Help.');
  }
  return parts;
}
function otherIssues(s, add) {
  for (const check of s.integrity.filter(c => integrityBad(c))) {
    add(
      'integrity:' + check.id,
      filled('{copy} has damaged or missing files', { copy: asGiven(text(check.name, 'Backup copy')) }),
      counted(integrityBad(check), {
        one: '{count} file failed the check. Don’t delete any copy. Follow the repair guide.',
        other: '{count} files failed the check. Don’t delete any copy. Follow the repair guide.'
      }),
      'integrity',
      'critical'
    );
  }
  acceptanceIssue(s.acceptance, add);
  // The id of the server's own alert for it (collect.rs "media-stale"): one item, not
  // the server's and the page's both, for one overdue check.
  if (s.media?.status === 'stale') {
    add(
      'media-stale',
      'App health checks are out of date',
      s.media.reason || 'The last app health check is overdue.',
      'apps'
    );
  }
}
/* The server check: "stale" is a complete check over a day old, which still holds. Only
 * after a month is a recheck suggested (apps and settings change); anything not complete
 * still needs finishing. */
const ACCEPTANCE_RECHECK = 30 * 86400;
function acceptanceIssue(acceptance, add) {
  const status = acceptance?.status;
  if (status === 'complete') {
    return;
  }
  if (status === 'stale') {
    if (nowSeconds() - acceptance.generated_at > ACCEPTANCE_RECHECK) {
      add(
        'acceptance',
        'Time to recheck your server',
        filled('Your server check passed {time}. Run it again from time to time, because apps and settings change.', {
          time: ago(acceptance.generated_at)
        }),
        'acceptance'
      );
    }
    return;
  }
  if (CHECK_TO_DO.has(status ?? 'unknown')) {
    return; // still to do, not a problem: Home's "Getting started" says so
  }
  // Only a check that ran and failed is left here (collect.rs acceptance: "failed").
  add(
    'acceptance',
    'Your server check failed',
    'At least one test of the server check did not pass. Select View guide to see the checklist, then run the check again.',
    'acceptance'
  );
}
/* Everything to look at, most urgent first: the server's own alerts plus what this
 * page can see in the readings (never dismissing a server alert). */
function collectIssues(s) {
  const { rows, add } = issueCollector();
  for (const source of [alertIssues, appIssues, driveIssues, backupIssues, otherIssues]) {
    source(s, add);
  }
  const rank = issue => (issue.level === 'critical' ? 0 : 1);
  return rows.sort((a, b) => rank(a) - rank(b));
}

/* ---------- chrome: banner, connection, counts ---------- */
/* The server's readings could not be fetched, or the last ones are old: what the page
 * shows is out of date. */
function readingsOld() {
  return !!state.statusError || (!!state.status && statusStale());
}
/* The other feeds the open page has lost while the readings are current, in the order the
 * banner names them: [its error code, what the menu says meanwhile]. */
function lostFeeds() {
  return [
    [LIVE_ROUTES.has(state.route) && state.liveError, 'Live readings unavailable'],
    [state.route === 'processes' && state.processError, 'Process list unavailable'],
    [NEEDS_CONTROL.has(state.route) && state.controlError, 'Controls unavailable']
  ].filter(([code]) => code);
}
function problem() {
  if (state.statusError) {
    return state.statusError;
  }
  if (state.status && statusStale()) {
    return 'E12';
  }
  return lostFeeds()[0]?.[0] ?? null;
}
/* Pages whose work is done by the control service: while it can't be reached (E21), they
 * say so at the top, not only after a button is pressed or a PIN typed. */
const NEEDS_CONTROL = new Set(['cooling', 'restore', 'media', 'drives', 'cards', 'nest', 'updates', 'ask']);
function renderProblem(code, s) {
  $('problem').hidden = !code;
  if (!code) {
    return;
  }
  const [title, detail] = code === 'E21' && state.route === 'cooling' ? FAN_CONTROLS_AWAY : ERRORS[code];
  const since = s && code !== 'E10' ? ' ' + filled('Last updated {time}.', { time: ago(s.generated_at) }) : '';
  $('problem-title').textContent = title + '. ';
  $('problem-detail').textContent = detail + since;
  $('problem-link').textContent = filled('Help with {code}', { code: technical(code) });
}
/* How many alerts there are, said alike in the menu and on Home: [level, words], or null
 * with none. Urgent ones are named as urgent. */
function alertsCount(issues) {
  const all = issues.length,
    urgent = issues.filter(i => i.level === 'critical').length;
  return firstOf(
    [
      [!all, null],
      [!urgent, ['warning', counted(all, { one: '{count} alert', other: '{count} alerts' })]],
      [urgent === all, ['critical', counted(all, { one: '{count} urgent alert', other: '{count} urgent alerts' })]]
    ],
    [
      'critical',
      counted(urgent, { one: '{all} alerts, {count} urgent', other: '{all} alerts, {count} urgent' }, { all })
    ]
  );
}
const STATUS_OLD = 'Status out of date';
// A badge on a reading that is out of date: what it showed can no longer be vouched for.
const STATUS_UNAVAILABLE = 'Status unavailable';
const ALL_GOOD = 'All good';
const NO_ALERTS = 'No active alerts';
/* The server's overall state for the sidebar: [dot level, words]. Old readings first (they
 * can't vouch for anything), then the alerts, then a feed this page lost. */
function overall(code, s) {
  if (!s) {
    return ['unknown', code ? codeLine(code) : 'Connecting'];
  }
  const lost = lostFeeds()[0];
  return firstOf(
    [
      [readingsOld(), ['warning', STATUS_OLD]],
      [state.issues.length, alertsCount(state.issues)],
      [lost, ['warning', lost?.[1]]]
    ],
    ['pass', ALL_GOOD]
  );
}
function connection(code, s) {
  return firstOf(
    [
      [code, ['warning', filled('Error {code}', { code: technical(code) })]],
      [!s, ['unknown', 'Connecting']]
    ],
    ['pass', 'Connected']
  );
}
function renderCounts(s) {
  for (const n of document.querySelectorAll('[data-count=issues]')) {
    n.textContent = s ? state.issues.length : '—';
    if (n.classList.contains('tab-count')) {
      n.hidden = !state.issues.length;
    }
  }
  for (const n of document.querySelectorAll('[data-count=apps]')) {
    n.textContent = s ? serverApps(s).length : '—';
  }
}
function renderChrome() {
  const code = problem(),
    s = state.status;
  renderProblem(code, s);
  document.body.classList.toggle('stale', !!s && (statusStale() || !!state.statusError));
  document.body.classList.toggle('live-stale', !!state.live && !liveFresh());
  // Fan and light readings that could not be refreshed: dimmed, and nothing can be changed.
  document.body.classList.toggle('control-stale', !!state.control && !!state.controlError);
  const [level, words] = overall(code, s);
  setBadge('connection', ...connection(code, s));
  $('side-dot').className = 'dot ' + level;
  $('side-state').textContent = words;
  if (s) {
    $('version').textContent = 'NekoServer v' + s.version;
  }
  renderCounts(s);
  // Ask Neko is in the menu only on a server that has the assistant, Backup cards only
  // while they are switched on.
  $('nav-ask').hidden = !assistantSetUp(s);
  $('nav-cards').hidden = !cardsOn(s);
  $('nav-nest').hidden = !nestOn(s);
  $('footer-status').textContent = s ? lastUpdated(s) : 'Not updated yet';
}

/* ---------- home ---------- */
function lastUpdated(s) {
  return filled('Last updated {time}', { time: ago(s.generated_at) });
}
function heroStatus() {
  return firstOf(
    [
      [!state.status || readingsOld(), ['unknown', STATUS_OLD]],
      [state.issues.length, alertsCount(state.issues)]
    ],
    ['pass', state.status && gettingStarted(state.status).length ? 'Getting started' : ALL_GOOD]
  );
}
/* No backup has made a copy yet: a new server. Once one has, the others still to run are
 * no longer "first backups", and the tile does not say "First run". */
function noCopyYet(jobs) {
  return !jobs.some(j => numeric(j.last_success) || backupElsewhere(j));
}
/* The jobs that make copies and are in use: a backup you switched off, and the jobs that
 * copy nothing (the update night, the daily check, the upgrade), say nothing about
 * whether your copies are fine. Their problems are listed with the others. */
function copyJobs(jobs) {
  return jobs.filter(j => j.status !== 'disabled' && !COPIES_NOTHING.has(j.id));
}
/* Where each copy job stands, for the backups' summary: the first of these that holds of
 * it, else "incomplete" (no result that says how it went). */
const JOB_STANDINGS = [
  ['blocked', j => !!j.blocked],
  ['off', j => backupScheduleOff(j) && !['fail', 'partial', 'running'].includes(j.status)],
  ['failed', j => j.status === 'fail' && j.usb_away !== true],
  ['attention', j => ['fail', 'partial', 'stale'].includes(j.status)],
  ['running', j => j.status === 'running'],
  ['fine', j => j.status === 'pass'],
  ['elsewhere', j => j.status === 'unknown' && backupElsewhere(j)],
  ['first', firstRun]
];
function jobStanding(job) {
  return JOB_STANDINGS.find(([, holds]) => holds(job))?.[0] ?? 'incomplete';
}
/* The badge levels from the worst down: a summary of several troubles takes the worst. */
const WORST_FIRST = ['fail', 'warning', 'unknown', 'running'];
/* How the backups in use stand, said once for Home's Backups tile and the Backups page's
 * RECENT BACKUPS badge alike: [badge level, words]. Every trouble is said with its count,
 * none hidden behind another ("1 backup failed · 1 running"). `listed`: whether the
 * collector listed any copy job at all (in use or not): with none in use, it tells a
 * server with no backup set up from a status that says nothing about them. */
function backupsVerdict(all, listed) {
  const jobs = copyJobs(list(all));
  if (!jobs.length) {
    return (listed ?? copyJobListed(all))
      ? ['needs_setup', 'No backups set up']
      : ['unknown', 'Backup status unavailable'];
  }
  const troubles = backupTroubles(jobs);
  if (!troubles.length) {
    return quietBackups(jobs);
  }
  const level = WORST_FIRST.find(worst => troubles.some(([l]) => l === worst));
  return [level, joined(troubles.map(([, words]) => words))];
}
function copyJobListed(all) {
  return list(all).some(j => !COPIES_NOTHING.has(j.id));
}
/* What is wrong or at work among the copy jobs, in the order it is said: [[level, words]]. */
function backupTroubles(jobs) {
  const standing = jobs.map(jobStanding);
  const howMany = name => standing.filter(s => s === name).length;
  const failed = howMany('failed'),
    attention = failed + howMany('attention'),
    blocked = howMany('blocked'),
    elsewhere = howMany('elsewhere'),
    running = howMany('running');
  const off = jobs.filter((_, i) => standing[i] === 'off');
  const alone = attention + blocked + elsewhere + off.length + howMany('incomplete') === 0;
  return [
    [
      attention && attention === failed,
      'fail',
      counted(failed, { one: '{count} backup failed', other: '{count} backups failed' })
    ],
    [
      attention > failed,
      failed ? 'fail' : 'warning',
      counted(attention, { one: '{count} backup needs attention', other: '{count} backups need attention' })
    ],
    [
      blocked,
      'warning',
      counted(blocked, {
        one: '{count} backup can’t run: a drive is not connected',
        other: '{count} backups can’t run: a drive is not connected'
      })
    ],
    [
      elsewhere,
      'warning',
      counted(elsewhere, {
        one: '{count} backup is not on the drive in use yet',
        other: '{count} backups are not on the drive in use yet'
      })
    ],
    [off.length, 'warning', scheduleOffWords(off)],
    [
      running,
      'running',
      alone
        ? counted(running, { one: '{count} backup running', other: '{count} backups running' })
        : counted(running, { one: '{count} running', other: '{count} running' })
    ],
    [howMany('incomplete'), 'unknown', 'Backup status incomplete']
  ]
    .filter(([holds]) => holds)
    .map(([, level, words]) => [level, words]);
}
/* Backups whose schedule is off: the one by its name with its last good copy, or how many. */
function scheduleOffWords(off) {
  if (off.length !== 1) {
    return filled('Automatic backups are off for {count} backups', { count: off.length });
  }
  const [job] = off,
    named = { job: text(job.name, 'a backup'), when: ago(job.last_success) };
  return numeric(job.last_success)
    ? filled('Automatic backups are off for {job}. Last successful backup: {when}', named)
    : filled('Automatic backups are off for {job}', named);
}
/* Nothing wrong and nothing at work: every job worked, or some have still to run. */
function quietBackups(jobs) {
  const first = jobs.filter(firstRun);
  if (!first.length) {
    return ['pass', 'All recent backups worked'];
  }
  if (!noCopyYet(jobs)) {
    return [
      'pass',
      counted(first.length, {
        one: 'Recent backups worked · {count} not run yet',
        other: 'Recent backups worked · {count} not run yet'
      })
    ];
  }
  const due = firstDue(first);
  return [
    'unknown',
    due
      ? filled('First backup {time}', { time: localTime(due) })
      : counted(first.length, { one: 'First backup still to come', other: 'First backups still to come' })
  ];
}
function backupSummary(s) {
  return backupsVerdict(s.backups, s.backups_listed)[1];
}
/* What a drive's row says of it, alike on Home's Storage tile and on Server health:
 * [badge level, words]. Its status is the collector's (collect.rs storage): "mounted",
 * "wrong_drive" (another drive is mounted in its place), "unavailable" (mounted, but its
 * space check got no answer) or "missing"; a drive on a NAS that waits for the NAS is
 * "mounted" with `waiting`. */
function driveState(disk) {
  if (disk.status !== 'mounted') {
    return DRIVE_AWAY[disk.status] || DRIVE_AWAY.missing;
  }
  return firstOf(
    [
      [disk.read_only === true, ['fail', 'Not taking new files']],
      [disk.waiting === true, ['warning', 'Waiting for the NAS']]
    ],
    ['pass', 'Connected']
  );
}
const DRIVE_AWAY = {
  wrong_drive: ['fail', 'Different drive detected'],
  unavailable: ['fail', 'Drive not responding'],
  missing: ['fail', 'Not connected']
};
const FREE = '{size} free';
/* A drive's free space, or what keeps it from being known. A row from before drives had a
 * status is taken as it is. */
function freeSpace(disk) {
  const [level, words] = disk?.status ? driveState(disk) : ['pass'];
  if (level !== 'pass') {
    return words;
  }
  return disk && numeric(disk.total) && numeric(disk.used)
    ? filled(FREE, { size: bytes(disk.total - disk.used) })
    : '—';
}
/* Home's Storage tile: [the drive it is about, its free space]. The media drive, else the
 * first one listed: its own space, not the whole server's. */
function storageTile(s) {
  const disk = s.storage.find(d => d.id === 'media_hdd') || s.storage[0];
  return [text(disk?.name, 'Storage'), freeSpace(disk)];
}
/* "8 of 10 running", counting only the apps setup has set up. */
function appsSummary(s) {
  const apps = serverApps(s),
    running = apps.filter(a => APP_OK.has(appState(a))).length;
  const notSetUp = apps.filter(a => appState(a) === 'not_set_up').length;
  if (apps.length && notSetUp === apps.length) {
    return LABELS.not_set_up;
  }
  const named = { running, notSetUp };
  return notSetUp
    ? counted(
        apps.length - notSetUp,
        {
          one: '{running} of {count} running · {notSetUp} not set up',
          other: '{running} of {count} running · {notSetUp} not set up'
        },
        named
      )
    : counted(apps.length, { one: '{running} of {count} running', other: '{running} of {count} running' }, named);
}
function renderSummaries(s) {
  $('summary-apps').textContent = appsSummary(s);
  $('summary-backups').textContent = backupSummary(s);
  const [drive, free] = storageTile(s);
  $('summary-storage-label').textContent = drive;
  $('summary-storage').textContent = free;
  $('summary-uptime').textContent = duration(currentLive()?.cpu?.uptime_seconds ?? s.metrics.uptime_seconds);
}
/* Live readings when the page has them, else the collector's latest minute. */
function glanceProcessor(s) {
  const live = currentLive(),
    h = live ? state.history : [];
  const series = h.length > 1 ? h.map(r => r.cpu) : s.history.map(r => r.cpu);
  return stat(
    'CPU',
    pct(live?.cpu?.percent ?? s.metrics.cpu_percent),
    text(live?.cpu?.name ?? s.metrics.cpu_model, 'Waiting for a second reading'),
    spark(series, 100)
  );
}
function glanceMemory(s) {
  const live = object(currentLive()?.memory),
    m = s.metrics;
  const percent = live.percent ?? m.memory_percent,
    used = live.used ?? m.memory_used;
  const detail = numeric(used)
    ? filled('{used} of {total}', { used: bytes(used), total: bytes(live.total ?? m.memory_total) })
    : 'Waiting for a reading';
  return stat('Memory', pct(percent), detail, meter(percent, percent >= 90 ? 'hot' : ''));
}
/* Why a card has no live reading to show. */
function liveMissing() {
  return state.liveError ? codeLine(state.liveError) : 'Waiting for live data';
}
function processorTemperature(s) {
  const temps = list(currentLive()?.sensors)
    .filter(x => x.kind === 'temperature' && sensorGroup(x) === 'cpu')
    .map(x => x.value);
  return temps.length ? Math.max(...temps) : s.metrics.temperature;
}
function glanceTemperature(s) {
  const t = processorTemperature(s);
  if (!numeric(t)) {
    // "None found" only once the server has reported its sensors; until then it is not known.
    return stat('CPU temperature', '—', currentLive() ? 'No CPU temperature sensor found' : liveMissing());
  }
  return stat(
    'CPU temperature',
    degrees(t),
    t >= 85 ? 'Running hot. Check the fans on Sensors.' : 'Hottest CPU sensor',
    meter(t, heat(t))
  );
}
function glanceNetwork() {
  const h = state.history,
    last = h.at(-1);
  if (!last || !liveFresh()) {
    return stat('Network', '—', liveMissing(), spark([], 0, 'alt'));
  }
  return stat(
    'Network',
    '↓ ' + rate(last.receive),
    filled('↑ {rate} sent', { rate: rate(last.send) }),
    spark(
      h.map(r => r.receive),
      0,
      'alt'
    )
  );
}
function renderHome() {
  const s = state.status;
  if (!s) {
    return;
  }
  // The words over it name the alerts and count them. Only when the readings are old as
  // well is there something left to say.
  $('overall').hidden = !(state.issues.length && readingsOld());
  setBadge('overall', ...heroStatus());
  $('updated').textContent = lastUpdated(s);
  renderSummaries(s);
  put('glance', [glanceProcessor(s), glanceMemory(s), glanceTemperature(s), glanceNetwork()]);
}

/* ---------- the cat ---------- */
/* Neko shows the server's state, which the words beside it say; it never decides it.
 * The order (DASHBOARD.md, "The cat"): a real problem, then readings that are not
 * current, then a job at work, then a job that has just finished, then all well. */
const CELEBRATE_MS = 3200; // the happy cat's own length: shown once per finished job
const lastGood = new Map(); // each job's last good copy, as the page last saw it
let lastLooked = null; // the reading (its time) the page last compared them in
let finished = null; // the job that has just finished, for CELEBRATE_MS
let finishedTimer;
function runningJobs(s) {
  return list(s?.backups).filter(j => j.status === 'running');
}
function jobName(job) {
  return text(job?.name, text(job?.id, 'A backup'));
}
/* The jobs in the readings that are not backups: their finishing is no copy to celebrate. */
const NOT_BACKUPS = new Set([
  'maintenance',
  'updates',
  'update_check',
  'upgrade',
  'system_updates',
  'system_updates_monthly'
]);
/* Those of them that make no copy at all (the monthly run makes its snapshot). */
const COPIES_NOTHING = new Set(['updates', 'update_check', 'upgrade', 'system_updates', 'system_updates_monthly']);
/* A backup whose last good copy moved on since the page last looked, or that has its first
 * one; never on the page's first look (opening the page does not celebrate an old copy),
 * never twice for the same copy. */
function newlyFinished(s) {
  let fresh = null;
  for (const job of list(s?.backups)) {
    if (NOT_BACKUPS.has(job.id)) {
      continue;
    }
    const now = numeric(job.last_success) ? job.last_success : null;
    if (lastGood.has(job.id) && now !== null && job.status !== 'running') {
      const before = lastGood.get(job.id);
      if (before === null || now > before) {
        fresh = job;
      }
    }
    lastGood.set(job.id, now);
  }
  return fresh;
}
function companionMood(s, issues, stale, done) {
  return firstOf(
    [
      [!s, 'curious'],
      [issues.length, 'afraid'],
      [stale, 'curious'],
      [runningJobs(s).length, 'playful'],
      [done, 'happy']
    ],
    'resting'
  );
}
function hot(s) {
  const t = processorTemperature(s),
    memory = currentLive()?.memory?.percent ?? s.metrics?.memory_percent;
  return (numeric(t) && t >= 85) || (numeric(memory) && memory >= 90);
}
/* Each page's own cat (DASHBOARD.md, "The cat"): one that suits the page while all is well,
 * replaced by what the page's own information says when something is wrong. A backup that
 * needs a look scares the backup cat, not the apps or the drives. On readings that are not
 * current, a cat with no problem of its own looks for news instead of looking content.
 * `now` holds the rest the page knows: a job just finished, an app search, old readings,
 * and the readings that could not be fetched (fans and lights, processes). */
/* Each page's own cat, by its route (the cat placement package of 5 November): a
 * page's identity, not a verdict on it, so a reading that can't be fetched (fan control
 * away: E21) keeps the breeze cat, and its own message says what is wrong. Updates and
 * Help reuse grooming and curious. A panel shown on two pages (Your apps, What needs your
 * attention) shows its cat on its own page; on Home only the issues list's, and only
 * when there is something on it (renderCats). */
const PAGE_CATS = {
  home: 'happy',
  ask: 'listening',
  apps: 'curious',
  backups: 'sleeping',
  hardware: 'resting',
  sensors: 'listening',
  cooling: 'breezy',
  processes: 'playful',
  health: 'grooming',
  updates: 'grooming',
  attention: 'happy',
  help: 'curious'
};
/* The cat each page shows. Two follow what happens: Needs attention is worried only
 * beside real issues (calm when empty, curious before the first reading), and Backups
 * plays while a job runs, is happy once one has finished, and is worried when one needs
 * a look. */
function panelMoods(s, issues, now = {}) {
  const moods = { ...PAGE_CATS };
  moods.attention = firstOf(
    [
      [!s, 'curious'],
      [issues.length > 0, 'afraid']
    ],
    'happy'
  );
  if (s) {
    const bad = list(s.backups).some(j => ['fail', 'partial', 'stale'].includes(j.status));
    moods.backups = firstOf(
      [
        [bad, 'afraid'],
        [!now.stale && runningJobs(s).length, 'playful'],
        [!now.stale && now.done, 'happy']
      ],
      'sleeping'
    );
  }
  return moods;
}
/* Alerts that Server health's two other panels are about: a service, and a health check. */
const STARTUP_ISSUE = /^startup:/;
const CHECK_ISSUE = /^(media-stale|media-failure|heartbeat:delivery|notifications:delivery)$/;
/* The panels with something wrong in them, which are outlined (data-alert): each page's own
 * panel by its cat (data-cat), and Server health's others by name (data-alert-for). */
function panelAlerts(s, issues) {
  if (!s) {
    return {};
  }
  const warm = hot(s),
    about = kind => issues.some(i => kind.test(i.id));
  return {
    attention: issues.length > 0,
    home: warm,
    apps: serverApps(s).some(a => !APP_OK.has(appState(a)) && appState(a) !== 'not_set_up'),
    backups: list(s.backups).some(j => ['fail', 'partial', 'stale'].includes(j.status)),
    hardware: warm,
    sensors: warm,
    drives: about(STORAGE_ISSUE),
    startup: about(STARTUP_ISSUE),
    health: about(CHECK_ISSUE)
  };
}
/* The words beside the cat: [state, title, text, action, where it leads]. The state is said
 * only where the title does not say it already (''). They are the same in every look: only
 * the cat look's greeting (index.html, hero-greeting) and its picture are its own. */
const VIEW_BACKUPS = 'View backups';
function companionWords(mood, s, issues) {
  if (!s) {
    return ['', ERRORS.E10[0], 'This usually takes up to a minute after your server starts.', 'Open Help', '#help'];
  }
  const start = mood === 'resting' ? gettingStarted(s) : [];
  if (start.length) {
    // A new server with nothing wrong: what is still to come, said as information. Only
    // the server check left: Help has its checklist.
    const checkOnly = start.length === 1 && CHECK_TO_DO.has(s.acceptance?.status ?? 'unknown');
    const [action, where] = checkOnly ? ['Open Help', '#help'] : [VIEW_BACKUPS, '#backups'];
    return ['Getting started', 'Setup complete', start.join(' '), action, where];
  }
  return COMPANION[mood](s, issues);
}
/* Each mood's words, from the readings and the alerts. */
const COMPANION = {
  afraid: (s, issues) => {
    // The most urgent alert by its own title; the rest counted.
    const top = issues.find(i => i.level === 'critical') || issues[0];
    return [
      top?.level === 'critical' ? 'Urgent' : 'Alert',
      text(top?.title, alertsCount(issues)?.[1]),
      issues.length > 1
        ? counted(issues.length - 1, { one: '{count} more alert', other: '{count} more alerts' })
        : shortText(text(top?.detail)),
      'View alerts',
      '#attention'
    ];
  },
  curious: s => [
    '',
    ERRORS.E12[0],
    filled('Last updated {time}. Your server’s status may have changed since then.', { time: ago(s.generated_at) }),
    'Open Help',
    '#help-errors'
  ],
  playful: s => {
    const jobs = runningJobs(s);
    return [
      '',
      jobs.length === 1
        ? filled('{task} in progress', { task: asGiven(jobName(jobs[0])) })
        : counted(jobs.length, { one: '{count} task in progress', other: '{count} tasks in progress' }),
      counted(jobs.length, {
        one: 'Backups shows how far it has got and how it ends.',
        other: 'Backups shows how far they have got and how they end.'
      }),
      VIEW_BACKUPS,
      '#backups'
    ];
  },
  happy: () => [
    '',
    filled('{task} finished', { task: asGiven(jobName(finished)) }),
    'Its newest backup is from just now.',
    VIEW_BACKUPS,
    '#backups'
  ],
  resting: () => ['', NO_ALERTS, '', 'View server health', '#health']
};
/* Still pictures instead of animations: the setting, or the device's "reduce motion". */
function stillCats() {
  const motion = readStore('motion', 'system');
  return motion === 'off' || (motion !== 'on' && matchMedia('(prefers-reduced-motion: reduce)').matches);
}
/* The file for a cat: every cat moves (the small ones from a small animation), unless
 * still pictures are asked for. */
function catFile(mood, small) {
  if (stillCats()) {
    return 'cat-' + mood + '.png';
  }
  return 'cat-' + mood + (small ? '-small.webp' : '.webp');
}
/* The picture changes only when the mood does: setting it again would restart it. An
 * animation that can't be fetched tries the same cat's other size, then its still (offline:
 * only the stills are saved); never another cat. */
function showCat(img, mood, small) {
  if (professional()) {
    return; // no cat in this theme: its pictures are not fetched either
  }
  const file = catFile(mood, small);
  if (img.dataset.catRequest === file) {
    return; // compared with what was asked for, not a stand-in shown meanwhile
  }
  img.dataset.catRequest = file;
  const tries = [...new Set([file, 'cat-' + mood + '.webp', 'cat-' + mood + '.png'])];
  const order = stillCats() ? ['cat-' + mood + '.png'] : tries;
  let at = 0;
  img.onerror = () => {
    at++;
    if (at >= order.length) {
      img.onerror = null;
      return;
    }
    img.setAttribute('src', order[at]);
  };
  img.setAttribute('src', order[0]);
  // A new mood fades in, only when motion is welcome (never the same mood again).
  if (!stillCats() && typeof img.animate === 'function') {
    img.animate([{ opacity: 0 }, { opacity: 1 }], { duration: 300, easing: 'ease-out' });
  }
}
function noteFinished(s) {
  if (!s || s.generated_at === lastLooked) {
    return;
  }
  const first = lastLooked === null;
  lastLooked = s.generated_at;
  const fresh = newlyFinished(s);
  if (fresh && !first) {
    finished = fresh;
    clearTimeout(finishedTimer);
    finishedTimer = null; // started once the happy picture shows (celebrate)
  }
}
/* The celebration's 3.2 s count from when the happy picture has arrived (on a slow link it
 * would otherwise be over before it shows), and at most 10 s after the job finished. Then
 * the cat shows the server's state again, whatever it is by then. */
function celebrate(img) {
  if (!finished || finishedTimer) {
    return;
  }
  const over = () => {
    finished = null;
    finishedTimer = null;
    renderCats();
  };
  const start = () => {
    clearTimeout(finishedTimer);
    finishedTimer = setTimeout(over, CELEBRATE_MS);
  };
  finishedTimer = setTimeout(over, 10000);
  if (img.complete && img.naturalWidth) {
    start();
  } else {
    img.addEventListener('load', start, { once: true });
  }
}
/* A page's cat: its box, made the first time, at the left of the panel's heading
 * (index.html names the cat, data-cat on the heading). */
function panelCat(head) {
  const made = head.querySelector(':scope > .cat-box img');
  if (made) {
    return made;
  }
  const box = el('figure', 'cat-box panel-cat'),
    img = el('img');
  box.setAttribute('aria-hidden', 'true');
  // A roomier stage for the pounce and its yarn; the curious cats sit at the left (CSS).
  img.width = img.height = head.dataset.cat === 'processes' ? 168 : 128;
  img.alt = '';
  box.append(img);
  head.append(box);
  return img;
}
function renderCats() {
  const s = state.status,
    issues = state.issues,
    stale = !!s && (statusStale() || !!state.statusError);
  const mood = companionMood(s, issues, stale, !!finished);
  const hero = $('hero');
  hero.dataset.mood = mood;
  hero.dataset.level = mood === 'afraid' && issues.some(i => i.level === 'critical') ? 'critical' : '';
  // Before the first reading: the still, not a big animation fetched only to be replaced.
  showCat($('hero-cat'), mood, !s);
  if (mood === 'happy') {
    celebrate($('hero-cat'));
  }
  const [label, title, words, action, where] = companionWords(mood, s, issues);
  $('hero-greeting').hidden = professional();
  $('hero-state').textContent = label;
  $('hero-state').hidden = !label;
  $('hero-title').textContent = title;
  $('hero-text').textContent = words;
  $('hero-text').hidden = !words;
  $('hero-action').textContent = action;
  $('hero-action').setAttribute('href', where);
  const moods = panelMoods(s, issues, { done: !!finished, stale });
  const alerts = panelAlerts(s, issues);
  for (const panel of document.querySelectorAll('[data-alert-for]')) {
    panel.toggleAttribute('data-alert', !!alerts[panel.dataset.alertFor]);
  }
  for (const head of document.querySelectorAll('[data-cat]')) {
    const key = head.dataset.cat;
    // This page's own cat only; on Home also the issues list's, while it lists some. A
    // cat on a page not shown is not loaded (each visit would fetch them all).
    const own = key === state.route || (state.route === 'home' && key === 'attention' && issues.length > 0);
    const shown = own && !head.closest('[data-page]')?.hidden;
    head.classList.toggle('with-cat', shown);
    head.closest('.panel')?.toggleAttribute('data-alert', shown && !!alerts[key]);
    const made = head.querySelector(':scope > .cat-box');
    if (made) {
      made.hidden = !shown;
    }
    if (shown) {
      showCat(panelCat(head), moods[key], key !== 'processes');
    }
  }
}

/* ---------- apps ---------- */
function appAddress(id) {
  const spec = appSpec(id);
  if (!spec) {
    return null;
  }
  if (id === 'youtube') {
    return 'https://www.youtube.com/';
  }
  if (id === 'steam') {
    return LOCAL ? 'steam://open/bigpicture' : null;
  }
  if (LOCAL) {
    return spec.port ? 'http://127.0.0.1:' + spec.port + '/' : null;
  }
  const tailnet = /^(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+ts\.net$/i.test(location.hostname);
  // Only an app the Tailscale gateway publishes: another one's address leads nowhere.
  if (tailnet && spec.tailnet && words(state.status?.remote_apps).includes(id)) {
    return 'https://' + location.hostname + ':' + spec.tailnet + '/';
  }
  return null; // a phone's "localhost" is the phone itself: never guess an address
}
/* The cards that are not the server's apps: YouTube, and Steam Big Picture only where the
 * TV step set it up (collect.rs tv; older readings don't say, so it stays). */
function extraApps(s) {
  return [{ id: 'youtube' }, ...(LOCAL && s?.tv?.set_up !== false ? [{ id: 'steam' }] : [])];
}
function shownApps(s, onHome) {
  const extras = extraApps(s);
  const filter = onHome ? 'all' : state.appFilter;
  const query = onHome ? '' : $('app-search').value.trim().toLowerCase();
  const wanted = a => {
    const spec = appSpec(a.id, a);
    const inFilter = filter === 'all' || (filter === 'favorites' && favorites.has(a.id)) || filter === spec.category;
    return inFilter && (spec.name + ' ' + spec.description + ' ' + a.id).toLowerCase().includes(query);
  };
  const order = Object.keys(CATALOG);
  const shown = [...serverApps(s), ...extras]
    .filter(wanted)
    .sort(
      (a, b) => Number(favorites.has(b.id)) - Number(favorites.has(a.id)) || order.indexOf(a.id) - order.indexOf(b.id)
    );
  return onHome ? shown.filter(a => CATALOG[a.id].category === 'everyday').slice(0, 6) : shown;
}
function favoriteButton(id, name) {
  const on = favorites.has(id);
  const star = button(
    on ? '★' : '☆',
    () => {
      if (favorites.has(id)) {
        favorites.delete(id);
      } else {
        favorites.add(id);
      }
      if (!saveStore('favorites', [...favorites])) {
        toast(
          'Your favourites are kept until you close this page. This browser doesn’t let the dashboard save settings.'
        );
      }
      render();
    },
    'favorite'
  );
  keyed(star, 'favorite-' + id);
  star.setAttribute('aria-pressed', String(on));
  star.setAttribute(
    'aria-label',
    filled(on ? 'Remove {app} from favourites' : 'Add {app} to favourites', { app: asGiven(name) })
  );
  return star;
}
function openControl(app, spec) {
  const address = appAddress(app.id);
  if (address) {
    const a = el('a', 'open-link', 'Open ↗');
    a.href = address;
    a.target = '_blank';
    a.rel = 'noopener noreferrer';
    a.setAttribute('aria-label', filled('Open {app}', { app: asGiven(spec.name) }));
    return keyed(a, 'open-' + app.id);
  }
  // Server apps and Steam explain how to reach them; YouTube always has an address.
  return keyed(
    button('How to open', () => showGuide('remote'), 'text-button'),
    'open-' + app.id
  );
}
function appCard(app, old) {
  const spec = appSpec(app.id, app),
    card = el('article', 'app-card'),
    top = el('div', 'app-top'),
    bottom = el('div', 'app-bottom');
  card.dataset.category = spec.category;
  // An app setup has not set up yet has nothing to open or restart.
  const notSetUp = appState(app) === 'not_set_up',
    controls = !spec.shortcut && !notSetUp;
  const corner = el('span', 'app-corner');
  corner.append(...(controls ? [menuButton(spec.name, () => appMenu(app))] : []), favoriteButton(app.id, spec.name));
  top.append(el('span', 'app-icon', spec.icon), corner);
  card.append(top, el('div', 'app-name', spec.name), el('div', 'app-description', spec.description));
  if (numeric(app.cpu_percent) || numeric(app.memory_used)) {
    card.append(el('div', 'app-usage', pct(app.cpu_percent) + ' CPU · ' + bytes(app.memory_used)));
  }
  const action = spec.shortcut ? null : actionFor('app:' + app.id);
  if (!spec.shortcut) {
    const st = appState(app);
    bottom.append(
      firstOf(
        [
          [action?.state === 'running', badge('restarting', 'Restarting…')],
          [old, badge('unknown', STATUS_UNAVAILABLE)]
        ],
        badge(st, appStateLabel(st))
      )
    );
  }
  if (!notSetUp) {
    bottom.append(openControl(app, spec));
  }
  card.append(bottom);
  if (action && action.state !== 'running') {
    card.append(actionNote(action));
  }
  if (controls) {
    card.addEventListener('contextmenu', e => {
      e.preventDefault();
      openMenu(appMenu(app), e);
    });
  }
  return card;
}
/* Why no app card is shown. With Favourites on, "No favourites yet" only when none of the
 * cards is a favourite; a search that matches none of them says so instead. */
function noAppsMessage(s) {
  const favouritesOnly = state.appFilter === 'favorites';
  const query = $('app-search').value.trim();
  const anyFavourite = () => [...serverApps(s), ...extraApps(s)].some(a => favorites.has(a.id));
  const named = { query: asGiven(query) };
  return firstOf(
    [
      [!s, 'Your apps appear once your server sends its status.'],
      [favouritesOnly && query && anyFavourite(), filled('No favourites match “{query}”.', named)],
      [favouritesOnly, 'No favourites yet. Select ☆ next to an app to add it.'],
      [query, filled('No apps match “{query}”.', named)]
    ],
    'No apps in this group.'
  );
}
/* Streaming in Jellyfin with no TMDB key: setup asks for it only at a terminal, so an
 * upgrade from here or on the update night cannot ask. Pasted here, it goes to the
 * server once (the control service keeps it for the service that gives it to P2P Stream,
 * which removes it); the field is cleared once the key is taken and it is never shown again. */
function streamingKeyCard(s) {
  if (!s?.streaming_key_needed || state.streamingKeyGiven === s.generated_at) return null;
  const card = el('div', 'card streaming-key'),
    form = el('form', 'update-actions'),
    input = el('input');
  Object.assign(input, { type: 'password', autocomplete: 'off', spellcheck: false, maxLength: 1200, required: true });
  input.setAttribute('aria-label', 'TMDB API key');
  const label = el('label', 'field', 'TMDB API key');
  label.append(input);
  const save = el('button', 'button small', 'Save this key');
  save.type = 'submit';
  form.append(label, save);
  form.addEventListener('submit', e => {
    e.preventDefault();
    const key = input.value.trim();
    withPin(() =>
      appAction('app-streaming-key', { key }, 'Saving the key for streaming in Jellyfin…', () => {
        input.value = '';
        state.streamingKeyGiven = s.generated_at;
        render();
      })
    );
  });
  card.append(
    el('strong', '', 'Streaming in Jellyfin needs a TMDB key'),
    el(
      'p',
      '',
      "To stream films and shows that aren't on your server, Jellyfin looks them up on TMDB. The key is free. Make an account at themoviedb.org, open Settings, then API, and copy the API Key."
    )
  );
  // Why the key pasted last was not taken (p2p_stream.py says it).
  if (text(s.streaming_key_why)) card.append(longText('', text(s.streaming_key_why)));
  card.append(form);
  return card;
}
/* Downloads through a VPN (DOWNLOAD-VPN.md): qBittorrent's whole traffic and Prowlarr's
 * searches go through the person's VPN provider, with a kill switch. The card says whether
 * it is up and the address it shows outside, switches it on or off and takes a new VPN
 * file; the server checks the file and keeps it where only the system can read it. */
const VPN_FILE_MAX = 32 * 1024; // shared.json "download_vpn" "max_file_bytes"
const VPN_STREAMING = filled(
  'Streaming in Jellyfin (the P2P Stream plugin) has its own torrent engine and does not use this VPN. What it streams still comes from your home address. To stop that, switch streaming off. In Jellyfin, open Dashboard, Plugins, P2P Stream and choose Disable. Then set {setting} under {section} in {file}, so setup leaves it off.',
  { setting: technical(STREAMING_OFF), section: technical(ONBOARDING_KEY), file: technical(MY_CONFIG) }
);
const VPN_FILES = { wireguard: 'VPN file: WireGuard.', openvpn: 'VPN file: OpenVPN.' };
const VPN_FREE_PLANS =
  'Free VPN plans usually forbid torrent downloads like these, and they are slow. Use a paid plan that allows them.';
/* The VPN's state: [badge class, badge word, sentence, the state's fixed name]. */
function vpnState(v) {
  const address = text(v.address);
  return firstOf(
    [
      [
        v.state === 'unknown',
        ['unknown', 'Unknown', 'NekoServer can’t tell while the apps drive is not connected.', 'unknown']
      ],
      [v.changing, ['running', 'Changing', 'Setting up qBittorrent again. This takes a minute.', 'changing']],
      [
        v.not_applied && v.wanted,
        [
          'warning',
          'Not switched on yet',
          "You switched the VPN on, but it is not in use yet. qBittorrent is stopped, still downloads from your home address or still uses your previous VPN file. Or Prowlarr's searches do not use the VPN yet. The message below says why. Fix that, then select Retry.",
          'not_on_yet'
        ]
      ],
      [
        v.not_applied,
        [
          'warning',
          'Not switched off yet',
          'You switched the VPN off, but qBittorrent still runs through it, or Prowlarr still sends its searches through it. The message below says why. Fix that, then select Retry.',
          'not_off_yet'
        ]
      ],
      [
        v.state === 'up',
        [
          'healthy',
          'Connected',
          address
            ? filled('To the outside world, your downloads come from {address}, not your home address.', {
                address: technical(address)
              })
            : 'Downloads come from the VPN, not your home address.',
          'connected'
        ]
      ],
      [v.state === 'starting', ['running', 'Connecting', 'The VPN is connecting.', 'connecting']],
      [
        v.state === 'no_answer',
        ['unknown', 'Unknown', 'Docker did not answer just now. NekoServer checks the VPN again shortly.', 'no_answer']
      ],
      [
        v.state === 'down',
        [
          'critical',
          'Not connected',
          'The VPN is on but not connected. Downloads are stopped until it connects, so nothing goes out from your home address.',
          'down'
        ]
      ],
      [
        v.wanted && !v.file,
        ['warning', 'No VPN file', 'The VPN is switched on, but no VPN file is saved yet. Add one below.', 'no_file']
      ]
    ],
    ['neutral', 'Off', 'qBittorrent downloads from your home address.', 'off']
  );
}
function vpnCard(s) {
  const v = object(s?.download_vpn);
  if (!s?.download_vpn) return null;
  const card = el('div', 'card download-vpn'),
    [level, word, said, id] = vpnState(v);
  card.append(el('strong', '', 'Downloads through a VPN'), marked(badge(level, word), 'vpn:' + id), el('p', '', said));
  if (text(v.message)) card.append(longText('', text(v.message)));
  card.append(el('p', 'muted', sentences(VPN_FILES[v.file] || 'No VPN file saved yet.', VPN_FREE_PLANS)));
  if (v.streaming) card.append(el('p', 'muted', VPN_STREAMING));
  if (v.state === 'unknown') return card;
  const on = v.wanted === true,
    actions = el('div', 'update-actions');
  if (on || v.file) {
    actions.append(
      keyed(
        button(on ? 'Switch VPN off' : 'Switch VPN on', () =>
          withPin(() =>
            appAction(
              'download-vpn',
              { switch: on ? 'off' : 'on' },
              on ? 'Switching the download VPN off…' : 'Switching the download VPN on…'
            )
          )
        ),
        'vpn-switch'
      )
    );
  }
  // A change that did not take effect is set up again as it is switched.
  if (v.not_applied) {
    actions.append(
      keyed(
        button('Retry', () =>
          withPin(() => appAction('download-vpn', { switch: on ? 'on' : 'off' }, 'Setting the download VPN up again…'))
        ),
        'vpn-again'
      )
    );
  }
  card.append(actions, vpnFileForm(on));
  return card;
}
/* A new VPN file (and the login an OpenVPN file may ask for): sent once, then cleared. */
function vpnFileForm(on) {
  const form = el('form', 'update-actions'),
    file = el('input'),
    user = el('input'),
    password = el('input');
  Object.assign(file, { type: 'file', accept: '.conf,.ovpn' });
  Object.assign(user, { type: 'text', autocomplete: 'off', spellcheck: false, maxLength: 256 });
  Object.assign(password, { type: 'password', autocomplete: 'off', maxLength: 256 });
  const field = (label, input) => {
    const l = el('label', 'field', label);
    l.append(input);
    return l;
  };
  const send = keyed(
    el('button', 'button small', on ? 'Use this file' : 'Use this file and switch VPN on'),
    'vpn-file'
  );
  send.type = 'submit';
  form.append(
    field('VPN file from your provider (.conf or .ovpn)', file),
    field('Username (only if the OpenVPN file asks for one)', user),
    field('Password', password),
    send
  );
  form.addEventListener('submit', async e => {
    e.preventDefault();
    const chosen = file.files?.[0];
    if (!chosen) {
      toast('Choose the file you downloaded from your VPN provider first.');
      return;
    }
    if (chosen.size > VPN_FILE_MAX) {
      toast(
        "This file is too big to be a VPN file. A VPN file is under 32 KB. On your VPN provider's site, download a WireGuard file (.conf) or an OpenVPN file (.ovpn) for one server. Then add that file here."
      );
      return;
    }
    const body = { file: await chosen.text(), switch: 'on' };
    if (user.value || password.value) Object.assign(body, { user: user.value, password: password.value });
    password.value = '';
    withPin(() => appAction('download-vpn', body, 'Checking the VPN file…'));
  });
  return form;
}
function renderApps() {
  const s = state.status,
    old = statusStale();
  const shown = s ? shownApps(s, state.route === 'home') : [];
  const key = state.route === 'home' ? null : streamingKeyCard(s);
  const vpn = state.route === 'home' ? null : vpnCard(s);
  put('apps', [
    ...(key ? [key] : []),
    ...(vpn ? [vpn] : []),
    ...(shown.length ? shown.map(app => appCard(app, old)) : [empty(noAppsMessage(s))])
  ]);
  // Only apps that are set up have the restart menu, so the hint is given only then.
  const menu = shown.some(app => !CATALOG[app.id]?.shortcut && appState(app) !== 'not_set_up');
  $('app-access-note').textContent = sentences(
    LOCAL
      ? 'Apps open on this server. Favourites and settings are saved in this browser.'
      : 'Everyday apps open through Tailscale. Management apps open on your server itself.',
    menu ? APP_MENU_HOW : ''
  );
}

/* ---------- attention ---------- */
/* The page and card an alert is about, where its buttons are: [route, card id, words]. */
function issuePlace(id) {
  const [kind, what, which = ''] = id.split(':');
  if (kind === 'restoring') {
    return ['broken', 'broken-restoring', 'See what is still missing'];
  }
  if (id === 'backups:old-kept') {
    return ['backups', 'old-backups', 'Open the Backups page'];
  }
  if (id === 'backups:not-on-drive') {
    return ['backups', '', 'Open the Backups page'];
  }
  if (kind === 'mount' && lostDrive(what)) {
    return ['broken', 'broken-' + what, LOST_DRIVE_BUTTON];
  }
  if (kind !== 'nest') {
    return null;
  }
  const cards = {
    kit: 'nest-kit-' + which,
    backup: 'nest-backups-' + which,
    dated: 'nest-restore-' + which,
    check: 'nest-slot-' + which,
    future: 'nest-slot-' + which,
    late: 'nest-slot-' + which
  };
  return ['nest', cards[what] ?? '', 'Open the Family Nest page'];
}
/* A card to bring into view once its page is shown and drawn (an alert's Open button),
 * with the page it is on: { route, card }. */
let scrollTarget = null;
function showPlace([route, card]) {
  scrollTarget = card ? { route, card } : null;
  location.hash = '#' + route;
  scrollToTarget();
}
/* Brings the card into view once, when it is drawn on the page shown. A card of a page
 * visited before is still there while that page is hidden: it has no box on the screen
 * then, so the target waits for the page to be shown (route, render). */
function scrollToTarget() {
  const card = scrollTarget && $(scrollTarget.card);
  if (card?.scrollIntoView && card.getClientRects().length) {
    scrollTarget = null;
    card.scrollIntoView({ behavior: 'smooth', block: 'start' });
  }
}
/* Another page chosen before the card could be shown: it is not scrolled to later. */
function keepTargetOf(route) {
  if (scrollTarget && scrollTarget.route !== route) {
    scrollTarget = null;
  }
}
function issueRow(issue) {
  const row = el('article', 'issue ' + issue.level),
    body = el('div', 'issue-body'),
    actions = el('div', 'issue-actions');
  const place = issuePlace(text(issue.id));
  if (place) {
    actions.append(
      keyed(
        button(place[2], () => showPlace(place)),
        'open-' + issue.id
      )
    );
  }
  if (issue.id === OWNER_CHOICE) {
    actions.append(keyed(button('Choose who can see it', showOwners), 'open-' + issue.id));
  }
  actions.append(
    keyed(
      button('View guide', () => showGuide(issue.guide, issue.unit)),
      'issue-' + issue.id
    )
  );
  if (assistantSetUp()) {
    actions.append(
      keyed(
        button('Ask Neko about this', () => askAbout(issue)),
        'ask-' + issue.id
      )
    );
  }
  body.append(el('h3', '', issue.title), longText('', issue.detail), actions);
  row.append(
    el('span', 'issue-icon', issue.level === 'critical' ? '!' : '◇'),
    body,
    badge(issue.level, issue.level === 'critical' ? 'Urgent' : 'Warning')
  );
  return row;
}
/* The Alerts page with none: said of now, or of the last status when that is old. */
function noAlerts() {
  const calm = el('div', 'calm');
  calm.append(
    ...(readingsOld()
      ? [el('div', '', filled('There were no alerts {time}.', { time: ago(state.status.generated_at) }))]
      : [el('span', '', '✓'), el('div', '', NO_ALERTS)])
  );
  return calm;
}
function renderAttention() {
  if (!state.status) {
    $('attention-panel').hidden = state.route === 'home';
    put('attention-list', [empty('Waiting for your server’s status.')]);
    return;
  }
  const all = state.issues,
    onHome = state.route === 'home',
    shown = onHome ? all.slice(0, 3) : all;
  $('attention-count').textContent = alertsCount(all)?.[1] ?? '';
  // On Home the status above says that there are none, or that it is too old to tell.
  $('attention-panel').hidden = onHome && !all.length;
  if (!shown.length) {
    put('attention-list', [noAlerts()]);
    return;
  }
  put('attention-list', shown.map(issueRow));
  if (onHome && all.length > 3) {
    const more = el(
      'a',
      'text-link',
      counted(all.length - 3, { one: 'View {count} more alert →', other: 'View {count} more alerts →' })
    );
    more.href = '#attention';
    $('attention-list').append(more);
  }
}

/* ---------- Ask Neko ---------- */
/* The AI assistant (ASSISTANT.md), shown only when setup set it up. Asking needs the PIN
 * (it uses the server's processor); the answer comes from the server, which takes every
 * password and key out of what the model sees. The chat is kept in this page only:
 * reloading or closing it clears it. A repair Neko suggests is one from a short list,
 * checked by the server, and runs only when Run this fix is pressed. */
const ASK = { log: [], busy: false, pending: null, item: null };
const ASK_TIME = 200000; // longer than the server lets an answer take (assist.rs LIMITS: 3 minutes)
const ASK_POLL = 1000; // how often the page asks for the answer so far
function assistantSetUp(s = state.status) {
  return object(s?.assistant).set_up === true;
}
/* The question an attention item asks, and the item as the server knows it: the page
 * names the server's backup alerts job:<id>, the server backup:<id>. */
function askItem(issue) {
  const item = issue.id.startsWith('job:') ? 'backup:' + issue.id.slice(4) : issue.id;
  return {
    item,
    question: filled('What does “{alert}” mean, and what should I do?', { alert: asGiven(text(issue.title)) })
  };
}
function askAbout(issue) {
  ASK.pending = askItem(issue);
  location.hash = '#ask';
}
function gigabytes(limit) {
  return text(limit).replace(/^(\d+)g$/, '$1 GB');
}
const ASK_NO_PIN =
  'Ask Neko needs a PIN, and this server has none yet. To choose one, run setup again in a terminal on the server.';
/* No PIN on this server (removed after setup): asking can never be allowed. */
function askNeedsPin(control = state.control) {
  return control?.access?.pin_set === false;
}
function askIntro(s = state.status, control = state.control) {
  const a = object(s?.assistant);
  if (!s) {
    // The first readings are not in yet (a server just started): whether the assistant is
    // set up is not known, so no claim either way.
    return 'Waiting for your server’s status…';
  }
  if (!assistantSetUp(s)) {
    return 'The AI assistant is not set up on your server. Setup offers it when your server has enough room for it.';
  }
  if (askNeedsPin(control)) {
    return ASK_NO_PIN;
  }
  const cpus = Number(text(a.cpus, '1')) || 1;
  return counted(
    cpus,
    {
      one: 'Neko uses {model}. It can use up to {memory} of memory and {count} processor core. Your other apps get priority.',
      other:
        'Neko uses {model}. It can use up to {memory} of memory and {count} processor cores. Your other apps get priority.'
    },
    { model: technical(text(a.model, '?')), memory: gigabytes(a.memory) }
  );
}
function renderAsk() {
  $('ask-model').textContent = askIntro();
  if (ASK.pending) {
    $('ask-input').value = ASK.pending.question;
    ASK.item = ASK.pending.item;
    ASK.pending = null;
  }
  watchJobs();
  renderAskLog();
  $('ask-send').disabled = ASK.busy || !assistantSetUp() || askNeedsPin();
}
function renderAskLog() {
  put(
    'ask-log',
    ASK.log.length
      ? ASK.log.map(askEntry)
      : [
          empty(
            'Ask about anything the dashboard shows: a backup that failed, an app that stopped, what a reading means.'
          )
        ]
  );
}
/* Small models write Markdown, and the page shows text as it is: so the marks come out
 * (bold stars, code ticks, the # of a heading, a line of stars alone) and a list item
 * gets a dot, so "**running too slow**" never shows with its stars. */
function plainWords(words) {
  return words
    .replace(/\*\*|`/g, '')
    .replace(/^[ \t]*#{1,6}[ \t]+/gm, '')
    .replace(/^[ \t]*[*_]+[ \t]*$/gm, '')
    .replace(/^([ \t]*)[*-][ \t]+/gm, '$1• ')
    .replace(/\n{3,}/g, '\n\n')
    .trim();
}
/* The answer as shown: without its ACTION line (a repair card shows it) and without its
 * bug report (shown in a box of its own). */
/* The markers Ask Neko's model is told to write (runtime/src/assist.rs, its instructions,
 * which reads ACTION: itself too). A protocol between the model, the server and this page:
 * never reworded or translated. */
const ASK_BUG_REPORT = 'BUG REPORT:';
const ASK_ACTION = 'ACTION:';
function shownAnswer(answer) {
  const at = answer.indexOf(ASK_BUG_REPORT);
  return plainWords(
    (at < 0 ? answer : answer.slice(0, at))
      .split('\n')
      .filter(line => !line.replace(/^[\s*_`]+/, '').startsWith(ASK_ACTION))
      .join('\n')
  );
}
function bugReport(entry) {
  const at = entry.answer.indexOf(ASK_BUG_REPORT);
  // An answer that was cut off has no whole report to copy.
  if (at < 0 || entry.error) {
    return null;
  }
  return [
    'NekoServer ' + text(state.status?.version, '?'),
    'Question (known passwords and keys removed): ' + entry.question,
    entry.excerpt ? 'What the server showed (known passwords and keys removed):\n' + entry.excerpt : '',
    'Neko’s report:\n' + plainWords(entry.answer.slice(at + ASK_BUG_REPORT.length).replace(/^[\s*_:]+/, ''))
  ]
    .filter(Boolean)
    .join('\n\n');
}
function askEntry(entry) {
  const box = el('article', 'ask-entry');
  box.append(el('p', 'ask-question', entry.question));
  if (entry.cut) {
    box.append(el('p', 'hint', entry.cut));
  }
  const said = shownAnswer(entry.answer);
  if (said || (!entry.error && ASK.busy && entry === ASK.log.at(-1))) {
    box.append(longText('ask-answer', said || 'Thinking…'));
  }
  if (entry.error) {
    if (said) {
      // What came before it stopped stays, marked: it is not the whole answer.
      box.append(el('p', 'hint', 'The answer stops here. It was cut off before the end.'));
    }
    box.append(el('p', 'ask-error', entry.error));
  }
  if (entry.repair) {
    box.append(repairCard(entry));
  }
  const report = bugReport(entry);
  if (report) {
    box.append(bugBox(report));
  }
  return box;
}
function repairCard(entry) {
  const r = entry.repair,
    card = el('div', 'ask-repair');
  if (r.state === 'refused') {
    card.append(el('p', '', filled('Neko suggested a fix that can’t run from here. {why}', { why: r.message })));
    return card;
  }
  card.append(el('strong', '', 'Neko suggests a fix'), el('p', '', r.does));
  if (r.warning) {
    card.append(el('p', 'ask-warning', r.warning));
  }
  if (r.note) {
    card.append(el('p', 'ask-warning', r.note));
  }
  if (r.state === 'offered') {
    card.append(
      keyed(
        button('Run this fix', () => approveRepair(entry), 'button small'),
        'ask-run-fix'
      ),
      button('Don’t run this fix', () => {
        r.state = 'declined';
        renderAskLog();
      })
    );
  } else {
    card.append(el('p', 'hint', r.state === 'declined' ? 'You chose not to run this fix.' : r.message || 'Running…'));
  }
  return card;
}
/* What the server takes out of a report is what it knows to be a secret (the saved
 * logins, anything shaped like a key, a password named as one): it cannot know every
 * word a person typed, so the person is asked to read the report first. */
const REPORT_CARE = 'Known passwords and keys are removed. Read it before you share it.';
function bugBox(report) {
  const box = el('div', 'ask-bug'),
    area = el('textarea');
  area.readOnly = true;
  area.rows = 8;
  area.value = report;
  box.append(
    el('strong', '', 'A bug report to share'),
    el(
      'p',
      'hint',
      'This looks like a problem in NekoServer itself. The dashboard doesn’t send this report anywhere. Copy it to report the problem yourself.'
    ),
    el('p', 'hint', REPORT_CARE),
    area,
    keyed(
      button('Copy report', () => copyReport(area)),
      'ask-copy-report'
    ),
    el(
      'p',
      'hint',
      'Whoever helps you may need to know more about your server. The Help page makes a report for them, with versions, drives, apps and logs.'
    ),
    keyed(
      button('Open the Help page', () => showPlace(['help', 'help-report'])),
      'ask-full-report'
    )
  );
  return box;
}
/* Ask Neko's requests are app actions: like Restart app, they need the PIN on every
 * device, the server too (the control service wants a PIN session for each). */
function askUnlock(
  then,
  why = 'Asking Neko uses your server’s processor, so it needs your PIN on every device, including the server.'
) {
  if (askNeedsPin()) {
    toast(ASK_NO_PIN);
    return;
  }
  unlockDialog(then, 'ASK NEKO', why);
}
/* Neko reads at most the first question_chars characters of a question (the server's
 * number, in the status): a longer one is said, not cut without a word (so the box has
 * no maxlength, which would cut a pasted question silently). Empty when the question fits. */
function askTooLong(question, s = state.status) {
  const limit = Number(object(s?.assistant).question_chars),
    length = [...question].length;
  // No number from the server (NaN) counts as no limit, as a zero or a negative one does.
  if (Number.isNaN(limit) || limit <= 0 || length <= limit) {
    return '';
  }
  return filled(
    'Your question is {length} characters long. Neko reads only the first {limit}. Shorten it so nothing important is left out.',
    { length, limit }
  );
}
/* Ask pressed with nothing but spaces in the box: said, rather than doing nothing. */
const ASK_EMPTY = 'Type a question first.';
function askNote() {
  $('ask-note').textContent = askTooLong($('ask-input').value.trim());
}
/* Ask pressed: the question in the box, about the attention item chosen (if any). */
function sendQuestion() {
  const question = $('ask-input').value.trim();
  if (ASK.busy) {
    return;
  }
  if (!question) {
    $('ask-note').textContent = ASK_EMPTY;
    return;
  }
  const item = ASK.item;
  ASK.item = null;
  void askNeko(question, item);
}
/* The last question of this chat that Neko answered whole, and its answer, sent with the
 * next question so a follow-up ("And how do I do that?") is understood. The answer is cut
 * to what fits in a request the web service takes (serve.rs MAX_BODY, 4096 bytes) with the
 * new question. */
const ASK_BODY = 4096;
const EARLIER_CHARS = 2500; // what the server keeps of it (assist.rs EARLIER_ANSWER_CHARS)
/* The last item of `items` that passes `test`, or null. A plain loop from the end, because
 * Array findLast is missing in browsers Ask Neko otherwise works in (Chrome 93-96,
 * Firefox 98-103), where using it would make every question fail before it is sent. */
function lastMatching(items, test) {
  for (let i = items.length - 1; i >= 0; i--) {
    if (test(items[i])) {
      return items[i];
    }
  }
  return null;
}
function earlierExchange(asked) {
  const last = lastMatching(ASK.log, e => text(e.answer).trim() && !e.error);
  if (!last) {
    return null;
  }
  // Cut by characters, never inside one (half an emoji is not JSON the server reads).
  let answer = Array.from(text(last.answer).trim()).slice(0, EARLIER_CHARS);
  const before = () => ({ question: text(last.question), answer: answer.join('') });
  while (
    answer.length &&
    new TextEncoder().encode(JSON.stringify({ ...asked, before: before() })).length > ASK_BODY - 256
  ) {
    answer = answer.slice(0, Math.floor(answer.length * 0.8));
  }
  return answer.length && text(last.question) ? before() : null;
}
async function askNeko(question, item) {
  if (!signedIn()) {
    askUnlock(() => askNeko(question, item));
    return;
  }
  // Emptied only now that it is sent, so a question is not lost when the PIN dialog is
  // closed (for example while the PIN is locked out after wrong tries).
  if ($('ask-input').value.trim() === question) {
    $('ask-input').value = '';
    $('ask-note').textContent = '';
  }
  // Said with the question in the history too: the box (and its note) is emptied now.
  const entry = { question, answer: '', cut: askTooLong(question) ? 'Neko read only the start of this question.' : '' };
  const asked = item ? { question, item } : { question };
  const before = earlierExchange(asked);
  ASK.log.push(entry);
  ASK.busy = true;
  renderAsk();
  try {
    const started = await postControl('ask', before ? { ...asked, before } : asked);
    if (started.error === 'E43') {
      // The PIN session ran out meanwhile: ask for the PIN, then the same question again.
      ASK.log.pop();
      askUnlock(() => askNeko(question, item));
      return;
    }
    if (!started.ok) {
      entry.error = controlMessage(started);
      return;
    }
    entry.excerpt = text(started.excerpt);
    // From here on the question is the server's copy, with passwords and keys taken out:
    // what the history shows and what a bug report quotes.
    entry.question = text(started.question, '(your question)');
    renderAskLog();
    await followAnswer(entry, text(started.id));
  } finally {
    ASK.busy = false;
    renderAsk();
  }
}
/* The answer so far, asked for about once a second until it is done or has failed: the
 * server writes it in the background and keeps no connection open for it. When this page
 * stops asking (it was closed), the server gives the answer up and the model stops. */
async function followAnswer(entry, id) {
  const until = Date.now() + ASK_TIME;
  while (Date.now() < until) {
    await new Promise(resolve => setTimeout(resolve, ASK_POLL));
    let now;
    try {
      now = object(await getJson('/api/ask/' + encodeURIComponent(id), 8000, tokenHeader()));
    } catch {
      entry.error = 'Neko can’t answer right now: your server can’t be reached. Check your connection, then ask again.';
      return;
    }
    askProgress(entry, now);
    if (now.done === true || typeof now.failed === 'string') {
      return;
    }
  }
  entry.error = 'Neko took too long to answer, so the question was stopped.';
}
function askProgress(entry, now) {
  entry.answer = text(now.text);
  if (typeof now.failed === 'string') {
    entry.error = now.failed;
  }
  if (now.done === true && typeof now.repair === 'string') {
    void offerRepair(entry, now.repair);
  }
  renderAskLog();
}
async function offerRepair(entry, id) {
  const answer = await postControl('assist-check', { action: id });
  entry.repair = answer.ok
    ? { id, does: text(answer.does), warning: text(answer.warning), sig: text(answer.sig), state: 'offered' }
    : { id, state: 'refused', message: controlMessage(answer) };
  renderAskLog();
}
async function approveRepair(entry) {
  const r = entry.repair;
  r.state = 'running';
  renderAskLog();
  // The version the card named goes back with the approval: only that one is installed.
  const answer = await postControl('assist-run', { action: r.id, sig: r.sig });
  if (answer.error === 'E43') {
    r.state = 'offered';
    askUnlock(() => approveRepair(entry), 'Running a fix needs your PIN on every device, including the server.');
    return;
  }
  if (answer.changed === true) {
    // A newer version arrived since the card was shown: the card is made again for it.
    await offerRepair(entry, r.id);
    if (entry.repair.state === 'offered') {
      entry.repair.note = controlMessage(answer);
    }
    renderAskLog();
    return;
  }
  if (!answer.ok) {
    r.state = 'failed';
  } else {
    r.state = answer.job ? 'watching' : 'done';
  }
  r.message = answer.ok ? text(answer.message, 'Done.') : controlMessage(answer);
  if (answer.job) {
    r.job = text(answer.job);
    r.since = nowSeconds() - 5;
  }
  renderAskLog();
}
/* A backup Neko started: its result once it has ended (from the readings). */
function watchJobs() {
  for (const entry of ASK.log) {
    const r = entry.repair;
    if (r?.state !== 'watching') {
      continue;
    }
    const row = values(state.status?.backups).find(j => j.id === r.job);
    if (row && numeric(row.last_attempt) && row.last_attempt >= r.since && row.status !== 'running') {
      r.state = 'done';
      const named = { backup: asGiven(text(row.name, 'The backup')), why: text(row.reason, LABELS[row.status] || '') };
      r.message =
        row.status === 'pass'
          ? filled('{backup} finished and worked.', named)
          : filled('{backup} finished with a problem: {why}', named);
    }
  }
}

/* ---------- backups ---------- */
function protectionItem(label, [st, title], detail) {
  const box = el('div', 'protection-item');
  box.append(el('small', '', label), badge(st, title), el('p', '', detail));
  return box;
}
function recentCopies(all, listed) {
  return backupsVerdict(all, listed);
}
/* A checksum result counts only with a believable date, and only while it is recent.
 * Only the monthly full check reads every copy (the hourly and weekly copies compare
 * size and dates), so "matches" rests on its date (full_at), never on a quick run's.
 * 35 days: one monthly run plus a few days. A USB drive is checked in the monthly run
 * only when it is plugged in then. */
const INTEGRITY_MAX_AGE = 35 * 86400;
function checkDated(check) {
  return numeric(check.full_at) && check.full_at > 0 && check.full_at <= nowSeconds() + 60;
}
function checkOverdue(check) {
  return nowSeconds() - check.full_at > INTEGRITY_MAX_AGE;
}
/* Where one copy's file check stands: the first of these that holds of it, else "passed".
 * The File check tile and each copy's own row both go by it, so they cannot disagree. */
const FILE_CHECK_STANDINGS = [
  ['damaged', check => integrityBad(check) > 0],
  ['blocked', check => !!check.blocked],
  ['undated', check => !checkDated(check)],
  ['overdue', checkOverdue],
  ['unverified', check => count(check.unverified) > 0]
];
function fileCheckStanding(check) {
  return FILE_CHECK_STANDINGS.find(([, holds]) => holds(check))?.[0] ?? 'passed';
}
/* The File check tile when not one copy passed, by the first trouble found: a copy that
 * cannot be read first. */
const NO_COPY_PASSED = {
  blocked: () => ['warning', 'Connect the drive to check its files'],
  undated: () => ['unknown', LABELS.unknown],
  overdue: () => ['stale', 'File check overdue'],
  unverified: checks => {
    const left = checks.reduce((n, c) => n + count(c.unverified), 0);
    return [
      'unknown',
      counted(left, { one: '{count} file still needs checking', other: '{count} files still need checking' })
    ];
  }
};
/* How the copies' file checks stand together: [badge level, words]. Damaged files are said
 * first; a copy that passed never speaks for one that did not. */
function filesIntact(checks) {
  if (!checks.length) {
    return ['unknown', LABELS.unknown];
  }
  const standings = checks.map(fileCheckStanding),
    passed = standings.filter(standing => standing === 'passed').length;
  if (standings.includes('damaged')) {
    const damaged = checks.reduce((n, c) => n + integrityBad(c), 0);
    return [
      'fail',
      counted(damaged, { one: '{count} file failed the check', other: '{count} files failed the check' })
    ];
  }
  if (passed === checks.length) {
    return ['pass', 'All checked files match'];
  }
  const [level, words] = NO_COPY_PASSED[Object.keys(NO_COPY_PASSED).find(s => standings.includes(s))](checks);
  return [
    level,
    passed
      ? counted(
          checks.length,
          { one: '{passed} of {count} copy passed', other: '{passed} of {count} copies passed' },
          { passed }
        )
      : words
  ];
}
/* Each backup row names the witnessed restore tests of what it holds (collect.rs
 * restore_tests): photos, Nextcloud files, music, app state, host settings. */
const RESTORE_NAMES = {
  independent_restore: 'photos',
  cloud_restore: 'Nextcloud files',
  music_restore: 'music',
  app_restore: 'app settings and databases',
  host_restore: 'server settings',
  // Not a backup row's: asked for whenever a nest is paired, each nest counted by its own
  // last restore (collect.rs nest_restore_said; nestRestoreWords names them).
  nest_restore: 'Family Nest'
};
/* How a restore test is tried and how it is recorded: a restore done with the recovery
 * menu counts only once a person records it, until then the page says "Not tested yet". */
const RESTORE_HOW = filled(
  ' To test one: on the server, open the recovery menu with {command}, restore a file into a new folder, and open it. Then record the result: in the NekoServer folder, run {mark} and confirm only the tests you did. RECOVERY.md has the steps.',
  { command: technical(RECOVER_COMMAND), mark: technical(ACCEPTANCE_COMMAND + ' --manual') }
);
/* A restore from a nest counts by itself once the software completes it: nothing to record. */
const NEST_RESTORE_HOW =
  ' For Family Nest, restore a folder with the Restore card on the Family Nest page, and look at what came back. It counts as soon as the restore completes.';
/* With more than one nest, which of them a restore was tried from (collect.rs nest_backup
 * `restore`): from how many it worked, and the names the Family Nest page shows for the
 * nests where it did not work or was not tested yet. With one nest the other words say it all. */
function nestRestoreWords(s) {
  const nests = list(object(s.nest).backups);
  if (nests.length < 2) {
    return '';
  }
  const names = found => listed(found.map(n => (text(n.from) ? asGiven(n.from) : 'the family nest')));
  const failed = nests.filter(n => n.restore === 'not_working'),
    untested = nests.filter(n => !['seen', 'not_working'].includes(n.restore));
  return (
    ' ' +
    filled('Family Nest: restoring worked from {worked} of {total} nests.', {
      worked: nests.length - failed.length - untested.length,
      total: nests.length
    }) +
    (failed.length ? ' ' + filled('Restoring failed from {nests}.', { nests: names(failed) }) : '') +
    (untested.length ? ' ' + filled('Restoring was not tested yet from {nests}.', { nests: names(untested) }) : '')
  );
}
/* Every restore test passed: the ones a person confirmed, and Family Nest's, which the
 * software records by itself when a restore completes (no person said they opened the
 * files), counted for each nest. */
function restoresWorked(s, tested) {
  const confirmed = tested.filter(id => id !== 'nest_restore').map(id => RESTORE_NAMES[id]),
    nests = list(object(s.nest).backups).length;
  const nest = firstOf(
    [
      [!tested.includes('nest_restore'), ''],
      [nests < 2, 'Latest Family Nest restore completed.']
    ],
    filled('Latest Family Nest restore completed from each of the {count} nests.', { count: nests })
  );
  const person = confirmed.length ? filled('Confirmed by you: {tests}.', { tests: listed(confirmed, 'plain') }) : '';
  return [person, nest].filter(Boolean).join(' ');
}
/* Restore confidence for the backups this server actually makes: each kind of data
 * needs its own witnessed restore test, and "Yes" only once every one has passed. Each
 * test's answer is the collector's (collect.rs restore_said, setup's finishing page's own
 * rule over that page's answer and the acceptance checklist's): "seen" is tested,
 * "not_working" failed, "later" or nothing not yet. */
function restoreTried(s) {
  const needed = [
    ...new Set(
      s.backups
        .filter(j => j.status !== 'disabled')
        .flatMap(j => values(j.restore))
        .filter(id => id in RESTORE_NAMES)
    ),
    // Any nest paired: its backups are only proven by a restore from it.
    ...(list(object(s.nest).backups).length ? ['nest_restore'] : [])
  ];
  if (!needed.length) {
    return {
      result: ['unknown', 'Nothing to test'],
      words: 'No backup that can be tested this way is set up yet.',
      tests: { tested: [], failed: [], untested: [] }
    };
  }
  const said = s.restore_said && typeof s.restore_said === 'object' ? s.restore_said : {};
  const tested = needed.filter(id => said[id] === 'seen'),
    failed = needed.filter(id => said[id] === 'not_working'),
    untested = needed.filter(id => !['seen', 'not_working'].includes(said[id]));
  // Which tests are in which state, by their ids (what the words below name).
  const tests = { tested, failed, untested };
  const names = ids => listed(ids.map(id => RESTORE_NAMES[id]));
  const others = [...failed, ...untested].filter(id => id !== 'nest_restore');
  const nestLeft = [...failed, ...untested].includes('nest_restore');
  const how =
    (nestLeft ? nestRestoreWords(s) : '') + (others.length ? RESTORE_HOW : '') + (nestLeft ? NEST_RESTORE_HOW : '');
  const passedWords = tested.length ? ' ' + filled('Passed: {tests}.', { tests: names(tested) }) : '';
  const untestedWords = untested.length ? filled('Not tested yet: {tests}.', { tests: names(untested) }) : '';
  if (failed.length) {
    return {
      result: ['fail', 'Failed'],
      words:
        filled(
          'A restore test failed: {tests}. Find out why before you rely on those backups (the recovery guide helps), then test again.',
          { tests: names(failed) }
        ) +
        passedWords +
        (untestedWords ? ' ' + untestedWords : '') +
        how,
      tests
    };
  }
  if (!untested.length) {
    return { result: ['pass', 'Passed'], words: restoresWorked(s, tested), tests };
  }
  if (!tested.length) {
    return { result: ['needs_setup', 'Not tested yet'], words: untestedWords + how, tests };
  }
  return {
    result: [
      'warning',
      counted(
        needed.length,
        { one: '{passed} of {count} test passed', other: '{passed} of {count} tests passed' },
        {
          passed: tested.length
        }
      )
    ],
    words: filled('Passed: {tests}.', { tests: names(tested) }) + ' ' + untestedWords + how,
    tests
  };
}
/* A status that is out of date: never shown as current, its last known result said apart with its age. */
const BADGE_UNAVAILABLE = ['unknown', STATUS_UNAVAILABLE];
function lastKnown(s, [, result], detail) {
  return (
    filled('Last checked {when}. Last known result: {result}.', { when: ago(s.generated_at), result }) + ' ' + detail
  );
}
function renderProtection(s, fresh) {
  const restore = restoreTried(s),
    latest = recentCopies(s.backups, s.backups_listed),
    files = filesIntact(s.integrity);
  const latestWords = 'Whether the last run of each scheduled backup completed. Each backup has its own card below.',
    filesWords =
      'Once a month, NekoServer reads every backed-up file and checks that it still matches what was saved (SHA-256 checksums).';
  put('protection', [
    protectionItem(
      'Latest backup',
      fresh ? latest : BADGE_UNAVAILABLE,
      fresh ? latestWords : lastKnown(s, latest, latestWords)
    ),
    protectionItem(
      'File check',
      fresh ? files : BADGE_UNAVAILABLE,
      fresh ? filesWords : lastKnown(s, files, filesWords)
    ),
    protectionItem(
      'Restore test',
      fresh ? restore.result : BADGE_UNAVAILABLE,
      fresh ? restore.words : lastKnown(s, restore.result, restore.words)
    )
  ]);
}
function backupBadge(job, fresh) {
  if (!fresh) {
    return badge(...BADGE_UNAVAILABLE);
  }
  // Only a job that has never run says so: a first upgrade running or failed shows that.
  const notSetUp =
    job.status === 'unknown' && job.timer?.known !== false && !job.timer?.installed && !numeric(job.last_success);
  if (job.status === 'disabled') {
    return badge('disabled', 'Off');
  }
  // Waiting for a drive that is not connected (blockedNext says when it runs again).
  if (job.blocked) {
    return badge('warning', 'Drive not connected');
  }
  // The weekly copy found the USB drive away (collect.rs usb_was_away): its alert is a
  // warning saying so, and the card agrees instead of an urgent "Failed".
  if (job.usb_away === true) {
    return badge('warning', 'USB backup drive not connected');
  }
  return badge(job.status, notSetUp ? 'Not set up' : jobLabel(job));
}
/* A time in this device's own time zone (the household's), e.g. "Sun 1 Nov, 05:00". */
function localTime(at) {
  return new Date(at * 1000).toLocaleString([], {
    weekday: 'short',
    day: 'numeric',
    month: 'short',
    hour: '2-digit',
    minute: '2-digit'
  });
}
function nextRun(timer) {
  return firstOf(
    [
      [
        numeric(timer.next_run_at) && timer.next_run_at > 0,
        filled('Next run: {when}', { when: localTime(timer.next_run_at) })
      ],
      [timer.next_run, filled('Next run: {when}', { when: text(timer.next_run) })],
      [timer.known === false, 'Next run: not known right now'],
      [timer.installed, 'No next run scheduled']
    ],
    'Not scheduled'
  );
}
/* When a job that waits for a missing drive comes back: one you start yourself (the
 * upgrade) never "runs again" by itself. */
function blockedNext(job) {
  return onDemand(job)
    ? 'You can start it once the drive is connected again.'
    : 'It runs once the drive is connected again.';
}
/* What the weekly USB copy brings back when the server's own drives are both lost (the
 * app settings too, encrypted like the password list). */
const USB_COMES_BACK =
  'If you lose both the apps drive and the media drive, the USB backup drive brings back the photos and Nextcloud files it copies. ' +
  'It also brings back the list of app passwords and the newest app settings. Those two open with your backup password.';
/* The USB copy is as old as its last good run: said on its card, so nobody unplugs the drive
 * believing it holds this week's photos. */
const USB_NOT_YET = 'Photos and files added since the last good backup are not on the USB backup drive yet.';
/* Lines under a backup's card saying what it holds, where that is not plain from its name. */
function backupHolds(job) {
  return job?.id === 'external' ? [USB_NOT_YET, USB_COMES_BACK] : [];
}
function backupCard(job, fresh) {
  const card = el('article', 'card'),
    timer = object(job.timer);
  card.append(
    cardHeading(text(job.name, 'Backup'), backupBadge(job, fresh)),
    el('p', '', lastCompleted(job)),
    el('p', '', job.blocked ? blockedNext(job) : nextRun(timer))
  );
  card.append(...backupHolds(job).map(line => el('p', '', line)));
  if (job.blocked) {
    card.append(el('p', 'reason', text(job.blocked)));
  }
  if (timer.installed && backupScheduleOff(job) && job.status !== 'disabled') {
    card.append(el('p', 'reason', 'The schedule is off, so this does not run by itself.'));
  }
  if (job.reason) {
    card.append(longText('reason', text(job.reason)));
  }
  if (job.id === 'cards') {
    // The set itself: which card is in, what is on the cards and what waits for one.
    for (const line of cardsSummary(cardSet())) {
      card.append(el('p', '', line));
    }
    const row = el('div', 'update-actions');
    row.append(
      keyed(button('Write to the card now', writeNow, 'button small'), 'backup-cards-write'),
      keyed(
        button('Open Backup cards', () => (location.hash = '#cards'), 'button small secondary'),
        'backup-cards-page'
      )
    );
    card.append(row);
  }
  card.append(
    keyed(
      button('Help & logs', () => showGuide('backup', jobUnit(job)), 'text-button'),
      'backup-' + job.id
    )
  );
  return card;
}
/* The last completed backup, when it is not on the drive in use now. */
function lastElsewhere(earlier) {
  const { at, replaced } = earlier;
  if (!numeric(at) || at <= 0) {
    return 'No backup on this drive has completed yet.';
  }
  return filled(
    replaced === true
      ? 'The last completed backup was {when}, on a drive that is no longer in use.'
      : 'The last completed backup was {when}, but it is not on this drive.',
    { when: ago(at) }
  );
}
/* When this job last completed: a backup, or a run of a task that is none (the monthly check, the updates). */
function lastCompleted(job) {
  if (backupElsewhere(job)) {
    return lastElsewhere(job.earlier);
  }
  const when = { when: ago(job.last_success) },
    run = NOT_BACKUPS.has(job.id);
  if (!numeric(job.last_success) || job.last_success <= 0) {
    return run ? 'No run has completed yet.' : 'No backup has completed yet.';
  }
  return run ? filled('Last completed run: {when}', when) : filled('Last completed backup: {when}', when);
}
/* When to have the USB drive plugged in for its full check: the monthly check runs early
 * on the 1st (02:30 unless chosen otherwise). The time is named, because "the night of the
 * 1st" reads as the evening of the 1st, after the check has run. */
function usbCheckWhen(check, monthlyAt) {
  if (!String(check.id).startsWith('usb_')) {
    return '';
  }
  return numeric(monthlyAt) && monthlyAt > 0
    ? filled(
        'The USB backup drive is checked only if it is connected when the monthly check runs. The next one is on {when}.',
        { when: localTime(monthlyAt) }
      )
    : 'The USB backup drive is checked only if it is connected when the monthly check runs, early on the 1st of each month.';
}
/* The next run of the monthly check, from its timer on the Backups page. */
function monthlyNext(s) {
  const job = list(s.backups).find(j => j.id === 'maintenance');
  return job ? object(job.timer).next_run_at : null;
}
/* What a copy's row says of its file check, by where it stands (fileCheckStanding). */
const FILE_CHECK_RESULTS = {
  damaged: check => ({
    state: 'fail',
    label: LABELS.fail,
    words: counted(integrityBad(check), {
      one: '{count} file is damaged or missing. The repair guide says what to do.',
      other: '{count} files are damaged or missing. The repair guide says what to do.'
    })
  }),
  blocked: check => ({ state: 'warning', label: 'Drive not connected', words: text(check.blocked) }),
  undated: (check, when) => ({
    state: 'unknown',
    label: LABELS.unknown,
    words: sentences('The monthly file check has not compared every file of this copy yet.', when)
  }),
  overdue: (check, when) => ({
    state: 'stale',
    label: LABELS.stale,
    words: sentences('The last full check is more than a month old, so this result may be out of date.', when)
  }),
  unverified: check => ({
    state: 'warning',
    label: 'Some files unchecked',
    words: counted(count(check.unverified), {
      one: '{count} file not checked yet.',
      other: '{count} files not checked yet.'
    })
  }),
  passed: () => ({ state: 'pass', label: LABELS.pass, words: 'Every file passed the check.' })
};
function integrityResult(check, monthlyAt) {
  return FILE_CHECK_RESULTS[fileCheckStanding(check)](check, usbCheckWhen(check, monthlyAt));
}
/* A copy the drive in use now holds no checked files of: the earlier results were another
 * drive's (collect.rs made_on_this_drive), so there is no date to show. */
const CHECKED_ELSEWHERE =
  'No file check has run on this drive yet. The earlier results were for a copy that is not on it.';
function integrityRow(check, fresh, monthlyAt) {
  const row = el('div', 'row'),
    body = el('div'),
    result = integrityResult(check, monthlyAt);
  const repaired = count(check.repaired)
    ? ' ' + counted(count(check.repaired), { one: '{count} file was repaired.', other: '{count} files were repaired.' })
    : '';
  body.append(
    el('h3', '', text(check.name, 'File check')),
    el(
      'p',
      '',
      check.elsewhere === true
        ? CHECKED_ELSEWHERE
        : filled('{result} Last full check: {checked}. Last backup: {backed_up}.', {
            result: result.words,
            checked: ago(check.full_at),
            backed_up: ago(check.at)
          }) + repaired
    )
  );
  if (integrityBad(check)) {
    body.append(
      keyed(
        button('Open repair guide', () => showGuide('integrity'), 'text-button'),
        'repair-' + check.id
      )
    );
  }
  row.append(body, fresh ? badge(result.state, result.label) : badge(...BADGE_UNAVAILABLE));
  return row;
}
/* The server check's result, by its status (collect.rs acceptance): an old complete check
 * still passed, and its age is said beside it. */
const SERVER_CHECK = { complete: LABELS.pass, stale: LABELS.pass, failed: LABELS.fail, unknown: NOT_RUN_YET };
function restoreBox(s) {
  const box = el('div', 'callout');
  const shown = SERVER_CHECK[s.acceptance.status] || LABELS[s.acceptance.status] || SERVER_CHECK.unknown;
  box.append(
    el('strong', '', filled('Server check: {result}', { result: shown })),
    el(
      'p',
      '',
      s.acceptance.profile
        ? filled('Last run {when}.', { when: ago(s.acceptance.generated_at) })
        : 'The checklist tests that your apps and backups work, and that files can be brought back.'
    )
  );
  if (s.recovery?.latest_rehearsal) {
    box.append(el('p', '', filled('Last restore test: {when}.', { when: ago(s.recovery.latest_rehearsal.at) })));
  }
  box.append(button('Open the checklist guide', () => showGuide('acceptance'), 'text-button'));
  return box;
}
function renderBackups() {
  const s = state.status;
  if (!s) {
    return;
  }
  const fresh = !statusStale();
  renderProtection(s, fresh);
  put(
    'backups',
    s.backups.length ? s.backups.map(job => backupCard(job, fresh)) : [empty('No backups are set up yet.')]
  );
  put(
    'integrity',
    s.integrity.map(check => integrityRow(check, fresh, monthlyNext(s)))
  );
  put('restore-status', [restoreBox(s)]);
  put('old-backups', oldBackupsBox(s));
}
/* The backups kept from before the apps drive was replaced or Linux installed again
 * (collect.rs old_backups), by kind, in a family's names. */
const OLD_BACKUP_KINDS = {
  apps: 'App settings and databases',
  nextcloud: 'Nextcloud files',
  immich: 'Photos (Immich)',
  passwords: 'Passwords',
  host: 'Server settings (with Samba, Steam and any extra folders)',
  monthly: 'Monthly snapshots'
};
/* "Old backups may go" pressed for these origins, and when: until a reading newer than
 * that, the page says so instead of offering the button again. */
const OLD_BACKUPS = { sent: '', at: 0 };
/* The old backups the page shows: each kind's count, size and origins, exactly as read. */
function oldBackupsShown(held) {
  return Object.entries(object(held.kinds))
    .filter(([kind, row]) => kind in OLD_BACKUP_KINDS && count(row?.count) > 0 && words(row.origins).length)
    .map(([kind, row]) => ({ kind, count: count(row.count), bytes: row.bytes, origins: words(row.origins) }));
}
function oldBackupsBox(s) {
  const held = object(s.old_backups);
  const shown = oldBackupsShown(held);
  if (!count(held.count) || !shown.length) {
    return [];
  }
  const box = el('div', 'callout');
  const rows = el('ul', 'plain-list');
  for (const k of shown) {
    rows.append(
      el(
        'li',
        '',
        filled('{kind}: {backups}, {size}', {
          kind: OLD_BACKUP_KINDS[k.kind],
          backups: counted(k.count, BACKUPS),
          size: bytes(k.bytes)
        })
      )
    );
  }
  box.append(el('strong', '', 'Backups from before the drive change'), el('p', '', text(held.words)), rows);
  const origins = Object.fromEntries(shown.map(k => [k.kind, k.origins]));
  const key = JSON.stringify(origins);
  if (OLD_BACKUPS.sent === key && s.generated_at <= OLD_BACKUPS.at) {
    box.append(
      el('p', '', 'You chose to delete these. This list goes away once your server checks again, in a minute or two.')
    );
    return [box];
  }
  box.append(
    el(
      'p',
      '',
      'First bring back anything you need. Once you choose to delete them, each new backup deletes the oldest of them.'
    ),
    keyed(
      button('Delete old backups', () => withPin(() => oldBackupsGoDialog(shown, origins)), 'button small danger'),
      'old-backups-go'
    )
  );
  return [box];
}
/* "Old backups may go": for exactly the kinds and origins the page showed, with the PIN
 * typed again (control.rs app_old_backups_go). A refusal is said in the dialog, and the
 * page reads the server again, so a list that changed meanwhile is shown as it is now. */
function oldBackupsGoDialog(shown, origins) {
  const kinds = el('ul', 'plain-list');
  kinds.append(
    ...shown.map(k =>
      el('li', '', filled('{kind}: {backups}', { kind: OLD_BACKUP_KINDS[k.kind], backups: counted(k.count, BACKUPS) }))
    )
  );
  typedDialog(
    'OLD BACKUPS',
    'Delete the old backups?',
    [
      el('p', '', 'These backups from before the drive change will be deleted:'),
      kinds,
      el(
        'p',
        '',
        filled(
          'Nothing is deleted right away. From now on, each new backup deletes the oldest of them. You can’t undo this, so first bring back anything you need from them. To do that, run {command}. Its lists mark these backups as from before the drive change.',
          { command: technical(RECOVER_COMMAND) }
        )
      )
    ],
    null,
    'Delete old backups',
    async (_, pin) => {
      const answer = await postControl('old-backups-go', { pin, origins });
      if (answer.ok) {
        Object.assign(OLD_BACKUPS, { sent: JSON.stringify(origins), at: nowSeconds() });
        toast(text(answer.message, 'Your old backups will be deleted, oldest first, as new backups run.'));
      }
      if (answer.ok || !['E43', 'E44', 'E45'].includes(answer.error)) {
        void load('status');
      }
      return answer;
    },
    { unlock: ['APP CONTROLS', APP_PIN] }
  );
}

/* ---------- backup cards ---------- */
/* Backup cards are switched on (setup's first page): the readings carry the set. */
function cardsOn(s = state.status) {
  return object(s?.cards).enabled === true;
}
/* The set as the server last saw it (cards/status.json through the readings), or as the
 * page's own look at the drives found it, whichever is newer. */
function cardSet(s = state.status, looked = state.cardsLook) {
  const read = object(object(s?.cards).set),
    seen = object(looked?.set);
  return count(seen.updated_at) > count(read.updated_at) ? seen : read;
}
/* Which cards of the set are plugged in ("Cards 1 and 2 are in."), or that none is. */
function cardsInside(inside, total) {
  if (!inside.length) {
    return counted(total, {
      one: 'None of your backup cards is plugged in. You have {count} card.',
      other: 'None of your backup cards is plugged in. You have {count} cards.'
    });
  }
  return counted(
    inside.length,
    { one: 'Card {cards} is plugged in.', other: 'Cards {cards} are plugged in.' },
    { cards: listed(inside.map(String)) }
  );
}
/* What the set is, in a few lines: which card is in, how many files are on the cards and
 * how many wait for one, when a card was last written. The Backups page says the same. */
function cardsSummary(set, here = false) {
  const cards = list(set.cards);
  if (!cards.length) {
    return [
      here
        ? 'No backup card is set up yet. Plug in an empty SD card or USB stick, then choose it below, under “Cards and USB sticks plugged in”.'
        : 'No backup card is set up yet. Plug in an empty SD card or USB stick, then choose it on the Backup cards page.'
    ];
  }
  const inside = cards.filter(c => c.plugged === true).map(c => c.number);
  const lines = [cardsInside(inside, cards.length)];
  if (numeric(set.files_on_cards)) {
    lines.push(
      counted(set.files_on_cards, { one: '{count} file is on the cards.', other: '{count} files are on the cards.' }),
      counted(count(set.files_waiting), {
        one: '{count} file is waiting for a card.',
        other: '{count} files are waiting for a card.'
      })
    );
  }
  lines.push(
    numeric(set.last_write_at)
      ? filled('A card was last written to {ago}.', { ago: ago(set.last_write_at) })
      : 'No card has been written to yet.'
  );
  if (numeric(set.full_card)) {
    lines.push(
      filled('Card {full} is full. Plug in a new card: it becomes card {next}.', {
        full: set.full_card,
        next: set.full_card + 1
      })
    );
  }
  return lines;
}
/* A card's state other than in use (archive format 1, cardset/store.rs VolumeState), in
 * words a family can read. */
const CARD_STATES = {
  unavailable: 'can’t be read right now',
  lost: 'marked as lost',
  retired: 'no longer written to',
  damaged: 'damaged',
  identity_conflict: 'another card has the same name, so keep only one of them plugged in'
};
/* One card of the set, in a line. */
function cardLine(c) {
  const st = text(c.state);
  return joined([
    filled('Card {number}', { number: c.number }),
    c.plugged ? 'plugged in' : 'not plugged in',
    counted(count(c.files), FILES),
    c.full ? 'full' : '',
    st && st !== 'in_use' ? text(CARD_STATES[st], st.replaceAll('_', ' ')) : ''
  ]);
}
/* What the page offers for one drive plugged in: a card of the set, one that can become
 * the next card, or why not (the server's words). */
function driveOffer(d, next) {
  const name = joined([text(d.label, 'A drive'), d.size ? bytes(d.size) : '', text(d.fstype)]);
  if (numeric(d.card)) {
    return { name, said: filled('This is backup card {number}.', { number: d.card }), action: null, check: d.card };
  }
  const older = object(d.older_set);
  if (numeric(older.number)) {
    const named = { number: older.number, made: numeric(older.made) ? madeOn(older.made) : '' };
    return {
      name,
      // The server's own words say whose set it is and what taking it back does.
      said: text(
        d.why,
        filled(
          numeric(older.made)
            ? 'Card {number} of your earlier backup cards, made on {made}. Your server can use it again.'
            : 'Card {number} of your earlier backup cards. Your server can use it again.',
          named
        )
      ),
      action: null,
      older: older.number,
      set: text(older.set)
    };
  }
  if (d.usable === true) {
    return {
      name,
      said: filled('Empty. It can become backup card {next}.', { next }),
      action: filled('Use as backup card {next}', { next })
    };
  }
  return { name, said: text(d.why, 'This can’t be used as a backup card.'), action: null };
}
const CARDS_PIN = 'Choosing, writing and checking backup cards needs your PIN on every device, including the server.';
/* The day a set was made, with its year ("3 Mar 2025"). */
function madeOn(at) {
  return new Date(at * 1000).toLocaleDateString([], { day: 'numeric', month: 'short', year: 'numeric' });
}
/* A check, or cards being made this server's again ("Use these cards again", the server's
 * take_back), running or the last one it ran (cards-list's task): one line, and whether it
 * ended badly. Null when there is none. */
function cardsTaskLine(task) {
  if (!task || (task.kind !== 'check' && task.kind !== 'take_back')) {
    return null;
  }
  const check = task.kind === 'check';
  if (task.running === true) {
    return { line: cardsTaskRunning(task, check), running: true, failed: false };
  }
  const done = check ? 'The check has finished.' : 'Your server uses these cards again.';
  const stopped = check ? 'The check stopped before it finished.' : 'Reading the cards stopped before it finished.';
  return {
    line: text(task.message, task.ok === false ? stopped : done),
    running: false,
    failed: task.ok === false
  };
}
/* What a check or a take-back that is running says: which card, and how far it has come
 * when the task counts its files. */
function cardsTaskRunning(task, check) {
  const far = numeric(task.total) && task.total > 0;
  const named = { card: task.card, done: count(task.done) };
  if (!check) {
    return far
      ? counted(
          task.total,
          {
            one: 'Reading the cards so your server can use them again: {done} of {count} file…',
            other: 'Reading the cards so your server can use them again: {done} of {count} files…'
          },
          named
        )
      : 'Reading the cards so your server can use them again…';
  }
  if (!numeric(task.card)) {
    return far
      ? counted(
          task.total,
          { one: 'Checking the card: {done} of {count} file…', other: 'Checking the card: {done} of {count} files…' },
          named
        )
      : 'Checking the card…';
  }
  return far
    ? counted(
        task.total,
        {
          one: 'Checking card {card}: {done} of {count} file…',
          other: 'Checking card {card}: {done} of {count} files…'
        },
        named
      )
    : filled('Checking card {card}…', named);
}
/* Whether a check or a take-back is running now (as the page last looked). */
function cardsBusy(look = state.cardsLook) {
  return look?.task?.running === true;
}
/* The page's look at the drives. `quiet`: a look the page takes by itself while a task
 * runs, which never asks for the PIN or shows a message. */
async function lookForCards(quiet = false) {
  const answer = await postControl('cards-list');
  if (answer.ok) {
    state.cardsLook = answer;
    renderCards();
    return;
  }
  if (quiet === true) {
    // A look that failed (Wi-Fi gone for a moment): the task may still run, so look again.
    pollCards();
    return;
  }
  if (answer.error === 'E43' && state.control?.access?.pin_set) {
    unlockDialog(lookForCards, 'BACKUP CARDS', CARDS_PIN);
    return;
  }
  toast(controlMessage(answer));
}
/* While a task runs, the page looks again every 2 seconds (on this page only). */
function pollCards() {
  if (!cardsBusy() || state.route !== 'cards') {
    clearTimeout(state.cardsPoll);
    state.cardsPoll = 0;
  } else if (!state.cardsPoll) {
    state.cardsPoll = setTimeout(() => {
      state.cardsPoll = 0;
      void lookForCards(true);
    }, 2000);
  }
}
/* Start a check or a take-back, or enrol a card; its words come from the server. */
async function startCardsTask(op, body) {
  const answer = await postControl(op, body);
  $('dialog').close();
  if (answer.ok) {
    toast(text(answer.message, 'Started.'));
    await lookForCards(true);
    return;
  }
  if (answer.error === 'E43' && state.control?.access?.pin_set) {
    unlockDialog(() => startCardsTask(op, body), 'BACKUP CARDS', CARDS_PIN);
    return;
  }
  toast(controlMessage(answer));
  // Refused: most often the card was taken out or swapped since the last look, so the
  // list shows what is plugged in now.
  await lookForCards(true);
}
/* A plain question before a check or cards used again, Cancel first. Its button works
 * once: a second press while the first is on its way would start it twice. */
function cardsConfirm(title, words, go, run) {
  const yes = button(
    go,
    () => {
      yes.disabled = true;
      run();
    },
    'button'
  );
  const cancel = button('Cancel', () => $('dialog').close(), 'button secondary');
  const row = el('div', 'dialog-actions');
  row.append(keyed(yes, DIALOG_GO), cancel);
  openDialog('BACKUP CARDS', title, [...words.map(w => el('p', '', w)), row]);
  requestAnimationFrame(() => cancel.focus());
}
function checkDialog(d, number) {
  const named = { number };
  cardsConfirm(
    filled('Check card {number}?', named),
    [
      filled(
        'NekoServer reads every file on card {number} and compares it with what it saved there. Nothing on the card is changed or erased.',
        named
      ),
      'If a file is damaged, the next copy to the cards saves it again on your newest card. A full card can take a while to check. You can close this page meanwhile, but leave the card plugged in until the check has finished.'
    ],
    filled('Check card {number}', named),
    () => startCardsTask('cards-check', { mount: d.mount, number })
  );
}
/* "Use these cards again": the cards of the set this server made before it was set up
 * again. The request names that set and the cards shown (`set`, `numbers`), and the server
 * refuses when the cards plugged in are not those (cards/tasks.rs not_as_shown). */
function takeBackDialog(set, numbers) {
  cardsConfirm(
    'Use these cards again?',
    [
      counted(
        numbers.length,
        {
          one: 'NekoServer reads what is on card {cards}, so it knows which files are already on a card. Then it keeps adding to your cards as before. Nothing on the cards is erased.',
          other:
            'NekoServer reads what is on cards {cards}, so it knows which files are already on a card. Then it keeps adding to them as before. Nothing on the cards is erased.'
        },
        { cards: listed(numbers.map(String)) }
      ),
      'Only do this with your own cards. A card from someone else’s server would get mixed into your backups.'
    ],
    'Use these cards again',
    () => startCardsTask('cards-take-back', { set, numbers })
  );
}
function enrolDialog(d, next) {
  const tick = el('input');
  tick.type = 'checkbox';
  tick.id = 'cards-ack';
  const label = el(
    'label',
    'field check',
    'I understand the files on the cards are not encrypted. Anyone who has a card can read them.'
  );
  label.prepend(tick);
  const go = button(
    filled('Use as backup card {next}', { next }),
    () => {
      go.disabled = true; // once: a second press would ask for the card twice
      void startCardsTask('cards-enrol', { mount: d.mount, number: next, acknowledged: tick.checked });
    },
    'button'
  );
  const cancel = button('Cancel', () => $('dialog').close(), 'button secondary');
  const row = el('div', 'dialog-actions');
  row.append(keyed(go, DIALOG_GO), cancel);
  openDialog('BACKUP CARDS', filled('Use this as backup card {next}?', { next }), [
    el(
      'p',
      '',
      'NekoServer adds a NekoBackup folder to it and copies your photos and documents into it, a little more each night it is plugged in. Nothing on it is erased, and the card is never formatted.'
    ),
    label,
    row
  ]);
  requestAnimationFrame(() => cancel.focus());
}
async function writeNow() {
  const answer = await postControl('cards-write');
  if (answer.ok) {
    toast(text(answer.message, 'Writing to the card now.'));
    return;
  }
  if (answer.error === 'E43' && state.control?.access?.pin_set) {
    unlockDialog(writeNow, 'BACKUP CARDS', CARDS_PIN);
    return;
  }
  toast(controlMessage(answer));
}
/* "Use these cards again" for the cards of an earlier set plugged in, with the line that
 * says what they are; for cards of two sets, what to do instead. */
function useAgain(older, busy) {
  if (!older.length) {
    return [];
  }
  const sets = new Set(older.map(offer => offer.set));
  if (sets.size > 1) {
    return [
      hint(
        'Cards from two different groups of backup cards are plugged in. Leave in only the cards that belong together, then press Refresh card list.'
      )
    ];
  }
  const numbers = older.map(offer => offer.older);
  const go = keyed(
    keyed(
      button('Use these cards again', () => takeBackDialog([...sets][0], numbers), 'button small'),
      'cards-take-back'
    ),
    'cards-take-back'
  );
  go.disabled = busy;
  return [el('p', '', 'Your server made these cards before it was set up again.'), go];
}
function renderCards() {
  const s = state.status;
  if (!s) {
    return;
  }
  if (!cardsOn(s)) {
    put(
      'cards-set',
      switchedOff(
        'backup_cards',
        'Backup cards are switched off. You can add them on the Add apps page.',
        'Backup cards are switched off. To switch them on, run setup again on your server and choose them on its first page, under Storage.'
      )
    );
    put('cards-drives', []);
    return;
  }
  const set = cardSet(s);
  const box = el('div', 'callout');
  box.append(el('strong', '', text(set.set_name, 'Your backup cards')));
  for (const line of cardsSummary(set, true)) {
    box.append(el('p', '', line));
  }
  const look = state.cardsLook;
  const busy = cardsBusy(look);
  const task = cardsTaskLine(look?.task);
  if (task) {
    box.append(keyed(el('p', task.failed ? 'reason' : '', task.line), 'cards-task'));
  }
  const write = keyed(button('Write to the card now', writeNow, 'button small'), 'cards-write');
  write.disabled = busy;
  box.append(write);
  const rows = list(set.cards).map(c => el('p', 'row', cardLine(c)));
  put('cards-set', [box, ...rows]);
  const next = count(look?.next_number) || 1;
  const offers = look ? list(look.drives).map(d => [d, driveOffer(d, next)]) : [];
  const found = offers.map(([d, offer]) => {
    const row = el('article', 'card');
    row.append(el('strong', '', offer.name), el('p', offer.action || offer.check ? '' : 'reason', offer.said));
    let act = null;
    if (offer.action) {
      act = keyed(
        button(offer.action, () => enrolDialog(d, next), 'button small'),
        'cards-enrol:' + next
      );
    } else if (offer.check) {
      act = keyed(
        button('Check this card', () => checkDialog(d, offer.check), 'button small secondary'),
        'cards-check:' + offer.check
      );
    }
    if (act) {
      act.disabled = busy;
      row.append(act);
    }
    return row;
  });
  put('cards-drives', [
    ...useAgain(
      offers.map(([, offer]) => offer).filter(offer => offer.older),
      busy
    ),
    ...(look && !found.length
      ? [
          empty(
            'No SD card or USB stick is ready for backup. A card or stick is listed here once your server has opened it. Your server’s own drives, such as the USB backup drive, are never listed.'
          )
        ]
      : found),
    keyed(
      button(look ? 'Refresh card list' : 'Look for cards', () => lookForCards(), 'button small secondary'),
      'cards-look'
    )
  ]);
  pollCards();
}

/* ---------- family nest ---------- */
/* The Family Nest page (FAMILY-NEST.md): this home's backups to a family member's server,
 * and the slots this server keeps for family members. Everything here needs the PIN.
 * The page only asks: the control service checks each request and starts the job that
 * does it (runtime nest/page.rs); the page looks again every 3 seconds while one runs.
 * It is drawn again only when an answer changed, so a form being typed into stays. */
const NEST_PIN =
  'Family Nest shows invites and Recovery Kits, and each of them can open backups. So this page needs your PIN on every device.';
const NEST = {
  answer: null, // the last nest-state answer
  asked: false,
  refused: null,
  timer: 0,
  drawn: '', // the answer the page shows, as text: a new one redraws it
  invite: null, // {slot, text}: a new slot's invite, shown once
  kit: null, // the Recovery Kit as text, once "Show" was pressed
  keys: null, // the USB keys plugged in, once looked for
  // What the person chose on a nest's Restore card, kept while the page is drawn again
  // (every 3 seconds during an upload): a redraw ticked every folder again, and all ticked
  // was sent as the whole restore point.
  restorePick: {}, // nest: {id, time} of the restore point chosen there
  restoreDraft: {}, // 'nest point': {unticked: [folders], everything: chosen, target: typed or null}
  said: {}, // 'op nest': the server's words when it refused that request, until one is taken
  previewing: {}, // slot: when its dry run was asked for (seconds), until it is there
  // Until when (ms) the page keeps looking after a button that starts a job. The job
  // writes "uploading" a moment after it starts, so a single look right after the press
  // would still see the last backup's "Backed up" and stop looking for the whole upload.
  followUntil: 0,
  asking: new Map(), // key: {body, next} of each request on its way (nestAsk)
  looks: 0, // nest-state asked for so far: only the newest answer is taken (lookAtNest)
  // The family library (docs/family-sharing-design.md idea 6): asked once the host side is shown and
  // after each of its changes, not every few seconds (it asks Jellyfin and Navidrome).
  library: null, // the last nest-library answer's "library"
  libraryAsked: false,
  added: null, // {name, login, password, notes}: a new family member's login, shown once
  found: {}, // member id: the titles their last filter found
  filters: {} // member id: that filter, asked again after a title is changed
};
const NEST_STATES = {
  idle: ['unknown', 'No backup yet'],
  scanning: ['running', 'Preparing'],
  uploading: ['running', 'Uploading'],
  waiting_retry: ['warning', 'Waiting to try again'],
  completed: ['pass', 'Completed'],
  completed_unreadable: ['warning', 'Completed, some files skipped'],
  failed: ['fail', 'Failed']
};
/* A family member's or a nest's name as it was given, or `fallback` (the page's own words)
 * when there is none: for a name inside a sentence. A sentence that starts with the name is
 * written twice instead, with and without it, so no words are capitalised to fit. */
function nameOr(name, fallback) {
  return text(name) ? asGiven(text(name)) : fallback;
}
function nestOn(s = state.status) {
  return object(s?.nest).enabled === true;
}
/* A job of the page is at work: the page looks again soon. */
function nestBusy(a = NEST.answer) {
  const h = object(a?.host);
  // Each nest this home backs up to, the first and those added after it.
  const working = c =>
    ['scanning', 'uploading'].includes(object(c.status).state) ||
    object(c.check).running === true ||
    object(c.restore).state === 'running' ||
    object(c.kit_result).state === 'running' ||
    nestAskingForPoints(object(c.snapshots)) ||
    // A look inside a restore point may take its job's ten minutes over a slow relay.
    (object(c.browse).running === true && nowSeconds() - object(c.browse).at < 900);
  return (
    Date.now() < NEST.followUntil ||
    [a?.client, ...list(a?.more_nests)].some(c => working(object(c))) ||
    object(h.slot_result).state === 'running' ||
    // A dry run asked for and not there yet: for a quarter of an hour at most. Saving the
    // keep numbers or a tidy-up removes the dry run, and the page then looked every 3
    // seconds for as long as it was open.
    list(h.slots).some(
      slot => NEST.previewing[slot.id] > (object(slot.preview).at || 0) && nowSeconds() - NEST.previewing[slot.id] < 900
    )
  );
}
async function lookAtNest(quiet = false) {
  const look = ++NEST.looks;
  const answer = await postControl('nest-state');
  if (look !== NEST.looks) {
    return; // a newer look was asked for meanwhile: its answer is the one shown
  }
  if (answer.ok) {
    NEST.answer = answer;
    NEST.refused = null;
  } else if (answer.error === 'E43' && state.control?.access?.pin_set && quiet !== true) {
    forgetNest();
    unlockDialog(lookAtNest, 'FAMILY NEST', NEST_PIN);
    return;
  } else if (answer.error === 'E43' && state.control?.access?.pin_set === false) {
    // No PIN on this server at all: the server's own sentence says how to choose one.
    forgetNest();
    NEST.refused = text(
      answer.message,
      'The Family Nest page needs a PIN, and this server has none yet. To choose one, run setup again in a terminal on the server.'
    );
  } else if (answer.error === 'E43') {
    // The unlock ran out while the page looked again by itself: what it showed goes, so a
    // last state ("Uploading 40%") is not left up for good, and the page says why. A page
    // that showed nothing yet was never unlocked here, or was locked again.
    const ranOut = NEST.answer !== null;
    forgetNest();
    NEST.refused = ranOut
      ? 'Your unlock has run out, so this page no longer shows your Family Nest. Press Refresh Family Nest and enter your PIN.'
      : 'This page needs your PIN. Press Refresh Family Nest and enter it.';
  } else if (quiet !== true) {
    NEST.refused = controlMessage(answer);
  }
  renderNest();
  pollNest();
}
function pollNest() {
  clearTimeout(NEST.timer);
  NEST.timer = 0;
  if (state.route === 'nest' && nestBusy()) {
    NEST.timer = setTimeout(() => void lookAtNest(true), 3000);
  }
}
/* Send a request of the page; its words come from the server. True when it was taken. */
/* Backing up to one more family nest: a second copy in another house, so one house
   being offline or lost does not matter (docs/family-sharing-design.md idea 5). */
function nestMoreCard() {
  const card = el('article', 'card');
  const box = el('textarea');
  box.rows = 3;
  box.placeholder = 'The invite from another family member';
  card.append(
    cardHeading('Back up to one more nest', badge('neutral', 'Optional')),
    el(
      'p',
      '',
      'A second family member can keep a copy too, in another house. If one nest is switched off or lost, the other still has your backups. Each nest has its own folders, backup time and Recovery Kit.'
    ),
    field('Invite', box),
    button('Connect to this nest too', () => void nestAsk('nest-pair', { invite: box.value, nest: 'new' }), 'button')
  );
  return card;
}
/* What stopping the backups to a nest leaves (page.rs forget: this server's pairing with it
 * and its folder for it are deleted, nothing at the nest, and no other nest or backup). */
const NEST_FORGET_SAID =
  'Your backups already at this nest stay there until its owner deletes your space. Your server forgets how to open them, so to restore from them later you need the Recovery Kit you saved for this nest. Your other backups, to other nests or anywhere else, continue as before.';
/* Stop backing up to one of the nests added after the first. */
function nestForgetCard(m) {
  const card = el('article', 'card');
  const name = text(object(m.nest).from);
  const named = { name: asGiven(name) };
  const stop = button(
    'Stop sending backups',
    () =>
      confirmDialog(
        'FAMILY NEST',
        name ? filled('Stop sending backups to {name}?', named) : 'Stop sending backups to this nest?',
        NEST_FORGET_SAID,
        'Stop sending backups',
        () => void askFor(m, 'nest-forget'),
        true
      ),
    'button small secondary'
  );
  stop.setAttribute(
    'aria-label',
    name ? filled('Stop sending backups to {name}', named) : 'Stop sending backups to this nest'
  );
  // The nest's service refuses it while a restore from this nest runs (page.rs forget).
  stop.disabled = object(m.restore).state === 'running';
  card.append(
    el(
      'p',
      '',
      'Existing backups stay at this nest until its owner deletes your space. Backups to your other nests continue.'
    ),
    stop,
    ...(stop.disabled ? [hint(NEST_RESTORING)] : [])
  );
  return card;
}
/* Why a nest can not be let go or paired again now (the service says the same). */
const NEST_RESTORING = 'Files are being restored from this nest. Try again once the restore has finished.';
/* nestAsk for a card of one nest this home backs up to: the request says which ("" the
   first; docs/family-sharing-design.md idea 5). */
function askFor(c, op, body = {}, after = null) {
  return nestAsk(op, { ...body, nest: text(c.id) }, after);
}
/* Which nest, family member or slot a request is for: the key of nestAsk's one at a time. */
function nestAskKey(op, body) {
  return op + ' ' + text(body.nest ?? body.member ?? body.slot);
}
async function nestAsk(op, body = {}, after = null, look = null) {
  // One at a time: a double click on Show the invite read it twice, and the second said
  // "shown already ... remove the slot", frightening for an invite that was just shown.
  // Each nest this home backs up to has its own, each family member and each slot: Back up
  // now on a second nest, or Save on a second slot, still goes. The same press again is
  // dropped; a different one (Save with other numbers) goes once the first has answered.
  const key = nestAskKey(op, body),
    sent = JSON.stringify(body);
  const busy = NEST.asking.get(key);
  if (busy) {
    if (busy.body !== sent) {
      busy.next = [op, body, after, look];
    }
    return false;
  }
  const asking = { body: sent, next: null };
  NEST.asking.set(key, asking);
  let answer;
  try {
    answer = await postControl(op, body);
  } finally {
    NEST.asking.delete(key);
    if (asking.next) {
      void nestAsk(...asking.next);
    }
  }
  if (answer.ok) {
    delete NEST.said[key];
    if (answer.message) {
      toast(answer.message);
    }
    after?.(answer);
    if (look) {
      await look();
    } else {
      NEST.followUntil = Date.now() + 60_000;
      await lookAtNest(true);
    }
    return true;
  }
  if (answer.error === 'E43' && state.control?.access?.pin_set) {
    unlockDialog(() => nestAsk(op, body, after, look), 'FAMILY NEST', NEST_PIN);
    return false;
  }
  // Said on the card too (a restore point the nest removed meanwhile, say): a message
  // fades after a few seconds.
  NEST.said[key] = controlMessage(answer);
  toast(NEST.said[key]);
  renderNest();
  return false;
}
/* `label`: its words, or the nodes of filledNodes(). */
function field(label, input, help = '') {
  const wrap = el('label', 'field');
  wrap.append(...(Array.isArray(label) ? label : [label]), input);
  if (help) {
    wrap.append(el('small', 'hint', help));
  }
  return wrap;
}
function inputOf(type, value, attributes = {}) {
  const input = el('input');
  Object.assign(input, { type, value: value ?? '', ...attributes });
  return input;
}
function copyBox(textValue) {
  const box = el('textarea', 'copy-text');
  box.readOnly = true;
  box.rows = 3;
  box.value = textValue;
  const row = el('div', 'dialog-actions');
  row.append(
    keyed(
      button('Copy', () => copy(textValue), 'button small'),
      'copy'
    )
  );
  return [box, row];
}
function when(at) {
  return numeric(at) && at > 0 ? new Date(at * 1000).toLocaleString() + ' (' + ago(at) + ')' : 'never';
}

/* ---- this home's backups ---- */
/* The card that pairs this home with its first nest, or, once paired (`c`), with a new
   invite from that nest: its owner replaced the slot, and every message says to paste it. */
function nestPairCard(c = {}) {
  const card = el('article', 'card');
  if (c.paired) {
    const who = nameOr(object(c.nest).from, 'the nest’s owner');
    card.append(
      el('h3', '', filled('Use a new invite from {name}', { name: who })),
      el(
        'p',
        '',
        filled(
          'If {name} made your space again and sent you a new invite, paste it here. Your backups to this nest then go to the new space.',
          { name: who }
        )
      )
    );
  } else {
    card.append(cardHeading('Back up this home to a family nest', badge('unknown', 'Not connected')));
    card.append(
      el(
        'p',
        '',
        'Ask the family member who keeps the nest for an invite. Their dashboard makes one. Paste it here. ' +
          'On a new server, paste your Recovery Kit here instead.'
      )
    );
  }
  const box = el('textarea', 'copy-text');
  box.rows = 3;
  box.placeholder = 'NEST1-…';
  box.setAttribute('aria-label', 'Invite or Recovery Kit');
  const pair = button(
    c.paired ? 'Use the new invite' : 'Connect to this nest',
    () => void askFor(c, 'nest-pair', { invite: box.value }),
    'button'
  );
  // Pairing again replaces what a restore from this nest is reading (page.rs paired_with).
  pair.disabled = object(c.restore).state === 'running';
  card.append(box, pair, ...(pair.disabled ? [hint(NEST_RESTORING)] : []));
  return card;
}
/* Files a backup could not read: whether the backup still counts. */
const UNREADABLE_LOST = {
  one: '{count} file or folder could not be read, so this backup does not count. Check that their drive is connected and that your server is allowed to read them:',
  other:
    '{count} files or folders could not be read, so this backup does not count. Check that their drive is connected and that your server is allowed to read them:'
};
const UNREADABLE_SKIPPED = { one: '{count} file or folder skipped:', other: '{count} files or folders skipped:' };
function nestStatusLines(status) {
  const lines = [];
  const progress = object(status.progress);
  // restic counts what it has read, not what has reached the nest: with an upload limit
  // or a slow connection it reads everything in seconds and would show 100% for the
  // whole upload. Once all is read, the page says the rest is on its way, without a number it does not have.
  if (status.state === 'uploading' && numeric(progress.percent) && progress.percent < 1) {
    const sizes = { done: bytes(progress.bytes_done), total: bytes(progress.total_bytes) };
    lines.push(
      meter(progress.percent * 100),
      el(
        'p',
        '',
        numeric(progress.seconds_remaining)
          ? counted(
              Math.ceil(progress.seconds_remaining / 60),
              {
                one: '{done} of {total} read and on its way. About {count} minute left.',
                other: '{done} of {total} read and on its way. About {count} minutes left.'
              },
              sizes
            )
          : filled('{done} of {total} read and on its way.', sizes)
      )
    );
  } else if (status.state === 'uploading' && numeric(progress.percent)) {
    lines.push(
      el(
        'p',
        '',
        filled(
          'All {total} read. Sending the last of it to the nest. With an upload speed limit or a slow connection, this can take a while.',
          { total: bytes(progress.total_bytes) }
        )
      )
    );
  }
  if (status.state === 'waiting_retry' && numeric(status.next_retry_at)) {
    lines.push(
      el('p', '', filled('Next try at {time}.', { time: new Date(status.next_retry_at * 1000).toLocaleTimeString() }))
    );
  }
  const unreadable = object(status.unreadable);
  if (numeric(unreadable.count) && unreadable.count > 0) {
    const items = el('ul', 'plain-list');
    for (const item of words(unreadable.items)) {
      items.append(el('li', '', item));
    }
    const lost = status.error_kind === 'unreadable';
    lines.push(el('p', 'reason', counted(unreadable.count, lost ? UNREADABLE_LOST : UNREADABLE_SKIPPED)), items);
  }
  const missing = words(status.missing_folders);
  if (missing.length) {
    lines.push(
      el(
        'p',
        'reason',
        filled(
          'Left out because they are missing or empty: {folders}. If a folder is on a drive, check that the drive is connected.',
          { folders: listed(missing.map(technical)) }
        )
      )
    );
  }
  return lines;
}
/* What a full or nearly full space says: this home's space at its nest (`mine`), else a
 * family member's space here, which only this server's owner can make bigger. */
const SPACE_FULL = {
  mine: 'Your space is full. The last backup did not fit. Ask the nest’s owner for a bigger space, or back up fewer folders.',
  named:
    '{name}’s space is full. Their last backup did not fit. Make the space bigger under Change size or delete, and tell them the new size.',
  unnamed:
    'This space is full. The last backup did not fit. Make the space bigger under Change size or delete, and tell the family member the new size.'
};
const SPACE_NEARLY_FULL = {
  mine: 'Your space is nearly full ({percent}% or more). Ask the nest’s owner for a bigger space, or back up fewer folders.',
  named:
    '{name}’s space is nearly full ({percent}% or more). Make it bigger under Change size or delete, and tell them the new size.',
  unnamed:
    'This space is nearly full ({percent}% or more). Make it bigger under Change size or delete, and tell the family member the new size.'
};
/* A slot's use. This home measures only what it sent (`at_least`: nearly full from 90%);
 * the nest measures the slot itself (from 95%). `full`: the last backup did not fit, so
 * "Full" is said, never a percentage alone. `slot`: a family member's space on this server,
 * or null for this home's own space at its nest. */
function nestUsage(usage, words, slot = null) {
  const u = object(usage);
  const name = text(object(slot).name);
  const whose = firstOf(
    [
      [!slot, 'mine'],
      [!!name, 'named']
    ],
    'unnamed'
  );
  const nodes = [];
  if (u.full === true) {
    nodes.push(el('p', 'reason', filled(SPACE_FULL[whose], { name: asGiven(name) })));
  }
  if (!numeric(u.percent)) {
    return nodes;
  }
  nodes.unshift(meter(u.percent, u.nearly_full || u.full ? 'warning' : ''), el('p', '', words));
  if (u.nearly_full && u.full !== true) {
    nodes.push(
      el('p', 'reason', filled(SPACE_NEARLY_FULL[whose], { name: asGiven(name), percent: u.at_least ? 90 : 95 }))
    );
  }
  return nodes;
}
/* "1,234 files, 3.2 GB": what a restore point holds, when restic noted it. */
function pointSize(p) {
  return joined([numeric(p.files) ? counted(p.files, FILES) : '', numeric(p.bytes) ? bytes(p.bytes) : '']);
}
/* A nest card's id on the page, for an alert's "Open" to bring it into view. */
function nestCardId(what, c) {
  return 'nest-' + what + '-' + (text(c.id) || 'first');
}
/* The nest holds restore points from before this server was paired with it, and backups
 * to it wait (nest/client.rs pairing "held"): restore them, or start new backups. */
function nestHeldBox(c) {
  const pairing = object(c.pairing);
  if (pairing.old_points !== 'held') {
    return [];
  }
  const found = object(pairing.found);
  const box = el('div', 'callout');
  const said = [
    numeric(found.count)
      ? counted(found.count, {
          one: 'It has {count} backup of your home from before your server was connected to it.',
          other: 'It has {count} backups of your home from before your server was connected to it.'
        })
      : '',
    text(found.newest) ? filled('The newest is from {date}.', { date: new Date(found.newest).toLocaleString() }) : '',
    'New backups to this nest are paused: the nest’s clean-up of old backups would then delete those older backups over time.'
  ];
  box.append(
    el('strong', '', 'This nest has older backups of your home'),
    el('p', '', said.filter(Boolean).join(' ')),
    el('p', '', 'First restore anything you need from them. If you don’t need them, press Start new backups.')
  );
  const row = el('div', 'dialog-actions');
  row.append(
    keyed(
      button('Restore', () => nestRestoreFrom(c, found), 'button small'),
      'nest-restore-from'
    ),
    keyed(
      button('Start new backups', () => nestStartNewDialog(c), 'button small secondary'),
      'nest-start-new'
    )
  );
  box.append(row);
  return [box];
}
/* "Restore" on a nest that holds older backups: its Restore card, on the newest of them. */
function nestRestoreFrom(c, found) {
  const nest = text(c.id);
  if (text(found.id)) {
    NEST.restorePick[nest] = { id: text(found.id), time: text(found.newest) };
  }
  if (!list(object(c.snapshots).snapshots).length) {
    void askFor(c, 'nest-snapshots');
  }
  renderNest();
  $(nestCardId('restore', c))?.scrollIntoView?.({ behavior: 'smooth', block: 'start' });
}
function nestStartNewDialog(c) {
  const named = { name: nameOr(object(c.nest).from, 'the nest') };
  tickDialog(
    'FAMILY NEST',
    filled('Start new backups to {name}?', named),
    [
      filled('New backups of your home go to {name} again.', named),
      'The backups from before your server was connected stay at the nest for now. Over the coming weeks and months, the nest’s clean-up of old backups deletes them, as it does with all old backups. Once deleted, they can’t be restored.',
      'First restore anything you need from them.'
    ],
    'I understand that the backups from before then will be deleted over time and can’t be restored.',
    'Start new backups',
    () => void askFor(c, 'nest-start-new-backups', { confirm: true })
  );
}
// A slot's size in GB, which the server sends as a number: text() takes only words, and
// would show "? GB" here.
function slotSize(n) {
  return Number.isFinite(n) ? String(n) : '?';
}
// A restore point's folders and the folders backed up are lists of words: list() keeps
// rows (objects) only, and would drop them all: an empty Folders box after a save (so a
// second Save backs up nothing) and restore points with no folder to restore.
function nestBackupCard(c) {
  const status = object(c.status),
    nest = object(c.nest);
  const stands = Object.hasOwn(NEST_STATES, status.state) ? status.state : 'idle';
  const card = el('article', 'card');
  const held = object(c.pairing).old_points === 'held';
  card.id = nestCardId('backups', c);
  card.append(
    cardHeading(
      filled('Backups to {name}', { name: nameOr(nest.from, 'the family nest') }),
      marked(
        held ? badge('needs_setup') : badge(...NEST_STATES[stands]),
        'nest-state:' + (held ? 'held' : text(status.state, 'idle'))
      )
    )
  );
  card.append(...nestHeldBox(c));
  if (text(status.message)) {
    card.append(el('p', '', status.message));
  }
  card.append(...nestStatusLines(status));
  const lastAt = object(status.last_success).at;
  const completed = numeric(lastAt) && lastAt > 0;
  // The badge of a nest never backed up to says "No backup yet" already.
  if (completed || held || stands !== 'idle') {
    card.append(
      el(
        'p',
        '',
        completed ? filled('Last completed backup: {when}', { when: when(lastAt) }) : 'No backup has completed yet.'
      )
    );
  }
  const saved = object(status.always_saved);
  if (numeric(saved.at) && saved.at > (lastAt || 0)) {
    card.append(
      el(
        'p',
        'reason',
        filled(
          'Your space was too full for everything. The backup of {when} saved only what your apps need to come back. See Always included below.',
          { when: when(saved.at) }
        )
      )
    );
  }
  card.append(...nestUsage(object(status.usage), nestUsedWords(object(status.usage), nest)));
  const run = keyed(
    button('Back up now', () => void askFor(c, 'nest-backup'), 'button small'),
    'nest-backup'
  );
  run.disabled = held || ['scanning', 'uploading'].includes(status.state);
  const test = keyed(
    button('Test the connection', () => void askFor(c, 'nest-check'), 'button small secondary'),
    'nest-check'
  );
  const row = el('div', 'dialog-actions');
  row.append(run, test);
  card.append(row);
  if (held) {
    card.append(
      hint(
        'Back up now is paused too. Bring back what you need from the older backups, or press Start new backups above.'
      )
    );
  }
  const check = object(c.check);
  if (check.running) {
    card.append(el('p', '', 'Testing the connection…'));
  } else if (check.result) {
    card.append(el('p', check.result === 'ok' ? '' : 'reason', nestCheckWords(check)));
  }
  card.append(nestShareHelp(nest, check), nestVisibleHelp(nest));
  return card;
}
/* How much of this home's space at its nest is used, as the last backup measured it. */
function nestUsedWords(used, nest) {
  const named = {
    used: bytes(used.bytes),
    quota: slotSize(nest.quota_gb ?? used.quota_gb),
    percent: used.percent
  };
  return filled(
    firstOf(
      [
        [used.at_least && numeric(used.percent), 'At least {used} of {quota} GB used (at least {percent}%)'],
        [used.at_least, 'At least {used} of {quota} GB used']
      ],
      '{used} of {quota} GB used'
    ),
    named
  );
}
/* The last test of the connection: the test's own words, how the connection went, and when. */
function nestCheckWords(check) {
  const named = { message: text(check.message), relay: text(check.relay, 'a relay'), ago: ago(check.at) };
  return filled(
    firstOf(
      [
        [check.connection === 'direct', '{message} The connection is direct. Tested {ago}.'],
        [!!check.connection, '{message} The connection is relayed through Tailscale ({relay}). Tested {ago}.']
      ],
      '{message} Tested {ago}.'
    ),
    named
  );
}
/* What the person keeping the nest can see of this home's backups, said as plainly as the
   guide says it (FAMILY-NEST.md, "Encrypted before it leaves"): their slot card shows sizes
   and dates, never files, and two keys open the backups: the one in the invite they send,
   and their server's own. The idea is Backup Buddies' "what your buddy sees"
   (docs/family-sharing-design.md). */
function nestVisibleHelp(nest) {
  const named = { name: nameOr(nest.from, 'the nest’s owner'), size: slotSize(nest.quota_gb) };
  const box = el('details');
  box.append(
    el('summary', '', filled('What {name} can see', named)),
    el(
      'p',
      '',
      filled(
        numeric(nest.quota_gb)
          ? 'On their dashboard, they see how big your space is ({size} GB), how much of it is used, when your last backup came in, and the time of each backup. If your backups stop for 3 days, their dashboard tells them, so they can ask you.'
          : 'On their dashboard, they see how big your space is, how much of it is used, when your last backup came in, and the time of each backup. If your backups stop for 3 days, their dashboard tells them, so they can ask you.',
        named
      )
    ),
    el('p', '', 'They can’t see your files. Your server encrypts them before sending them.'),
    el(
      'p',
      '',
      filled(
        'The key that opens your backups is in the invite, which {name} sees once, when they send it to you. Their server also stores a key of its own, to delete your old backups. Either key opens your backups, so choose a nest you trust.',
        named
      )
    )
  );
  return box;
}
/* How this server reaches the nest over Tailscale, in the nest's own name: accept its
   share in your own Tailscale account, and look for it in Machines. Open while the test
   says the share is missing, or before any backup has come through. */
function nestShareHelp(nest, check) {
  const named = { name: nameOr(nest.from, 'the nest’s owner'), server: technical(machineName(nest.host_name)) };
  const box = el('details');
  box.open = check.result === 'not_shared' || check.result === 'no_access';
  box.append(
    el('summary', '', filled(nest.from ? 'Reaching {name} over Tailscale' : 'Reaching the nest over Tailscale', named)),
    el(
      'p',
      '',
      filled(
        nest.from
          ? '{name} shares their server with your Tailscale login, and Tailscale emails you a link. Open it and accept the share while signed in to the Tailscale account your server uses. If both servers are in the same Tailscale account, there is nothing to accept.'
          : 'The nest’s owner shares their server with your Tailscale login, and Tailscale emails you a link. Open it and accept the share while signed in to the Tailscale account your server uses. If both servers are in the same Tailscale account, there is nothing to accept.',
        named
      )
    ),
    el(
      'p',
      '',
      filled(
        firstOf(
          [
            [!!nest.host_name, 'Then {server} is in your Machines list, under the machines shared with you:'],
            [!!nest.from, 'Then {name}’s server is in your Machines list, under the machines shared with you:']
          ],
          'Then the nest’s server is in your Machines list, under the machines shared with you:'
        ),
        named
      )
    ),
    outsideLink('Open Machines', TAILSCALE_MACHINES),
    hint(
      filled(
        'Press Test the connection to see which step is missing: step 1, the share, which you accept in Tailscale, or step 2, the access rule, which {name} adds on their side.',
        named
      )
    )
  );
  return box;
}
function nestSettingsCard(c) {
  const settings = object(c.settings);
  const card = el('article', 'card');
  card.append(cardHeading('What is backed up, and when', badge('neutral', 'Settings')));
  const folders = el('textarea');
  folders.rows = 4;
  folders.value = words(settings.folders).join('\n');
  folders.placeholder = '/srv/nekoserver/shares/Photos';
  const off = settings.time === 'off';
  const time = inputOf('time', off ? '02:00' : text(settings.time, '02:00'));
  const manual = inputOf('checkbox', '');
  manual.checked = off;
  const limit = inputOf('number', settings.limit_mbps ?? 0, { min: 0, max: 10000, step: 1 });
  const size = inputOf('number', object(c.nest).quota_gb ?? '', { min: 1, max: 100000, step: 1 });
  const manualLabel = el('label', 'check', 'Only when I press Back up now');
  manualLabel.prepend(manual);
  card.append(
    field('Folders on this server, one per line', folders, 'Your shared folders are where your computers save files.'),
    field('Every day at', time, 'By your server’s clock.'),
    manualLabel,
    field(
      'Upload speed limit (Mbps)',
      limit,
      '0 means no limit. Home uploads are often 20 to 50 Mbps, so 10 leaves room for the rest of the house. A lower limit is also easier on a small or old computer that stores your backups. A changed limit applies from the next backup.'
    ),
    ...nestAlwaysIncluded(object(c.status).always_included),
    field(
      'Size of your space at the nest (GB)',
      size,
      'Change it only after the nest’s owner has made your space bigger.'
    ),
    button(
      'Save settings',
      () =>
        void askFor(c, 'nest-settings', {
          folders: folders.value
            .split('\n')
            .map(f => f.trim())
            .filter(Boolean),
          time: manual.checked ? 'off' : time.value,
          limit_mbps: Number(limit.value) || 0,
          quota_gb: Number(size.value) || undefined
        }),
      'button small'
    )
  );
  return card;
}
/* What every backup to a nest carries besides the folders chosen (nest/client.rs ALWAYS),
 * as the last backup measured it. */
function nestAlwaysIncluded(always) {
  const rows = list(always).filter(a => text(a.path));
  if (!rows.length) {
    return [];
  }
  const items = el('ul', 'plain-list');
  for (const a of rows) {
    items.append(el('li', '', joined([text(a.what, a.path), text(a.path), numeric(a.bytes) ? bytes(a.bytes) : ''])));
  }
  return [
    el('p', '', 'Always included'),
    items,
    hint(
      'What your apps need to come back is in every backup, even with no folder chosen, so a new server can bring them back. It counts toward your space.'
    )
  ];
}
/* The start of the folder name a restore is offered. A format: it becomes a real folder
   on the server, and the next restore reads its number back from the last one's path
   (the nest client's restore.target keeps it), so it is never reworded or translated. */
const RESTORE_FOLDER = 'Restored from Family Nest ';
/* A new folder for the restored files. The last restore's folder is not empty any more,
   so when it had this name the next number is offered. */
function restoreTarget(point, last) {
  const first = text(words(point?.paths)[0], '/srv/nekoserver');
  const parent = first.replace(/\/[^/]*\/?$/, '') || '/srv';
  const day = text(point?.time).slice(0, 10) || 'restore';
  const name = parent + '/' + RESTORE_FOLDER + day;
  const used = restoreNumber(text(last), name);
  return used ? name + ' ' + (used + 1) : name;
}
/* Which of the restore folders called `name` a path is: 1 for `name` itself, n for
   "`name` n", and 0 for any other folder. */
function restoreNumber(path, name) {
  const folder = withoutTrailingSlashes(path);
  if (folder === name) return 1;
  const number = folder.startsWith(name + ' ') ? folder.slice(name.length + 1) : '';
  return /^\d{1,6}$/.test(number) ? Number(number) : 0;
}
/* The list of restore points asked for and not there yet (a quarter of an hour at most). */
function nestAskingForPoints(listed) {
  return numeric(listed.asking_at) && nowSeconds() - listed.asking_at < 900;
}
const RESTORED_UNDER_FULL_PATH = filled(
  'Inside that folder, each file is under its full old path. For example, a file from {old} is in {now} there.',
  { old: technical('/srv/photos'), now: technical('srv/photos') }
);
/* How far a running restore is (nest/client.rs restore_progress). A restore in more than
   one part has a total for each part only, so the part is named. */
function nestRestoreProgress(progress) {
  if (!numeric(progress.percent)) {
    return [];
  }
  const sizes = {
    done: bytes(progress.bytes_done),
    total: bytes(progress.total_bytes),
    percent: Math.floor(progress.percent * 100)
  };
  const lines = [meter(progress.percent * 100)];
  if (progress.parts > 1) {
    lines.push(el('p', '', filled('Part {part} of {parts}:', { part: progress.part, parts: progress.parts })));
  }
  const said =
    progress.percent < 1
      ? filled('{done} of {total} restored ({percent}%).', sizes)
      : filled('All {total} restored. Checking the files now.', sizes);
  return [...lines, el('p', '', said)];
}
/* The restore card's heading, the last restore's words and how the list of restore points
   was asked for. */
function nestRestoreHead(card, c, restore, listed) {
  const [level, heading, done] = firstOf(
    [
      [restore.state === 'running', ['running', 'Restoring', 'running']],
      [
        restore.state === 'completed' && words(restore.left_out).length > 0,
        ['warning', 'Restore completed in part', 'in_part']
      ],
      [restore.state === 'completed', ['pass', 'Restore completed', 'completed']],
      [restore.state === 'failed', ['fail', 'Restore failed', 'failed']]
    ],
    ['neutral', 'No restore yet', 'none']
  );
  card.id = nestCardId('restore', c);
  card.append(cardHeading('Restore files', marked(badge(level, heading), 'restore:' + done)));
  if (restore.message) {
    card.append(el('p', restore.state === 'failed' ? 'reason' : '', restore.message));
  }
  if (restore.state === 'running') {
    card.append(...nestRestoreProgress(object(restore.progress)));
  }
  // Setup's own restore ("original") puts each folder back in its place instead.
  if (restore.state === 'completed' && restore.original !== true) {
    card.append(hint(RESTORED_UNDER_FULL_PATH));
  }
  // The list job's own words, so a failed look (the nest offline) is said on the page.
  if (nestAskingForPoints(listed)) {
    card.append(el('p', '', 'Asking the nest for its list of backups…'));
  } else if (text(listed.error) && (listed.error_at || 0) >= (listed.at || 0)) {
    card.append(
      el(
        'p',
        'reason',
        filled('Couldn’t get the list of backups from the nest. {error}', { error: text(listed.error) })
      )
    );
  }
}
/* The list of restore points to choose from; "Choose a backup" first when the one chosen
   before is gone. */
function nestRestorePicker(points, gone) {
  const pick = el('select');
  if (gone) {
    const none = el('option', '', 'Choose a backup');
    none.value = '';
    pick.append(none);
  }
  for (const p of points) {
    // Its size, whether it was made since this server was paired with the nest (a rebuilt
    // server's new points from the old one's), and a date ahead of the clock, which is
    // listed last and never taken for the newest.
    const option = el(
      'option',
      '',
      joined([
        new Date(p.time).toLocaleString(),
        listed(words(p.paths), 'plain'),
        pointSize(p),
        p.since_pairing === false ? 'from before your server was connected' : '',
        p.since_pairing === true ? 'since your server was connected' : '',
        p.future === true ? 'dated in the future, check your server’s clock' : ''
      ])
    );
    option.value = p.id;
    pick.append(option);
  }
  return pick;
}
/* Said when the restore point chosen before is no longer at the nest. */
function nestGoneSaid(gone) {
  const goneSaid = el(
    'p',
    'reason',
    gone
      ? filled(
          'The backup you chose, from {date}, is no longer at the nest. The nest’s clean-up of old backups deleted it. Choose another backup.',
          { date: new Date(gone.time).toLocaleString() }
        )
      : ''
  );
  goneSaid.hidden = !gone;
  return goneSaid;
}
function nestRestoreCard(c) {
  const card = el('article', 'card');
  const restore = object(c.restore);
  const listed = object(c.snapshots);
  const points = list(listed.snapshots);
  nestRestoreHead(card, c, restore, listed);
  const look = button(
    points.length ? 'Refresh backup list' : 'Show the backups',
    () => void askFor(c, 'nest-snapshots'),
    'button small secondary'
  );
  if (!points.length) {
    card.append(el('p', '', 'Restored files go into a new folder, so nothing on your server is overwritten.'), look);
    return card;
  }
  const nest = text(c.id),
    picked = NEST.restorePick[nest];
  // A restore point chosen here that the nest no longer lists (its tidy-up removed it): said,
  // and Restore waits for another one to be chosen, never the newest in its place.
  const gone = picked && !points.some(p => p.id === picked.id) ? picked : null;
  const pick = nestRestorePicker(points, gone);
  pick.value = gone ? '' : text(picked?.id, points[0].id);
  const chosen = () => points.find(p => p.id === pick.value) || null;
  const goneSaid = nestGoneSaid(gone);
  const refused = NEST.said['nest-restore ' + nest];
  // What is chosen for each restore point, kept for it; anything chosen holds the point.
  const draftOf = point =>
    (NEST.restoreDraft[nest + ' ' + point.id] ??= { unticked: [], everything: false, target: null });
  const hold = point => {
    NEST.restorePick[nest] = { id: point.id, time: point.time };
  };
  const radio = (value, words) => {
    const input = inputOf('radio', value, { name: 'nest-restore-what-' + nest });
    const label = el('label', 'check', words);
    label.prepend(input);
    return [input, label];
  };
  const [folders, foldersLabel] = radio('folders', 'Only the folders ticked below');
  const [everything, everythingLabel] = radio('everything', 'Everything in this backup');
  const what = el('div', 'checks');
  what.append(foldersLabel, everythingLabel);
  const only = el('div', 'checks');
  const target = inputOf('text', '');
  const choice = el('div');
  choice.append(el('p', '', 'What to restore'), what, only, field('Into this new folder', target));
  let boxes = [];
  const drawChoice = () => {
    const point = chosen();
    choice.hidden = !point;
    if (!point) {
      return;
    }
    const draft = draftOf(point);
    folders.checked = !draft.everything;
    everything.checked = draft.everything;
    boxes = words(point.paths).map(path => {
      const box = inputOf('checkbox', path);
      box.checked = !draft.unticked.includes(path);
      box.disabled = draft.everything;
      box.addEventListener('change', () => {
        draft.unticked = box.checked ? draft.unticked.filter(p => p !== path) : [...draft.unticked, path];
        hold(point);
      });
      const label = el('label', 'check', path);
      label.prepend(box);
      return label;
    });
    only.replaceChildren(...boxes);
    target.value = draft.target ?? restoreTarget(point, restore.target);
  };
  const choose = whole => {
    const point = chosen();
    draftOf(point).everything = whole;
    hold(point);
    drawChoice();
  };
  folders.addEventListener('change', () => choose(false));
  everything.addEventListener('change', () => choose(true));
  target.addEventListener('input', () => {
    draftOf(chosen()).target = target.value;
    hold(chosen());
  });
  const go = button(
    'Restore into the new folder',
    () => {
      const point = chosen();
      if (!point) {
        toast('Choose a backup first.');
        return;
      }
      const draft = draftOf(point);
      const paths = words(point.paths).filter(p => !draft.unticked.includes(p));
      // The whole restore point only when it was chosen, never because every folder is
      // ticked; and never an empty list, which the server refuses.
      if (!draft.everything && !paths.length) {
        toast('Tick at least one folder to restore, or choose Everything in this backup.');
        return;
      }
      const asked = { snapshot: point.id, target: target.value };
      void askFor(
        c,
        'nest-restore',
        draft.everything ? { ...asked, paths: [], everything: true } : { ...asked, paths }
      );
    },
    'button small'
  );
  keyed(go, 'nest-restore-go');
  const offer = () => {
    go.disabled = restore.state === 'running' || !chosen();
  };
  drawChoice();
  offer();
  // "Bring back one file" is drawn again for the point now chosen: what it listed for the
  // point chosen before is not shown under this one.
  const browseFor = () => (chosen() ? nestBrowseBox(c, chosen, target) : el('div'));
  let browse = browseFor();
  pick.addEventListener('change', () => {
    const point = chosen();
    if (point) {
      hold(point);
    }
    goneSaid.hidden = !gone || Boolean(point);
    drawChoice();
    offer();
    const again = browseFor();
    browse.replaceWith(again);
    browse = again;
  });
  card.append(
    ...(refused ? [el('p', 'reason', refused)] : []),
    field('Backup to restore from', pick),
    goneSaid,
    choice,
    go,
    look,
    browse
  );
  return card;
}
/* The new folder a file brought back goes into: the restore's folder with the file's
   name added, so a second file never meets a folder that is no longer empty (a restore
   only goes into a new or empty folder, client.rs restore_target). */
function fileTarget(folder, name) {
  const plain = text(name)
    .replace(/[^A-Za-z0-9._-]+/g, '-')
    .replace(/^[.-]+/, '')
    .slice(0, 60);
  return withoutTrailingSlashes(text(folder)) + '-' + (plain || 'file');
}
/* The path without the slashes at its end. A loop does this in one pass, where a regular
   expression would try again from every slash in a long run of them. */
function withoutTrailingSlashes(path) {
  let end = path.length;
  while (end > 0 && path[end - 1] === '/') {
    end -= 1;
  }
  return path.slice(0, end);
}
/* The folder being looked through, with a button to the folder above it (never above a
   backed-up folder) and one to each other backed-up folder. */
function nestBrowseCrumbs(seen, tops, into) {
  const atTop = tops.includes(seen.path) || seen.path === '/';
  const crumbs = el('div', 'dialog-actions');
  crumbs.append(el('strong', '', text(seen.path)));
  if (!atTop) {
    crumbs.append(button('Up', () => into(seen.path.replace(/\/[^/]*$/, '') || '/'), 'button small secondary'));
  }
  if (tops.length > 1) {
    for (const top of tops.filter(t => t !== seen.path)) {
      crumbs.append(button(top, () => into(top), 'text-button'));
    }
  }
  return crumbs;
}
/* The request that brings back a file of the folder listed: from the restore point that
   listing is of (the browse job writes which), and only while it is still the point chosen
   above; null otherwise, so a file is never brought back from another point than the one
   shown. */
function bringBackRequest(chosenId, seen, folder, entry) {
  const listed = text(object(seen).snapshot);
  if (!listed || listed !== chosenId) {
    return null;
  }
  return { snapshot: listed, target: fileTarget(folder, object(entry).name), paths: [text(object(entry).path)] };
}
/* One row of the folder's list: a folder opens, and a file has a button that brings it back. */
function nestBrowseEntry(c, chosen, seen, target, entry, into) {
  const row = el('div', 'dialog-actions');
  if (entry.type === 'dir') {
    row.append(button(text(entry.name) + '/', () => into(text(entry.path)), 'text-button'));
    return row;
  }
  row.append(
    el('span', '', joined([text(entry.name), numeric(entry.size) ? bytes(entry.size) : ''])),
    keyed(
      button(
        'Bring back a copy',
        () => {
          const asked = bringBackRequest(text(chosen()?.id), seen, target.value, entry);
          if (asked) {
            void askFor(c, 'nest-restore', asked);
          } else {
            toast('You chose a different backup. Look inside that one first.');
          }
        },
        'button small'
      ),
      'nest-bring-back:' + text(entry.path)
    )
  );
  return row;
}
/* "Bring back one file" (docs/family-sharing-design.md idea 4): a restore point looked through one
   folder at a time (the browse job, client.rs browse), and one file brought back into the
   new folder, like a whole restore, so nothing is overwritten. `chosen` gives the restore
   point chosen now. */
function nestBrowseBox(c, chosen, target) {
  const point = chosen();
  const seen = object(c.browse);
  const box = el('details');
  box.open = seen.snapshot === point.id && Boolean(seen.path);
  const tops = words(point.paths);
  const into = path => void askFor(c, 'nest-browse', { snapshot: point.id, path });
  box.append(el('summary', '', 'Bring back one file'));
  if (seen.snapshot !== point.id || !seen.path) {
    box.append(
      hint('Look through this backup folder by folder, and bring back only what you need.'),
      keyed(
        button('Look inside', () => into(tops[0] || '/'), 'button small secondary'),
        'nest-look-inside'
      )
    );
    return box;
  }
  if (seen.running) {
    box.append(el('p', '', filled('Looking inside {folder}…', { folder: technical(text(seen.path)) })));
    return box;
  }
  box.append(nestBrowseCrumbs(seen, tops, into));
  // A look that was cut off carries only the message the page wrote (page.rs
  // settle_cut_off_jobs), and no list: it never says the folder is empty.
  if (seen.error || seen.message) {
    box.append(
      el('p', 'reason', filled('Couldn’t open this folder. {error}', { error: text(seen.error || seen.message) })),
      button('Refresh folder', () => into(seen.path), 'button small secondary')
    );
    return box;
  }
  const entries = list(seen.entries);
  if (!entries.length) {
    box.append(el('p', '', 'Nothing in this folder.'));
  }
  for (const entry of entries) {
    box.append(nestBrowseEntry(c, chosen, seen, target, entry, into));
  }
  if (seen.cut) {
    box.append(hint('Only the first 2,000 are listed here. Restore the whole folder to see every file.'));
  }
  box.append(
    hint(
      'Each file you bring back goes into a new folder of its own, next to the folder named above, with the file’s name added. Inside, it keeps its full path. Nothing is overwritten.'
    )
  );
  return box;
}
/* Where the kit is kept (kit.json): [badge level, badge words, the sentence]. */
const KIT_KEPT = {
  paper: ['On paper', 'You said on {when} that you keep it on paper. Keep it away from your server.'],
  password_manager: [
    'In a password manager',
    'You said on {when} that you keep it in a password manager. Keep it away from your server.'
  ],
  used_to_restore: [
    'You have it',
    'Your server was restored with it on {when}, so you have it. Keep it away from your server.'
  ]
};
const KIT_KEPT_ANYHOW = ['You have it', 'You said on {when} that you keep it. Keep it away from your server.'];
/* How to save the kit, said while no copy of it is known to be kept. */
const KIT_HOW =
  'Save it on a USB key below. Or keep it on paper or in a password manager, and press the button that says so. Until then, an alert reminds you.';
function nestKitState(kit) {
  if (numeric(kit.saved_at)) {
    return ['pass', 'Saved on a USB key', filled('Saved on a USB key {when}.', { when: when(kit.saved_at) }), 'saved'];
  }
  if (numeric(kit.kept_elsewhere_at)) {
    const [label, said] = KIT_KEPT[kit.how] || KIT_KEPT_ANYHOW;
    return ['pass', label, filled(said, { when: when(kit.kept_elsewhere_at) }), 'kept'];
  }
  if (numeric(kit.outdated_at)) {
    return [
      'warning',
      'Out of date',
      [
        filled(
          'The Recovery Kit you saved on {when} is from before you connected again, so it opens only your old space. Save a new kit for your current space.',
          { when: when(kit.outdated_at) }
        ),
        KIT_HOW
      ].join(' '),
      'outdated'
    ];
  }
  return ['warning', 'Not saved yet', ['No copy of the Recovery Kit is saved yet.', KIT_HOW].join(' '), 'not_saved'];
}
function nestKitCard(c) {
  const card = el('article', 'card');
  const saved = object(c.kit);
  card.id = nestCardId('kit', c);
  const [level, label, said, keptHow] = nestKitState(saved);
  card.append(cardHeading('Recovery Kit', marked(badge(level, label), 'kit:' + keptHow)));
  card.append(
    el(
      'p',
      '',
      'If your server is ever lost, a new one gets your backups back with this kit. Anyone who has the kit can open your backups, so keep it away from your server: in a password manager, on paper, or encrypted on a USB key.'
    )
  );
  card.append(el('p', level === 'pass' ? '' : 'reason', said));
  // The only way to answer Needs attention's "No Recovery Kit is saved" for a kit kept off
  // a USB key (nest/page.rs kit_kept).
  const kept = el('div', 'dialog-actions');
  kept.append(
    keyed(
      button('I keep it on paper', () => void askFor(c, 'nest-kit-kept', { how: 'paper' }), 'button small secondary'),
      'nest-kit-paper'
    ),
    keyed(
      button(
        'I keep it in a password manager',
        () => void askFor(c, 'nest-kit-kept', { how: 'password_manager' }),
        'button small secondary'
      ),
      'nest-kit-manager'
    )
  );
  card.append(kept);
  if (NEST.kit?.nest === text(c.id)) {
    card.append(
      ...copyBox(NEST.kit.text),
      hint('Anyone who has this Recovery Kit can open your backups. Don’t send it by email.')
    );
  } else {
    card.append(
      button(
        'Show the Recovery Kit',
        () => void askFor(c, 'nest-kit-text', {}, a => (NEST.kit = { nest: text(c.id), text: a.kit })),
        'button small secondary'
      )
    );
  }
  card.append(el('h4', '', 'Save it on a USB key'));
  // The kit is saved by a job (it may mount the key first): its result, as the job said it.
  const result = object(c.kit_result);
  if (result.state === 'running') {
    card.append(el('p', '', 'Saving the kit on the USB key…'));
    return card;
  }
  if (result.state === 'failed' || result.state === 'completed') {
    card.append(el('p', result.state === 'failed' ? 'reason' : '', text(result.message)));
  }
  const keys = NEST.keys;
  if (!keys) {
    card.append(
      button(
        'Look for USB keys',
        () => void nestAsk('nest-kit-drives', {}, a => (NEST.keys = list(a.drives))),
        'button small secondary'
      )
    );
    return card;
  }
  if (!keys.length) {
    card.append(
      empty('No USB key is plugged in. Plug one in, then press Refresh USB keys.'),
      button(
        'Refresh USB keys',
        () => void nestAsk('nest-kit-drives', {}, a => (NEST.keys = list(a.drives))),
        'button small secondary'
      )
    );
    return card;
  }
  const pick = el('select');
  for (const k of keys) {
    const option = el(
      'option',
      '',
      joined([text(k.label, k.path), bytes(k.size), k.has_kit ? 'has a Recovery Kit already' : ''])
    );
    option.value = k.path;
    pick.append(option);
  }
  const pass = inputOf('password', '', { autocomplete: 'new-password', minLength: 12 });
  const again = inputOf('password', '', { autocomplete: 'new-password', minLength: 12 });
  card.append(
    field('USB key', pick),
    field(
      'Passphrase',
      pass,
      'At least 12 characters. A few words you will remember work well. Don’t use your dashboard PIN or an app password. Without the passphrase, the kit on the USB key can’t be opened.'
    ),
    field('The same passphrase again', again),
    button(
      'Save the kit on this USB key',
      () => {
        if (pass.value !== again.value) {
          toast('The two passphrases are not the same.');
          return;
        }
        void askFor(c, 'nest-kit-save', { drive: pick.value, passphrase: pass.value });
      },
      'button small'
    )
  );
  return card;
}

/* ---- the slots this server keeps ---- */
/* The size offered for a new space: a space can grow but never shrink (nest/host.rs grow), so
   it starts modest and leaves at least half of the drive's room (room_gb) free. */
const NEW_SPACE_GB = 100;
function newSpaceSize(room) {
  return room === null ? NEW_SPACE_GB : Math.max(1, Math.min(NEW_SPACE_GB, Math.floor(room / 2)));
}
function nestNewSlotCard(h) {
  const card = el('article', 'card');
  card.append(el('h3', '', 'Store a family member’s backups here'));
  const result = object(h.slot_result);
  if (result.state === 'running') {
    card.append(el('p', '', 'Making or changing a space…'));
  } else if (result.state === 'failed') {
    card.append(el('p', 'reason', text(result.message, 'The space could not be made or changed.')));
  }
  const name = inputOf('text', '', { maxLength: 40, placeholder: 'Amy' });
  // The nest refuses a size bigger than the media drive's room (room_gb).
  const room = numeric(h.room_gb) ? h.room_gb : null;
  const size = inputOf('number', newSpaceSize(room), { min: 1, max: 100000, step: 1 });
  const login = inputOf('email', '', { placeholder: 'amy@gmail.com' });
  const household = inputOf('text', text(h.household), { maxLength: 60, placeholder: 'Grandma’s house' });
  card.append(
    field('Who it is for', name),
    field(
      'Size (GB)',
      size,
      room === null
        ? 'This much room on the media drive is set aside for them now. You can make their space bigger later, but not smaller.'
        : filled(
            'This much room on the media drive is set aside for them now. You can make their space bigger later, but not smaller. Up to {room} GB fits now.',
            { room }
          )
    ),
    field('Their Tailscale login (email)', login, 'Used for the Tailscale access rule below. Optional.'),
    field('Your household’s name, as they will see it', household),
    button(
      'Make room for their backups',
      () =>
        void nestAsk('nest-slot-create', {
          name: name.value,
          quota_gb: Number(size.value) || 0,
          login: login.value.trim(),
          household: household.value
        }),
      'button small'
    )
  );
  return card;
}
/* The keep numbers a slot's tidy-up uses now: the ones saved, else the server's own
   (host.rs DEFAULT_RETENTION and retention). */
function slotRetention(slot) {
  const r = object(slot.retention);
  const n = (v, d) => (Number.isInteger(v) && v >= 0 ? Math.min(v, 1000) : d);
  return { daily: n(r.daily, 7), weekly: n(r.weekly, 4), monthly: n(r.monthly, 6) };
}
// A dry run the tidy-up acts on: for the keep numbers saved now, and this recent (host.rs
// PREVIEW_KEPT). Any other is made again by the tidy-up, so its list is no promise.
const PREVIEW_KEPT = 6 * 3600;
function nestPreview(preview, slot = {}) {
  const p = object(preview);
  if (p.error) {
    return [el('p', 'reason', p.error)];
  }
  if (!numeric(p.at)) {
    return [];
  }
  const now = slotRetention(slot),
    made = object(p.policy);
  const current = ['daily', 'weekly', 'monthly'].every(k => made[k] === now[k]) && nowSeconds() - p.at < PREVIEW_KEPT;
  if (!current) {
    return [
      hint(
        filled(
          'This list of what the clean-up deletes, from {ago}, is out of date: the numbers of backups to keep have changed since, or it is more than 6 hours old. Press Show what the next clean-up deletes to see a new one.',
          { ago: ago(p.at) }
        )
      )
    ];
  }
  const remove = list(p.remove);
  const nodes = [
    el(
      'p',
      '',
      filled('Checked {ago}. The next clean-up keeps {kept} and deletes {deleted}.', {
        ago: ago(p.at),
        kept: counted(list(p.keep).length, BACKUPS),
        deleted: counted(remove.length, BACKUPS)
      })
    )
  ];
  if (remove.length) {
    const items = el('ul', 'plain-list');
    for (const s of remove) {
      items.append(el('li', '', new Date(s.time).toLocaleString() + ' · ' + text(s.short_id)));
    }
    nodes.push(
      items,
      hint('The next clean-up deletes exactly these. It deletes no backup that arrives after this check.')
    );
  }
  // Dated after today: the tidy-up removes nothing from the slot while they are there
  // (host.rs preview_from), so they are named, never counted with the rest.
  const future = list(p.future);
  if (future.length) {
    const items = el('ul', 'plain-list');
    for (const s of future) {
      items.append(el('li', '', new Date(s.time).toLocaleString() + ' · ' + text(s.short_id)));
    }
    nodes.push(
      el('p', 'reason', 'Dated in the future'),
      items,
      hint(
        filled(
          'While these are here, the clean-up deletes nothing from this space, so that no real backup is deleted in their place. Tell {name} that their server’s clock may be wrong. FAMILY-NEST.md says how to delete them once you both know which ones they are.',
          { name: nameOr(slot.name, 'the family member') }
        )
      )
    );
  }
  return nodes;
}
/* The weekly check of a slot's backups (nest/check.rs): one part of them is read back
   each week, so the line says how far it has come; damage is said in the check's words. */
function nestSlotCheck(slot) {
  const c = object(slot.check);
  if (!c.result) {
    return [];
  }
  const [n, parts] = text(c.part).split('/').map(Number);
  const named = { when: when(c.at), n, parts, message: text(c.message), name: nameOr(slot.name, 'the family member') };
  if (c.result === 'ok') {
    // Only one section is read back each week: the line says which, never that all of it was.
    const said =
      Number.isFinite(n) && Number.isFinite(parts) && parts > 0
        ? counted(
            parts,
            {
              one: 'Last check of these backups, {when}: section {n} of {count} read back exactly as it was saved. Each week the next section is read, so all of them are read every week.',
              other:
                'Last check of these backups, {when}: section {n} of {count} read back exactly as it was saved. Each week the next section is read, so all of them are read every {count} weeks.'
            },
            named
          )
        : filled('Last check of these backups, {when}: they read back exactly as they were saved.', named);
    return [marked(el('p', '', said), 'slot-check:ok')];
  }
  if (c.result === 'damaged') {
    const box = marked(el('div', 'callout'), 'slot-check:damaged');
    box.append(
      el('strong', '', filled('Last check of these backups, {when}, found damage', named)),
      el('p', 'reason', text(c.message)),
      el(
        'p',
        '',
        filled(
          'Tell {name} today. Their server should make a fresh backup of its important folders somewhere else. Then check your media drive on the Drives page. The same section is checked again next week.',
          named
        )
      )
    );
    return [box];
  }
  return [
    marked(
      el('p', 'reason', filled('Last check of these backups, {when}: {message}', named)),
      'slot-check:' + text(c.result)
    )
  ];
}
/* When the slot last received a backup, and a warning once that is longer ago than the
   server's limit (host.rs LATE_AFTER, 3 days): the person keeping the backups hears it too
   when a family member's backups stop. */
function nestLastBackup(h, slot) {
  if (object(slot.usage).mounted === false) {
    return [];
  }
  const named = { name: nameOr(slot.name, 'the family member'), when: when(slot.last_backup) };
  const last = slot.last_backup;
  const since = numeric(last) ? last : slot.created;
  const limit = numeric(h.late_after) ? h.late_after : 3 * 86400;
  const late = numeric(since) && Date.now() / 1000 - since >= limit;
  const lines = [
    el('p', '', numeric(last) ? filled('Last backup received: {when}', named) : 'No backup received yet.')
  ];
  if (late) {
    lines.push(
      el(
        'p',
        'reason',
        filled(
          numeric(last)
            ? 'No backup from {name} since {when}. Their server may be switched off, or its backups may have stopped. Ask {name}: the Family Nest page on their dashboard says why. The backups already stored here are not affected.'
            : 'No backup from {name} yet. Their server may be switched off, or its backups may have stopped. Ask {name}: the Family Nest page on their dashboard says why.',
          named
        )
      )
    );
  }
  return lines;
}
/* How a space stands: the colour and the words of its badge. */
const SLOT_BADGES = {
  away: ['warning', 'Its drive is not connected'],
  nearly_full: ['warning', 'Nearly full'],
  ready: ['pass', 'Ready'],
  in_use: ['pass', 'In use']
};
function slotStands(slot) {
  const usage = object(slot.usage);
  return firstOf(
    [
      [usage.mounted === false, 'away'],
      [usage.nearly_full, 'nearly_full'],
      [!numeric(slot.last_backup), 'ready']
    ],
    'in_use'
  );
}
const BYTES_PER_GB = 1e9;
/* How much of a space is used, of the size its owner chose. The space is a file system of its own
   (nest/host.rs make), which keeps a few percent of that size for itself and holds a few MB
   before the first backup: a space without a backup shows only its size. */
function slotUsage(slot, stands) {
  const usage = object(slot.usage);
  const chosen = numeric(slot.quota_gb);
  if (stands === 'ready') {
    const named = { size: slotSize(slot.quota_gb), name: nameOr(slot.name, 'the family member') };
    return chosen ? [el('p', '', filled('{size} GB is set aside for {name}.', named))] : [];
  }
  const total = chosen ? slot.quota_gb * BYTES_PER_GB : usage.total;
  return nestUsage(usage, filled('{used} of {total} used', { used: bytes(usage.used), total: bytes(total) }), slot);
}
function nestSlotCard(h, slot) {
  const stands = slotStands(slot);
  const card = el('article', 'card');
  card.id = 'nest-slot-' + text(slot.id);
  card.append(cardHeading(asGiven(text(slot.name, slot.id)), marked(badge(...SLOT_BADGES[stands]), 'slot:' + stands)));
  const named = { name: nameOr(slot.name, 'the family member'), room: h.room_gb };
  if (stands === 'away') {
    card.append(
      el(
        'p',
        'reason',
        filled(
          'The drive that holds this space is not connected, so no backup from {name} can arrive. Check the media drive on the Drives page, or restart your server.',
          named
        )
      )
    );
  }
  if (slot.copy_on_write) {
    // A new slot of the same size must fit beside this one (room_gb), or the advice
    // could not be followed.
    const fits = !numeric(h.room_gb) || !numeric(slot.quota_gb) || h.room_gb >= slot.quota_gb;
    card.append(
      el(
        'p',
        'reason',
        filled(
          fits
            ? 'An older NekoServer made this space and left it set to copy-on-write on this Btrfs drive. Once other files fill the drive, its backups can fail. Make a new space for {name}, send them its invite, and delete this one once their backups reach the new one.'
            : 'An older NekoServer made this space and left it set to copy-on-write on this Btrfs drive. Once other files fill the drive, its backups can fail. A new space of the same size does not fit beside it now ({room} GB free). Free up room on the drive, then make a new space for {name}. Or delete this space and make it again, but its backups are then lost. Either way, send {name} the new space’s invite to paste under Use a new invite. Until then, their backups fail.',
          named
        )
      )
    );
  }
  card.append(...slotUsage(slot, stands), ...nestLastBackup(h, slot));
  if (slot.invite_waiting) {
    card.append(
      el('p', '', 'The invite is ready. It is shown once, then deleted from your server.'),
      button(
        'Show the invite',
        () => void nestAsk('nest-invite', { slot: slot.id }, a => (NEST.invite = { slot: slot.id, text: a.invite })),
        'button small'
      )
    );
  }
  if (NEST.invite?.slot === slot.id) {
    card.append(
      ...copyBox(NEST.invite.text),
      hint(
        filled(
          'Send it to {name} through a private message (Signal, WhatsApp), not email. The invite opens their backups.',
          named
        )
      )
    );
  }
  const r = object(slot.retention);
  const daily = inputOf('number', r.daily ?? 7, { min: 0, max: 1000 });
  const weekly = inputOf('number', r.weekly ?? 4, { min: 0, max: 1000 });
  const monthly = inputOf('number', r.monthly ?? 6, { min: 0, max: 1000 });
  const keep = el('div', 'field-row');
  keep.append(field('Daily', daily), field('Weekly', weekly), field('Monthly', monthly));
  card.append(
    el('h4', '', 'How many old backups to keep'),
    keep,
    button(
      'Save these numbers',
      () =>
        void nestAsk('nest-retention', {
          slot: slot.id,
          daily: Number(daily.value),
          weekly: Number(weekly.value),
          monthly: Number(monthly.value)
        }),
      'button small secondary'
    ),
    button(
      'Show what the next clean-up deletes',
      () => {
        NEST.previewing[slot.id] = nowSeconds() - 1;
        void nestAsk('nest-preview', { slot: slot.id });
      },
      'button small secondary'
    ),
    ...nestPreview(slot.preview, slot)
  );
  const done = object(slot.maintenance);
  if (done.result) {
    // Removed nothing because of restore points dated in the future: said as a warning.
    const stopped = done.result === 'failed' || numeric(object(done.future).count);
    card.append(
      el(
        'p',
        stopped ? 'reason' : '',
        filled('Last clean-up of old backups ({ago}): {message}', { ago: ago(done.at), message: text(done.message) })
      )
    );
  }
  card.append(...nestSlotCheck(slot));
  card.append(nestReachHelp(h, slot), nestSlotChange(slot, h.room_gb));
  return card;
}
/* Whether key expiry is known to be switched off for one of the nest's Tailscale machines, by
   its suffix: signed in, with no day its sign-in ends (collect.rs login_state). */
function keyExpiryOff(suffix) {
  const machine = list(object(state.status?.nest).machines).find(m => m.suffix === suffix);
  const login = object(machine?.login);
  return login.state === TAILSCALE_RUNNING && login.days_left === null;
}
/* A Tailscale machine of the server's own (docs/family-sharing-design.md, ideas 1 and 6): signed
   in once by the owner, it is what family members are given. Shared with them, it lets
   them reach what it offers and nothing else of this server, with no access rule. `w`:
   its words (NEST_MACHINE, libraryMachine). */
function machineCard(m, w) {
  const card = el('article', 'card');
  const on = m.state === 'on';
  card.append(cardHeading(w.title, badge(on ? 'pass' : 'warning', on ? 'Signed in' : 'Not signed in')));
  if (on) {
    card.append(
      el('p', '', filled(w.on, { machine: text(m.name) ? technical(text(m.name)) : 'its own Tailscale machine' })),
      ...(m.address
        ? [hint(filled('Its Tailscale address is {address}.', { address: technical(text(m.address)) }))]
        : []),
      hint(
        keyExpiryOff(w.suffix)
          ? 'Its key expiry is switched off, so it stays signed in.'
          : 'In the Tailscale admin console, under Machines, open its menu and choose Disable key expiry, so it stays signed in.'
      )
    );
    return card;
  }
  if (m.state === 'off' || m.state === 'starting') {
    card.append(el('p', '', m.state === 'off' ? filled(w.off, { command: technical(SETUP_COMMAND) }) : w.starting));
    return card;
  }
  card.append(el('p', '', w.why));
  if (m.link) {
    card.append(
      hint('Open the link, sign in with the Tailscale account your server uses, and press Connect.'),
      outsideLink(w.signIn, text(m.link))
    );
  } else {
    card.append(keyed(button(w.signIn, w.ask, 'button small'), w.op));
  }
  return card;
}
const NEST_MACHINE = {
  suffix: 'nest',
  title: 'The nest on Tailscale',
  signIn: 'Sign the nest in to Tailscale',
  op: 'nest-machine-sign-in',
  ask: () => void nestAsk('nest-machine-sign-in'),
  on: 'Family members reach this nest at {machine}, a Tailscale machine of its own that runs only the backup service. New invites name it. Share it with each family member: their space below says how.',
  why: 'Give the nest its own Tailscale machine. You only do this once. Family members then get that machine, which runs only the backup service. Nothing else on your server is shared, and no access rule is needed.',
  off: 'The nest’s Tailscale machine did not answer just now. Reload this page in a minute. If it still does not answer, run setup again on your server: {command}',
  starting: 'The nest’s Tailscale machine is starting. Reload this page in a minute.'
};
function nestMachineCard(h) {
  return machineCard(object(h.machine), NEST_MACHINE);
}
/* Tailscale's admin console, where the nest's owner shares this server and adds the rule. */
const TAILSCALE_MACHINES = 'https://login.tailscale.com/admin/machines';
const TAILSCALE_ACCESS = 'https://login.tailscale.com/admin/acls/file';
/* A server's name as Tailscale's Machines list shows it: "nekotest", not its full
   address "nekotest.tail4772a4.ts.net". */
function machineName(name) {
  return text(name).split('.')[0];
}
/* A slot invited at the nest's own machine: one step, share that machine. With a strict
   Tailscale policy (only your own devices by default), one rule is still needed: it is
   folded away below, with its Copy button. */
function nestMachineShareHelp(slot, machine) {
  const named = {
    name: nameOr(slot.name, 'the family member'),
    machine: text(machine.name) ? technical(text(machine.name)) : 'the nest machine',
    login: technical(text(slot.login))
  };
  const box = marked(el('details'), 'reach:nest-machine');
  // The help stays open until backups have come in; no usage counts as none.
  box.open = (Number(object(slot.usage).used) || 0) <= 64e6;
  const rule = el('details');
  rule.append(
    el('summary', '', 'Only if your Tailscale policy is strict'),
    hint(
      'A new Tailscale account lets people reach the machines shared with them, so you need to do nothing here. If you changed your policy so that people you share with reach only what a rule allows, add this rule in Access controls:'
    ),
    commandBox(text(slot.policy)),
    outsideLink('Open Access controls', TAILSCALE_ACCESS)
  );
  box.append(
    el('summary', '', filled('Let {name} reach this nest (Tailscale)', named)),
    el(
      'p',
      '',
      filled(
        text(slot.login)
          ? 'Share {machine} with {name}: in Machines, find {machine}, open its ⋯ menu, choose Share…, and send the share to {login}. They must accept it in their own Tailscale account. The nest machine runs only the backup service, so nothing else on your server is shared.'
          : 'Share {machine} with {name}: in Machines, find {machine}, open its ⋯ menu, choose Share…, and send the share to their Tailscale login (their email address). They must accept it in their own Tailscale account. The nest machine runs only the backup service, so nothing else on your server is shared.',
        named
      )
    ),
    outsideLink('Open Machines', TAILSCALE_MACHINES),
    // The rule names the machine's address, known only while it is on.
    machine.state === 'on' ? rule : ''
  );
  return box;
}
function outsideLink(label, address) {
  const a = el('a', 'open-link', label + ' ↗');
  a.href = address;
  a.target = '_blank';
  a.rel = 'noopener noreferrer';
  return a;
}
/* How the family member reaches this server over Tailscale, in this slot's own names. A
   slot made before the nest had a machine of its own names this whole server: the share
   (their Tailscale login, and that they must accept it), the access rule (with its Copy
   button), and what the share opens under Tailscale's default policy. Open until backups
   have come in, then folded away. */
/* The made-up login the nest's access rule names when no login was given (nest/host.rs
 * policy): the hint quotes it as it is in the rule, so it is never reworded or translated. */
const POLICY_PLACEHOLDER = 'family-member@example.com';
function nestReachHelp(h, slot) {
  const machine = object(h.machine);
  // A slot invited at the nest machine keeps its one step while that machine is not on for
  // a moment: sharing this whole server instead would not reach it anyway.
  if (slot.own_machine === true) {
    return nestMachineShareHelp(slot, machine);
  }
  const login = text(slot.login);
  const named = {
    name: nameOr(slot.name, 'the family member'),
    server: h.host_name ? technical(machineName(h.host_name)) : 'your server',
    login: technical(login),
    placeholder: technical(POLICY_PLACEHOLDER)
  };
  const box = marked(el('details'), 'reach:server');
  // An empty slot shows some 18 MB (its file system): open until backups have come in.
  box.open = (Number(object(slot.usage).used) || 0) <= 64e6;
  box.append(
    el('summary', '', filled('Let {name} reach your server (Tailscale)', named)),
    hint(
      filled(
        'Two steps in Tailscale’s admin console. You only do this once. If {name} uses your own Tailscale account, skip step 1.',
        named
      )
    ),
    el(
      'p',
      '',
      filled(
        login
          ? '1. Share your server with {name}: in Machines, find {server}, open its ⋯ menu, choose Share…, and send the share to {login}. They must accept it in their own Tailscale account, or their server can’t see yours.'
          : '1. Share your server with {name}: in Machines, find {server}, open its ⋯ menu, choose Share…, and send the share to their Tailscale login (their email address). They must accept it in their own Tailscale account, or their server can’t see yours.',
        named
      )
    ),
    outsideLink('Open Machines', TAILSCALE_MACHINES),
    el(
      'p',
      '',
      '2. In Access controls, add this rule to the policy file, then save. Put it inside the "grants" list, or make it that list if there is none:'
    ),
    commandBox(text(slot.policy)),
    outsideLink('Open Access controls', TAILSCALE_ACCESS),
    el(
      'p',
      'reason',
      filled(
        'The rule limits {name} to the backup service only if your Tailscale policy is strict. A new Tailscale account lets everyone you share your server with reach every app’s sign-in page too. The dashboard stays closed to them. To share only the backup service, make a new space for {name}. Its invite names the nest’s own machine. Send them that invite, and delete this space once their backups reach the new one.',
        named
      )
    )
  );
  if (!login) {
    box.append(
      el(
        'p',
        'reason',
        filled(
          'You didn’t give a Tailscale login for {name}. In the rule, put their Tailscale email address in place of {placeholder}.',
          named
        )
      )
    );
  }
  return box;
}
/* Make a slot bigger, or remove it with its backups (the name typed to confirm). */
function nestSlotChange(slot, room) {
  const box = el('details');
  const more = numeric(room) ? Math.max(1, Math.min(100, room)) : 100;
  const grown = inputOf('number', (Number(slot.quota_gb) || 0) + more, {
    min: (Number(slot.quota_gb) || 0) + 1,
    max: 100000,
    step: 1
  });
  const confirm = inputOf('text', '', { maxLength: 40, placeholder: text(slot.name) });
  const named = { name: nameOr(slot.name, 'the family member'), size: slotSize(slot.quota_gb), room };
  box.append(
    el('summary', '', 'Change size or delete'),
    field(
      filled('New size (GB), now {size} GB', named),
      grown,
      filled(
        numeric(room)
          ? 'A space can only grow. Tell {name} the new size, so they can enter it in their own settings. Up to {room} GB more fits now.'
          : 'A space can only grow. Tell {name} the new size, so they can enter it in their own settings.',
        named
      )
    ),
    button(
      'Make it bigger',
      () => void nestAsk('nest-slot-change', { slot: slot.id, change: 'grow', quota_gb: Number(grown.value) || 0 }),
      'button small secondary'
    ),
    field(
      filledNodes('Type “{name}” to delete their backups', { name: asGiven(text(slot.name)) }),
      confirm,
      'This deletes every backup in it, and their login stops working. You can’t undo this.'
    ),
    button(
      text(slot.name) ? filled('Delete {name}’s space and backups', named) : 'Delete this space and its backups',
      () => void nestAsk('nest-slot-change', { slot: slot.id, change: 'remove', confirm: confirm.value.trim() }),
      'button small danger'
    )
  );
  return box;
}
function nestHostCard(h) {
  const card = el('article', 'card');
  card.append(cardHeading('When old backups are deleted', badge('neutral', 'Daily')));
  const time = inputOf('time', text(h.maintenance_time, '13:00'));
  card.append(
    el(
      'p',
      '',
      'Old backups are deleted once a day, never while a backup is coming in. Family backups run at night unless changed, so the afternoon is free.'
    ),
    field('Every day at', time, 'By your server’s clock.'),
    button(
      'Save time',
      () => void nestAsk('nest-host-settings', { maintenance_time: time.value }),
      'button small secondary'
    ),
    button('Delete old backups now', () => void nestAsk('nest-maintain'), 'button small secondary'),
    hint('Deletes the backups beyond the numbers to keep, in every space.')
  );
  const named = {
    now: technical(text(h.address_changed)),
    was: technical(text(h.address)),
    command: technical(SETUP_COMMAND),
    host: technical(text(h.host_name)),
    port: technical(String(h.port))
  };
  if (text(h.address_changed)) {
    card.append(
      el(
        'p',
        'reason',
        filled(
          'Your server’s Tailscale address is now {now}, not {was}, so family members can’t reach their backups. Run setup again on your server: it moves the backup service to the new address, and the family members’ servers follow by themselves. The command: {command}',
          named
        )
      )
    );
  }
  if (h.address) {
    card.append(
      hint(
        filled(
          h.host_name
            ? 'Family members reach your server at {was} ({host}), port {port}, over Tailscale only.'
            : 'Family members reach your server at {was}, port {port}, over Tailscale only.',
          named
        )
      )
    );
  }
  return card;
}
/* ---- the family library (docs/family-sharing-design.md idea 6) ----
   Films, shows and music shared with family by streaming, through a Tailscale machine of
   the server's own that offers only the players (nest/library.rs). Nothing is shared
   until the owner chooses it. */
const LIBRARY_APPS = { jellyfin: 'Jellyfin', navidrome: 'Navidrome', seerr: 'Seerr' };
const LIBRARY_WAYS = [
  ['picked', 'Only the films and shows I pick (nothing until I pick some)'],
  ['except', 'Everything in the ticked libraries, except the ones I untick'],
  ['all', 'Everything in the ticked libraries, also what is added later']
];
const LIBRARY_QUALITY = [
  [0, 'Full quality'],
  [20, 'High (up to 20 Mbps)'],
  [8, 'Medium (up to 8 Mbps)'],
  [4, 'Low (up to 4 Mbps)']
];
async function lookAtLibrary() {
  NEST.libraryAsked = true;
  const answer = await postControl('nest-library');
  NEST.library = answer.ok ? answer.library : { refused: controlMessage(answer) };
  renderNest();
}
function libraryAsk(op, body = {}, after = null) {
  return nestAsk(op, body, after, lookAtLibrary);
}
function selectOf(options, value) {
  const pick = el('select');
  for (const [v, name] of options) {
    const option = el('option', '', name);
    option.value = String(v);
    pick.append(option);
  }
  pick.value = String(value);
  return pick;
}
/* The library machine's card: its sign-in, as the nest's. */
function libraryMachineCard(lib) {
  const offered = list(lib.apps).map(a => LIBRARY_APPS[a.app] || text(a.app));
  const names = listed(offered);
  return machineCard(object(lib.machine), {
    suffix: 'library',
    title: 'The library on Tailscale',
    signIn: 'Sign the library in to Tailscale',
    op: 'nest-library-sign-in',
    ask: () => void libraryAsk('nest-library-sign-in'),
    on: filled(
      'Family members stream from {machine}, a Tailscale machine of its own that offers only {apps}. Share it with each family member: their card says how.',
      { apps: names }
    ),
    why: filled(
      'Give the library its own Tailscale machine. You only do this once. Family members then get that machine, which offers only {apps}. Nothing else on your server is shared.',
      { apps: names }
    ),
    off: 'The library’s Tailscale machine did not answer just now. Reload this page in a minute. If it still does not answer, run setup again on your server: {command}',
    starting: 'The library’s Tailscale machine is starting. Reload this page in a minute.'
  });
}
/* The libraries to tick, Jellyfin's and Navidrome's, with the member's own (`mine`)
   ticked: the box, and a function that gives the ticked ones ("jellyfin:<id>"). An app
   that did not answer when the page looked lists only the member's own, so Save never
   takes them away; the server refuses while that app still does not answer. */
function libraryTicks(lib, mine = []) {
  const box = el('div', 'checks');
  const ticks = [];
  const chosen = new Set(mine.map(l => text(l.app) + ':' + text(l.id)));
  for (const app of ['jellyfin', 'navidrome']) {
    const silent = object(object(lib.choices).unanswered)[app];
    for (const l of silent ? mine.filter(m => m.app === app) : list(object(lib.choices)[app])) {
      const tick = inputOf('checkbox', app + ':' + text(l.id));
      tick.checked = chosen.has(tick.value);
      ticks.push(tick);
      const label = el('label', 'check', text(l.name) + ' (' + LIBRARY_APPS[app] + ')');
      label.prepend(tick);
      box.append(label);
    }
  }
  return [box, () => ticks.filter(t => t.checked).map(t => t.value)];
}
/* The choices a family member is given, as a form: the libraries, which titles, how many
   streams and at what quality, and how much they may ask for in Seerr. */
function libraryChoices(lib, m = {}) {
  const [ticks, ticked] = libraryTicks(lib, list(m.libraries));
  const way = selectOf(LIBRARY_WAYS, text(m.way, 'picked'));
  const streams = selectOf(
    [1, 2, 3, 4, 5].map(n => [n, counted(n, { one: '{count} device', other: '{count} devices' })]),
    numeric(m.streams) ? m.streams : 2
  );
  const quality = selectOf(LIBRARY_QUALITY, numeric(m.quality_mbps) ? m.quality_mbps : 8);
  const movies = inputOf('number', numeric(m.movies_week) ? m.movies_week : 5, { min: 1, max: 50, step: 1 });
  const seasons = inputOf('number', numeric(m.seasons_week) ? m.seasons_week : 5, { min: 1, max: 50, step: 1 });
  const nodes = [
    field('Libraries', ticks, 'Music in Navidrome is shared a whole library at a time.'),
    field('Which films and shows', way),
    field(
      'Devices signed in at once',
      streams,
      'Jellyfin counts devices signed in, not films playing. Signing in to Seerr counts too. Each film playing uses some of your home’s upload speed.'
    ),
    field('Quality', quality, 'A lower quality lets more streams fit in your upload speed.')
  ];
  if (lib.seerr === true) {
    nodes.push(
      field('Films they may ask for, a week', movies, 'In Seerr. You approve every request.'),
      field('Seasons of shows they may ask for, a week', seasons)
    );
  }
  const values = () => ({
    libraries: ticked(),
    way: way.value,
    streams: Number(streams.value),
    quality_mbps: Number(quality.value),
    movies_week: Number(movies.value) || 0,
    seasons_week: Number(seasons.value) || 0
  });
  return { nodes, values };
}
function libraryAddCard(lib) {
  const card = el('article', 'card');
  card.append(cardHeading('Add a family member', badge('neutral', 'New')));
  const name = inputOf('text', '', { maxLength: 40 });
  const email = inputOf('email', '', { maxLength: 100 });
  const form = libraryChoices(lib);
  card.append(
    el(
      'p',
      '',
      'They’ll stream from your server using their own login, in Jellyfin and in their music app. Their history and favourites stay separate from yours. Nothing is copied to them, and you can stop sharing at any time. This is separate from storing their backups.'
    ),
    field('Their name', keyed(name, 'library-add-name'), 'Their login is made from it.'),
    field(
      'Their Tailscale login (email)',
      keyed(email, 'library-add-email'),
      'You share the library machine with this email. Optional.'
    ),
    ...form.nodes,
    keyed(
      button(
        'Add the family member',
        () =>
          void libraryAsk(
            'nest-library-add',
            { name: name.value, email: email.value.trim(), ...form.values() },
            answer => {
              NEST.added = { ...object(answer.added), notes: words(answer.notes) };
            }
          ),
        'button small'
      ),
      'library-add'
    )
  );
  return card;
}
/* A new family member's login and password: shown once, never kept by NekoServer. */
function libraryAddedCard(added) {
  const card = el('article', 'card');
  const named = {
    name: nameOr(added.name, 'the family member'),
    login: technical(text(added.login)),
    password: technical(text(added.password))
  };
  card.append(
    cardHeading(text(added.name) ? filled('{name}’s login', named) : 'Their login', badge('warning', 'Shown once')),
    el(
      'p',
      '',
      filled(
        'Send these to {name} now, or write them down. NekoServer does not store this password and won’t show it again.',
        named
      )
    ),
    ...copyBox(filled('Login: {login}\nPassword: {password}', named)),
    ...words(added.notes).map(note => el('p', 'reason', text(note))),
    button('Done, I have them', () => {
      NEST.added = null;
      renderNest();
    })
  );
  return card;
}
/* The films and shows shared with a family member, by the way they are shared. */
function filmsShared(way, films, marked) {
  const named = { libraries: films };
  if (way === 'all') {
    return filled('Everything in {libraries}', named);
  }
  if (way === 'except') {
    return marked
      ? counted(
          marked,
          { one: '{libraries}, except {count} hidden title', other: '{libraries}, except {count} hidden titles' },
          named
        )
      : filled('{libraries}, nothing hidden yet', named);
  }
  return marked
    ? counted(marked, { one: '{count} title chosen', other: '{count} titles chosen' })
    : 'No films or shows chosen yet';
}
/* Which films and shows a family member sees, in a few words. */
function libraryShares(m) {
  const names = app =>
    list(m.libraries)
      .filter(l => l.app === app)
      .map(l => asGiven(text(l.name)));
  const films = names('jellyfin');
  const music = names('navidrome');
  return joined([
    films.length ? filmsShared(m.way, listed(films), words(m.marked).length) : '',
    music.length ? filled('Music: {libraries}', { libraries: listed(music) }) : ''
  ]);
}
/* How the family member gets in, in their own names: the share, accepting it, and the
   addresses to type in their apps. */
function libraryHelp(lib, m) {
  const machine = object(lib.machine);
  const name = machine.state === 'on' ? text(machine.name) : '';
  // Plain http on purpose: these addresses work only inside Tailscale, which encrypts every
  // connection, and the apps' own ports there have no HTTPS.
  const address = port => technical('http://' + name + ':' + port); // NOSONAR
  const named = {
    name: nameOr(m.name, 'the family member'),
    machine: technical(name),
    email: technical(text(m.email)),
    login: technical(text(m.login)),
    films: address(8096),
    music: address(4533),
    requests: address(5055)
  };
  const box = el('details');
  box.append(
    el('summary', '', filled('Let {name} in (Tailscale)', named)),
    el(
      'p',
      '',
      filled(
        firstOf(
          [
            [
              !name,
              '1. Sign the library in to Tailscale above first. Then, in Tailscale’s Machines page, find the library machine, open its ⋯ menu, choose Share…, and send the share to {name}’s Tailscale login (their email address).'
            ],
            [
              !!text(m.email),
              '1. In Tailscale’s Machines page, find {machine}, open its ⋯ menu, choose Share…, and send the share to {email}.'
            ]
          ],
          '1. In Tailscale’s Machines page, find {machine}, open its ⋯ menu, choose Share…, and send the share to {name}’s Tailscale login (their email address).'
        ),
        named
      )
    ),
    outsideLink('Open Machines', TAILSCALE_MACHINES),
    el('p', '', '2. They accept the share in their own Tailscale account.')
  );
  // The addresses to type are known only once the library machine is signed in.
  if (!name) {
    box.append(hint('Once the library is signed in to Tailscale, this shows the addresses they type in their apps.'));
    return box;
  }
  if (m.jellyfin) {
    box.append(
      el(
        'p',
        '',
        filled(
          '3. In the Jellyfin app, {name} adds the server {films} and signs in as {login}, with the password you were shown when you added them.',
          named
        )
      )
    );
  }
  if (m.navidrome) {
    box.append(
      el(
        'p',
        '',
        filled(
          'For music, in a music app that speaks Subsonic (Amperfy, Symfonium, Feishin), the server is {music}, with the same login.',
          named
        )
      )
    );
  }
  if (m.seerr) {
    box.append(
      el(
        'p',
        '',
        filled(
          'To ask for films and shows, they use Seerr at {requests} and sign in with the Jellyfin login, or they use Jellyfin’s search. You approve every request.',
          named
        )
      )
    );
  }
  return box;
}
/* Pick, or untick, a family member's films and shows: filter by name, genre, years or
   rating, then tick titles one by one or all those shown at once. */
function libraryPicker(m) {
  const id = text(m.id);
  const picked = m.way === 'picked';
  const found = object(NEST.found[id]);
  const last = object(NEST.filters[id]);
  const search = inputOf('search', text(last.search), { maxLength: 100 });
  const genre = selectOf([['', 'Any genre'], ...words(found.genres).map(g => [text(g), text(g)])], text(last.genre));
  const rating = selectOf(
    [['', 'Any rating'], ...words(found.ratings).map(r => [text(r), text(r)])],
    text(last.rating)
  );
  const from = inputOf('number', last.year_from ?? '', { min: 1870, max: 2200, placeholder: 'From' });
  const to = inputOf('number', last.year_to ?? '', { min: 1870, max: 2200, placeholder: 'To' });
  const filter = () => ({
    member: id,
    search: search.value,
    genre: genre.value,
    rating: rating.value,
    ...(Number(from.value) ? { year_from: Number(from.value) } : {}),
    ...(Number(to.value) ? { year_to: Number(to.value) } : {})
  });
  const look = async (asked = filter()) => {
    const answer = await postControl('nest-library-find', asked);
    if (!answer.ok) {
      toast(controlMessage(answer));
      return;
    }
    NEST.filters[id] = asked;
    NEST.found[id] = answer;
    renderNest();
  };
  const mark = (items, on) => void libraryMark(id, items, on, () => void look(NEST.filters[id]));
  const box = el('details');
  box.open = Boolean(NEST.found[id]);
  box.append(
    el('summary', '', picked ? 'Choose their films and shows' : 'Hide films or shows from them'),
    field('Name', search),
    field('Genre', genre),
    field('Rating', rating),
    field('Years', from),
    to,
    button('Show', () => void look())
  );
  const items = list(found.items);
  if (NEST.found[id] && !items.length) {
    box.append(el('p', '', 'Nothing matches.'));
  }
  if (items.length) {
    box.append(...libraryPickerResults(items, found, picked, mark));
  }
  return box;
}
/* Titles marked for a family member, or unmarked, twenty a request (each request must
   fit the web server's body limit). Each request sends the rest once it is answered, also
   when it is sent again after the PIN; `after` follows the last one. A refusal stops it,
   and `after` then reads the picker again, so its ticks show what was changed. */
async function libraryMark(member, items, on, after) {
  const rest = items.slice(20);
  const next = () => (rest.length ? libraryMark(member, rest, on, after) : after());
  if (!(await libraryAsk('nest-library-mark', { member, items: items.slice(0, 20), mark: on }, next))) {
    after();
  }
}
/* The titles found for the picker: how many, a button for all of them each way, and a
   tick for each one. */
function libraryPickerResults(items, found, picked, mark) {
  const ids = items.map(i => text(i.id));
  const ticks = el('div', 'checks');
  for (const item of items) {
    ticks.append(libraryTitleTick(item, picked, mark));
  }
  return [
    hint(
      [
        counted(
          items.length,
          items.length >= (found.most || 200)
            ? { one: 'The first {count} title is shown.', other: 'The first {count} titles are shown.' }
            : { one: '{count} title shown.', other: '{count} titles shown.' }
        ),
        picked ? 'Ticked: shared with them.' : 'Unticked: hidden from them.'
      ].join(' ')
    ),
    keyed(
      button(picked ? 'Share all shown' : 'Let them see all shown', () => mark(ids, picked)),
      'library-share-shown'
    ),
    keyed(
      button(picked ? 'Stop sharing all shown' : 'Hide all shown', () => mark(ids, !picked)),
      'library-hide-shown'
    ),
    ticks
  ];
}
/* One title's tick in the picker, with its name, year and whether it is a series. */
function libraryTitleTick(item, picked, mark) {
  const tick = inputOf('checkbox', text(item.id));
  // Picked: ticked is shared (marked). Except: ticked is seen (not marked).
  tick.checked = item.marked === picked;
  tick.addEventListener('change', () => mark([text(item.id)], tick.checked === picked));
  const label = el(
    'label',
    'check',
    joined([text(item.name), numeric(item.year) ? String(item.year) : '', item.kind === 'Series' ? 'series' : ''])
  );
  label.prepend(tick);
  return label;
}
/* The streaming quality a family member is held to, in words, or nothing when no limit is set. */
function qualityLimit(lib, m) {
  const quality = LIBRARY_QUALITY.find(([v]) => v === m.quality_mbps);
  if (!quality) {
    return '';
  }
  // The cap holds only once Jellyfin counts the library machine as outside the home.
  const waiting = m.quality_mbps && lib.quality_cap !== true;
  return waiting ? filled('{quality} (not active yet)', { quality: quality[1] }) : quality[1];
}
function libraryMemberCard(lib, m) {
  const card = el('article', 'card');
  const named = { name: nameOr(m.name, 'this family member') };
  // What is shared, in a line of its own: it is too long for a badge on a phone.
  const shares = libraryShares(m);
  card.append(
    cardHeading(
      text(m.name) ? asGiven(text(m.name)) : 'Family member',
      badge('neutral', shares ? 'Sharing' : 'Nothing shared')
    ),
    ...(shares ? [el('p', '', shares)] : []),
    el(
      'p',
      '',
      joined([
        filled('Login: {login}', { login: technical(text(m.login)) }),
        counted(numeric(m.streams) ? m.streams : 1, {
          one: '{count} device signed in at once',
          other: '{count} devices signed in at once'
        }),
        qualityLimit(lib, m)
      ])
    )
  );
  if (m.seerr) {
    card.append(
      el(
        'p',
        '',
        filled('Can ask in Seerr for {films} and {seasons} a week. You approve each request.', {
          films: counted(m.movies_week, { one: '{count} film', other: '{count} films' }),
          seasons: counted(m.seasons_week, { one: '{count} season', other: '{count} seasons' })
        })
      )
    );
  }
  card.append(libraryHelp(lib, m));
  // Switched off (no apps listed): only Remove is left.
  if (list(lib.apps).length > 0) {
    if (m.jellyfin && m.way !== 'all') {
      card.append(libraryPicker(m));
    }
    const change = marked(el('details'), 'library-change');
    const form = libraryChoices(lib, m);
    change.append(
      el('summary', '', filled('Change what {name} gets', named)),
      ...form.nodes,
      hint(
        'If you switch to another way of choosing films and shows, it starts with any titles you picked or hid that way before.'
      ),
      button('Save changes', () => void libraryAsk('nest-library-change', { member: text(m.id), ...form.values() }))
    );
    card.append(change);
  }
  card.append(
    keyed(
      button(
        filled('Remove {name}', named),
        () =>
          confirmDialog(
            'FAMILY NEST',
            filled('Remove {name}?', named),
            'Their logins in Jellyfin, Navidrome and Seerr are deleted, with their history there. You can’t undo this. Also stop sharing the library machine with them in Tailscale.',
            filled('Remove {name}', named),
            () => void libraryAsk('nest-library-remove', { member: text(m.id) }),
            true
          ),
        'button small secondary'
      ),
      'library-remove'
    )
  );
  return card;
}
/* The "Share your library" part of the page: on the host side, or alone while family
   members are left to remove after it was switched off. */
function libraryCards() {
  const lib = NEST.library;
  if (!lib) {
    return [];
  }
  const nodes = [el('h2', '', 'Share your library')];
  if (lib.refused) {
    return [...nodes, el('p', 'reason', text(lib.refused)), button('Refresh library', () => void lookAtLibrary())];
  }
  nodes.push(
    hint(
      'Family members stream the films, shows and music you choose. Nothing is copied. What you may share depends on where the films came from.'
    ),
    ...words(lib.problems).map(problem => el('p', 'reason', text(problem)))
  );
  // Switched off (no apps listed): the family members stay, to be removed; nothing new.
  const on = list(lib.apps).length > 0;
  if (on) {
    nodes.push(libraryMachineCard(lib));
  }
  if (NEST.added) {
    nodes.push(libraryAddedCard(NEST.added));
  }
  nodes.push(...list(lib.members).map(m => libraryMemberCard(lib, m)));
  if (on) {
    nodes.push(libraryAddCard(lib));
  }
  return nodes;
}
/* The box on the Family Nest page that someone is typing in, or null when there is none. */
function nestTypingIn() {
  const page = document.getElementById('nest-page');
  const typing = document.activeElement;
  if (page && typing && page.contains(typing) && /^(INPUT|TEXTAREA|SELECT)$/.test(typing.tagName)) {
    return typing;
  }
  return null;
}
/* This home's side of Family Nest: its backup cards for each nest it backs up to, or the
   card that pairs it with a first one. */
function nestClientNodes(c) {
  const nodes = [el('h2', '', 'Your home’s backups')];
  if (c.paired) {
    nodes.push(nestBackupCard(c), nestSettingsCard(c), nestRestoreCard(c), nestKitCard(c), nestPairCard(c));
  } else {
    nodes.push(nestPairCard());
  }
  // The nests added after the first (docs/family-sharing-design.md idea 5): each with its own cards.
  const more = list(NEST.answer.more_nests);
  for (const m of more.filter(m => m.paired)) {
    nodes.push(
      el('h2', '', filled('Also backing up to {name}', { name: nameOr(object(m.nest).from, 'another nest') })),
      nestBackupCard(m),
      nestSettingsCard(m),
      nestRestoreCard(m),
      nestKitCard(m),
      nestForgetCard(m)
    );
  }
  if (c.paired && more.length + 1 < (numeric(NEST.answer.most_nests) ? NEST.answer.most_nests : 4)) {
    nodes.push(nestMoreCard());
  }
  return nodes;
}
function renderNest() {
  if (!nestOn()) {
    put(
      'nest-page',
      switchedOff(
        'family_nest',
        'Family Nest is switched off. You can add it on the Add apps page.',
        'Family Nest is switched off. To switch it on, run setup again on your server and choose it on its first page, under Optional extras.'
      )
    );
    return;
  }
  if (!NEST.asked) {
    NEST.asked = true;
    void lookAtNest();
  }
  const drawn = JSON.stringify([
    NEST.answer,
    object(state.status.nest).machines,
    NEST.refused,
    NEST.invite,
    NEST.kit,
    NEST.keys,
    NEST.library,
    NEST.added,
    NEST.found,
    NEST.said
  ]);
  if (drawn === NEST.drawn) {
    return;
  }
  // Not while someone types on the page: during an upload the state changes every few
  // seconds, and every redraw wiped the Folders box, the restore folder and the kit's
  // passphrase. The page is drawn again once the box is left and the pointer let go: a
  // press on Save leaves the box at mouse-down and clicks at mouse-up, and a redraw in
  // between would replace the button and lose the press.
  const typing = nestTypingIn();
  if (typing) {
    const later = () => document.addEventListener('pointerup', () => setTimeout(renderNest, 0), { once: true });
    typing.addEventListener('blur', later, { once: true });
    return;
  }
  NEST.drawn = drawn;
  if (!NEST.answer) {
    put('nest-page', [
      NEST.refused ? el('p', 'reason', NEST.refused) : empty('Asking your server…'),
      button('Refresh Family Nest', () => void lookAtNest(), 'button small secondary')
    ]);
    return;
  }
  const c = NEST.answer.client,
    h = NEST.answer.host;
  const nodes = c ? nestClientNodes(c) : [];
  if (h) {
    nodes.push(
      el('h2', '', 'Family backups stored here'),
      nestMachineCard(h),
      nestNewSlotCard(h),
      ...list(h.slots).map(slot => nestSlotCard(h, slot)),
      nestHostCard(h)
    );
  }
  // The family library: on the host side, or alone once switched off with family members
  // still to remove.
  nodes.push(...libraryCards());
  if (!NEST.libraryAsked) {
    void lookAtLibrary();
  }
  put('nest-page', nodes);
  requestAnimationFrame(scrollToTarget);
}

/* ---------- hardware ---------- */
function processorCard(cpu) {
  const clock = numeric(cpu.clock_mhz) ? filled('{ghz} GHz', { ghz: (cpu.clock_mhz / 1000).toFixed(1) }) : '';
  return stat(
    'CPU',
    pct(cpu.percent),
    joined([text(cpu.name, 'CPU'), clock]),
    spark(
      state.history.map(r => r.cpu),
      100
    )
  );
}
function memoryCard(mem) {
  const named = { used: bytes(mem.used), total: bytes(mem.total), swap: bytes(mem.swap_used) };
  return stat(
    'Memory',
    pct(mem.percent),
    count(mem.swap_used) ? filled('{used} of {total} · swap {swap}', named) : filled('{used} of {total}', named),
    spark(
      state.history.map(r => r.memory),
      100,
      'alt'
    )
  );
}
function gpuMemory(g) {
  if (!numeric(g.memory_used)) {
    return '';
  }
  const named = { used: bytes(g.memory_used), total: bytes(g.memory_total) };
  return numeric(g.memory_total)
    ? filled('{used} of {total} video memory', named)
    : filled('{used} video memory', named);
}
function gpuClock(g) {
  if (!numeric(g.clock_mhz)) {
    return '';
  }
  const named = { clock: g.clock_mhz, max: g.clock_max_mhz };
  return numeric(g.clock_max_mhz) ? filled('Clock {clock} of {max} MHz', named) : filled('Clock {clock} MHz', named);
}
function gpuDetail(g) {
  const measured = numeric(g.sampled_at) ? filled('Measured {time}', { time: ago(g.sampled_at) }) : '';
  return joined([text(g.driver), gpuMemory(g), gpuClock(g), measured]) || 'Graphics';
}
function gpuValue(g) {
  if (numeric(g.percent)) {
    return pct(g.percent);
  }
  const clockKnown = numeric(g.clock_mhz) && numeric(g.clock_max_mhz) && g.clock_max_mhz > 0;
  return clockKnown
    ? filled('{percent}% clock speed', { percent: Math.round((g.clock_mhz / g.clock_max_mhz) * 100) })
    : 'No load data';
}
function gpuCard(g) {
  const extra = numeric(g.percent)
    ? spark(
        state.history.map(r => r.gpus?.[g.id]),
        100
      )
    : hint(text(g.source, 'This driver doesn’t report a load.'));
  return stat(text(g.name, 'Graphics'), gpuValue(g), gpuDetail(g), extra);
}
function npuCard(n) {
  const known = numeric(n.percent);
  return stat(
    text(n.name, 'AI accelerator'),
    known ? pct(n.percent) : 'No load data',
    text(n.driver) ? filled('AI chip · {driver}', { driver: technical(n.driver) }) : 'AI chip · no driver',
    known ? meter(n.percent) : hint('Its driver doesn’t report a load.')
  );
}
/* The load averages beside the minutes they cover, and the logical processors as a fact of
 * their own: what a load means depends on the work, so no verdict is drawn from them. */
function systemLoadCard(cpu) {
  const load = values(cpu.load);
  if (!numeric(load[0])) {
    return null;
  }
  const at = i => (numeric(load[i]) ? load[i].toFixed(2) : '—');
  return stat(
    'System load',
    at(0),
    filled('1 min {one} · 5 min {five} · 15 min {fifteen}', { one: at(0), five: at(1), fifteen: at(2) }),
    numeric(cpu.logical_cpus)
      ? hint(counted(cpu.logical_cpus, { one: '{count} logical processor', other: '{count} logical processors' }))
      : null
  );
}
function coreCell(value, index) {
  const cell = el('div', 'core');
  cell.append(el('span', '', '#' + (index + 1)), el('strong', '', pct(value)), meter(value));
  return cell;
}
const NETWORK_KINDS = {
  tailscale: () => 'Tailscale',
  wifi: n => filled('Wi-Fi · {id}', { id: technical(n.id) })
};
function networkCard(n) {
  const name = (NETWORK_KINDS[n.kind] || (x => filled('Wired · {id}', { id: technical(x.id) })))(n);
  return stat(
    name,
    filled('↓ {rate}', { rate: rate(n.receive_bps) }),
    joined([
      filled('↑ {rate} sent', { rate: rate(n.send_bps) }),
      numeric(n.speed_mbps) ? filled('Link {speed}', { speed: linkSpeed(n.speed_mbps) }) : '',
      n.up ? '' : 'Disconnected'
    ]),
    hint(filled('{amount} received since the server started', { amount: bytes(n.received) }))
  );
}
const DISK_KINDS = { hdd: 'Hard drive', nvme: 'NVMe SSD', ssd: 'SSD' };
function diskCard(d) {
  return stat(
    filled('{kind} · {id}', { kind: DISK_KINDS[d.kind] || DISK_KINDS.ssd, id: technical(d.id) }),
    numeric(d.busy_percent) ? filled('{percent} busy', { percent: pct(d.busy_percent) }) : '—',
    joined([text(d.model), numeric(d.size) ? bytes(d.size) : '']),
    hint(filled('Reading {read} · writing {write}', { read: rate(d.read_bps), write: rate(d.write_bps) }))
  );
}
function batteryCard(b) {
  return stat(
    b.kind === 'UPS' ? 'UPS' : 'Battery',
    pct(b.percent),
    joined([text(b.name), text(b.status)]),
    meter(b.percent, count(b.percent) < 20 ? 'hot' : '')
  );
}
function liveBadge() {
  const time = ago(state.live?.generated_at);
  return firstOf(
    [
      [
        state.liveError && state.live,
        ['warning', filled('Last updated {time} ({code})', { code: state.liveError, time })]
      ],
      [state.liveError, ['warning', filled('Unavailable ({code})', { code: state.liveError })]],
      [state.live && !liveFresh(), ['warning', filled('Last updated {time}', { time })]],
      [state.live, ['pass', 'Live']]
    ],
    ['unknown', 'Waiting']
  );
}
function renderHardware() {
  const live = state.live;
  setBadge('live-state', ...liveBadge());
  if (!live) {
    put('load-cards', [empty(state.liveError ? codeLine(state.liveError) : 'Waiting for live data…')]);
    put('chip-cards', []);
    $('chip-head').hidden = true;
    return;
  }
  const cpu = object(live.cpu);
  put('load-cards', [processorCard(cpu), memoryCard(object(live.memory)), systemLoadCard(cpu)].filter(Boolean));
  const chips = [...list(live.gpus).map(gpuCard), ...list(live.npus).map(npuCard)];
  put('chip-cards', chips);
  $('chip-head').hidden = !chips.length;
  const cores = values(cpu.cores);
  put(
    'cpu-cores',
    cores.length
      ? cores.map((value, index) => coreCell(value, index))
      : [empty('CPU cores appear after the second update.')]
  );
  const networks = list(live.network);
  put('network', networks.length ? networks.map(networkCard) : [empty('No network adapter found.')]);
  put('disk-io', list(live.disks).map(diskCard));
  put('batteries', list(live.power).map(batteryCard));
}

/* ---------- sensors ---------- */
function sensorLimit(t) {
  return firstOf(
    [
      [numeric(t.crit), t.crit],
      [numeric(t.max), t.max]
    ],
    100
  );
}
/* The sensor groups the live service sends as group_id (live.rs group_of), and what the
 * page calls each. */
const SENSOR_GROUPS = {
  cpu: 'CPU',
  gpu: 'Graphics',
  drives: 'Drives',
  system: 'System',
  wifi: 'Wi-Fi',
  board: 'Motherboard',
  cooling: 'Cooling',
  other: 'Other'
};
/* A live service of 2.0.0-rc.13 or earlier sends no group_id, only the group's name in
 * group, in these words. A format: kept as they are for that older service. */
const OLD_SENSOR_GROUP_IDS = {
  Processor: 'cpu',
  Graphics: 'gpu',
  Drives: 'drives',
  System: 'system',
  'Wi-Fi': 'wifi',
  Motherboard: 'board',
  Cooling: 'cooling',
  Other: 'other'
};
/* The id of a reading's sensor group. */
function sensorGroup(t) {
  return text(t?.group_id) || OLD_SENSOR_GROUP_IDS[text(t?.group)] || 'other';
}
/* Groups whose readings are told apart by their chip, as their labels repeat. */
const CHIP_SHOWN = new Set(['drives', 'other']);
function sensorRowLabel(t, group) {
  return CHIP_SHOWN.has(group)
    ? filled('{label} · {chip}', { label: text(t.label), chip: text(t.chip) })
    : text(t.label);
}
function sensorRow(t, group) {
  const row = el('div', 'sensor-row'),
    level = heat(t.value, t);
  row.append(
    el('span', 'sensor-label', sensorRowLabel(t, group)),
    el('strong', 'sensor-value ' + level, degrees(t.value)),
    meter((t.value / sensorLimit(t)) * 100, level)
  );
  return row;
}
/* The temperature cards: one for each group, in the order the groups first come, with the
 * group's name (the live service's own for a group this page does not know). */
function temperatureGroups(temps) {
  return [...new Set(temps.map(sensorGroup))].map(id => {
    const rows = temps.filter(t => sensorGroup(t) === id);
    return { id, name: SENSOR_GROUPS[id] ?? text(rows[0].group, SENSOR_GROUPS.other), rows };
  });
}
function temperatureGroup({ id, name, rows }) {
  const box = el('article', 'sensor-group');
  const hottest = Math.max(...rows.map(r => r.value));
  box.append(cardHeading(name, el('span', 'badge ' + HEAT_BADGE[heat(hottest)], degrees(hottest))));
  for (const t of rows) {
    box.append(sensorRow(t, id));
  }
  return box;
}
function fanCard(f) {
  if (!numeric(f.value)) {
    return stat(fanName(f), '—', text(f.chip), hint('No speed reading.'));
  }
  const spinning = f.value > 0;
  return stat(
    fanName(f),
    spinning ? rpm(f.value) : 'Not spinning',
    text(f.chip),
    hint(spinning ? 'Spinning' : 'Or no fan is connected here. Fans can stop when it is cool.')
  );
}
function dutyCard(d) {
  return stat(
    filled('Fan output {number}', { number: technical(text(d.label).replace(/^pwm/, '')) }),
    pct(d.value),
    filled('{chip} · {mode}', { chip: technical(text(d.chip)), mode: text(d.mode, 'unknown') }),
    meter(d.value)
  );
}
function voltageRow(v) {
  const row = el('div', 'row');
  row.append(
    el('span', '', filled('{label} · {chip}', { label: text(v.label), chip: technical(text(v.chip)) })),
    el('strong', '', filled('{volts} V', { volts: v.value.toFixed(2) }))
  );
  return row;
}
/* The badge sits on the Temperatures card: it counts the temperatures shown there, not
 * every fan and voltage reading too. */
function sensorBadge({ live, temps, fresh }) {
  if (!live) {
    return ['unknown', state.liveError || 'Waiting'];
  }
  return fresh
    ? ['neutral', counted(temps.length, { one: '{count} temperature', other: '{count} temperatures' })]
    : ['warning', filled('Last updated {time}', { time: ago(live.generated_at) })];
}
/* Hard drive temperatures come from the collector's SMART check (every 30 minutes,
 * never waking a sleeping drive): reading them live could keep a drive awake. */
function driveTemperatures() {
  return list(state.status?.storage)
    .filter(d => numeric(d.smart?.temperature))
    .map(d => ({
      kind: 'temperature',
      group_id: 'drives',
      label: text(d.name, 'Drive'),
      value: d.smart.temperature,
      chip: filled('Checked {time}', { time: ago(d.smart.checked_at) })
    }));
}
function renderSensors() {
  const live = state.live,
    sensors = list(live?.sensors);
  const of = kind => sensors.filter(s => s.kind === kind);
  const temps = [...of('temperature'), ...driveTemperatures()],
    groups = temperatureGroups(temps);
  setBadge('sensor-count', ...sensorBadge({ live, temps, fresh: liveFresh() }));
  if (!live) {
    put('temperatures', [empty(state.liveError ? codeLine(state.liveError) : 'Looking for sensors…')]);
    return;
  }
  put(
    'temperatures',
    groups.length
      ? groups.map(temperatureGroup)
      : [empty('No temperature sensors found. A virtual machine or a missing driver can hide them. Help says more.')]
  );
  const fans = [...of('fan').map(fanCard), ...of('fan_duty').map(dutyCard)];
  put(
    'fans',
    fans.length ? fans : [empty('No fan speeds detected. Your motherboard may be the only device that can read them.')]
  );
  const power = of('power').map(p =>
    stat(
      filled('{group} · {label}', { group: text(p.group), label: text(p.label) }),
      filled('{watts} W', { watts: p.value.toFixed(1) }),
      text(p.chip)
    )
  );
  put('power', power.length ? power : [empty('No power readings found.')]);
  const volts = of('voltage');
  $('voltage-count').textContent = volts.length ? filled('({count})', { count: volts.length }) : '(none found)';
  put('voltages', volts.map(voltageRow));
}

/* ---------- fans & lights ----------
 * Changes go to the root control service through the dashboard server. On the server
 * itself they need nothing more; phones and tablets unlock with the setup PIN. The
 * cards are built once and then updated in place, so a curve being dragged or a
 * slider being moved is never replaced by a refresh. */
const SVG_NS = 'http://www.w3.org/2000/svg';
const CURVE = { left: 38, right: 312, top: 12, bottom: 172, tMin: 20, tMax: 100 };
/* The fan curve presets: each one's id, the name on its button, and its points. */
const PRESETS = {
  silent: {
    label: 'Silent',
    points: [
      [30, 20],
      [50, 30],
      [65, 50],
      [78, 80],
      [88, 100]
    ]
  },
  balanced: {
    label: 'Balanced',
    points: [
      [30, 25],
      [45, 35],
      [60, 55],
      [72, 80],
      [84, 100]
    ]
  },
  performance: {
    label: 'Performance',
    points: [
      [30, 40],
      [45, 55],
      [58, 75],
      [68, 90],
      [78, 100]
    ]
  }
};
/* Who controls a fan when NekoServer doesn't: the motherboard, or on an Intel Mac the Mac
 * itself (an output with its own range in RPM, `rpm`). One name each, on the mode's button
 * and the card's badge. */
const BOARD_CONTROL = 'Motherboard control';
const MAC_CONTROL = 'Mac’s own control';
const FAN_MODES = [
  ['auto', BOARD_CONTROL],
  ['curve', 'Automatic by temperature'],
  ['fixed', 'Fixed speed']
];
// The lowest speed (%) of a motherboard's fan (fans.rs MIN_FLOOR); a Mac's output says its own.
const FAN_FLOOR = 20;
/* The page's words about all fans, as index.html has them, on a Mac. */
const MAC_FAN_WORDS = {
  'fan-intro': 'Choose how to control each fan: Automatic by temperature, Fixed speed or Mac’s own control.',
  'fan-limits':
    'Safety limits: every fan goes to full speed after five minutes above 95 °C, at once at 105 °C or near a sensor’s own limit, and if its temperature can’t be read. 0% is the lowest speed the Mac allows for the fan, and NekoServer never sets it lower. Your setting is saved on the server and works with this page closed. If NekoServer stops, the Mac controls the fans again.'
};
const TAKE_FAN_OVER = 'Let NekoServer control this fan';
// The most temperatures one curve follows (fans.rs MAX_SENSORS).
const MAX_CURVE_SENSORS = 4;
const cooling = { outputsKey: '', fansKey: '', lightsKey: '', outputs: new Map(), lights: new Map() };

function controlToken() {
  try {
    return sessionStorage.getItem('neko-control') || '';
  } catch {
    return '';
  }
}
function setControlToken(value) {
  try {
    if (value) {
      sessionStorage.setItem('neko-control', value);
    } else {
      sessionStorage.removeItem('neko-control');
    }
  } catch {
    /* the page still works; it asks again next time */
  }
}
function tokenHeader() {
  const t = controlToken();
  return t ? { 'X-Neko-Token': t } : {};
}
/* How long an answer is waited for: longer than the server waits for the control service
 * (serve.rs CONTROL_WAIT, NEST_WAIT, REPORT_WAIT). */
function controlWait(op) {
  if (op.startsWith('nest-library') || ['nest-machine-sign-in', 'nest-state', 'owners-change'].includes(op)) {
    return 200000;
  }
  return op === 'diagnostic-report' ? 60000 : 20000;
}
async function postControl(op, body = {}) {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), controlWait(op));
  try {
    const response = await fetch('/api/control/' + op, {
      method: 'POST',
      cache: 'no-store',
      credentials: 'same-origin',
      signal: controller.signal,
      headers: { 'Content-Type': 'application/json', ...tokenHeader() },
      body: JSON.stringify(body)
    });
    const answer = object(await response.json());
    if (answer.error === 'E43') {
      setControlToken('');
    }
    return answer;
  } catch {
    return { ok: false, error: controller.signal.aborted ? 'E02' : 'E01' };
  } finally {
    clearTimeout(timer);
  }
}
/* A refused PIN, said from what the server sends with it (control.rs): the tries left
 * (`tries_left`), or whose wrong PINs it waits for (`lockout`: this device's, the other
 * devices' together, or the server's own) and for how long (`wait_seconds`), shown as a
 * time on this device's clock. Each case is its own sentence, so the time is always on
 * the sentence it belongs to. An answer without them (an older server) is said as the
 * server wrote it. The code comes last, for searching and for help. */
const PIN_WAITS = {
  device: 'Too many incorrect PINs on this device. You can try again at {time}.',
  shared:
    'Too many incorrect PINs from other devices. Phones, tablets and other computers can try again at {time}. You can still unlock on the server itself.',
  server:
    'Too many incorrect PINs on the server itself. It can try again at {time}. Phones, tablets and other computers can still unlock. To start over, run setup again and choose a new PIN.'
};
const PIN_TRIES = {
  one: 'Incorrect PIN. You have {count} attempt left on this device.',
  other: 'Incorrect PIN. You have {count} attempts left on this device.'
};
function pinWait(answer) {
  const wait = answer.wait_seconds;
  return numeric(wait) && wait > 0 && wait <= 7 * 86400 ? wait : null;
}
// The time a wait ends, on this device's clock; with its day when that is not today.
function waitEnds(wait, now) {
  const end = new Date(now + wait * 1000);
  const sameDay = end.toDateString() === new Date(now).toDateString();
  return end.toLocaleString([], {
    ...(sameDay ? {} : { weekday: 'short' }),
    hour: '2-digit',
    minute: '2-digit'
  });
}
function pinRefusalWords(answer, now) {
  const code = text(answer.error, 'E01'),
    wait = pinWait(answer),
    tries = answer.tries_left;
  if (wait && Object.hasOwn(PIN_WAITS, answer.lockout)) {
    const waiting = filled(PIN_WAITS[answer.lockout], { time: waitEnds(wait, now) });
    return code === 'E44' ? filled('Incorrect PIN. {waiting}', { waiting }) : waiting;
  }
  if (Number.isInteger(tries) && tries > 0) {
    return counted(tries, PIN_TRIES);
  }
  const said = text(answer.message, ERRORS[code]?.[0] || 'Something went wrong');
  const named = { said: withoutStop(said), time: wait ? waitEnds(wait, now) : '' };
  return filled(wait ? '{said} (until {time}).' : '{said}.', named);
}
function pinRefusal(answer, now = Date.now()) {
  return filled('{words} ({code})', {
    words: pinRefusalWords(answer, now),
    code: technical(text(answer.error, 'E01'))
  });
}
function controlMessage(answer) {
  const code = text(answer.error, 'E01');
  const said = text(answer.message, ERRORS[code]?.[0] || 'Something went wrong').trim();
  return filled(/[.!?…]$/.test(said) ? '{said} ({code})' : '{said}. ({code})', { said, code: technical(code) });
}
/* Send a change; a refused PIN opens the unlock dialog. True when it was accepted. */
async function change(op, body) {
  const answer = await postControl(op, body);
  if (answer.ok) {
    if (answer.note) {
      toast(answer.note);
    }
    void load('control');
    return true;
  }
  // The PIN dialog asks for what is missing; a message under it would be hidden.
  if (answer.error === 'E43' && state.control?.access?.pin_set) {
    unlockDialog();
    return false;
  }
  toast(controlMessage(answer));
  return false;
}
/* A fan dialog whose unlock ran out while it was open (12 hours, or the control service
   restarted): the PIN is asked, the `requests` ([op, body] each) are sent again, and
   `done` is said once every one is accepted. */
function unlockAndSend(requests, done) {
  unlockDialog(async () => {
    const sent = await Promise.all(requests.map(([op, body]) => change(op, body)));
    if (sent.every(Boolean)) {
      toast(done);
    }
  });
}
function canChange() {
  if (state.controlError) {
    return false;
  } // the page may be showing old readings
  const access = object(state.control?.access);
  return access.local === true || access.unlocked === true;
}

/* ---------- access ---------- */
const PIN_TITLE = 'Enter your dashboard PIN';
function unlockDialog(
  then = null,
  eyebrow = 'FANS & LIGHTS',
  why = 'Changing fans and lighting from a phone, tablet or another computer needs the PIN you chose during setup.'
) {
  const form = el('form', 'unlock'),
    input = el('input');
  Object.assign(input, {
    type: 'password',
    inputMode: 'numeric',
    autocomplete: 'off',
    maxLength: 8,
    required: true,
    id: 'pin-input'
  });
  input.pattern = '[0-9]{4,8}';
  const label = el('label', 'field', 'PIN');
  label.append(input);
  const submit = el('button', 'button', 'Unlock');
  submit.type = 'submit';
  // A refusal is said inside the dialog, next to the PIN: the page behind it is dimmed.
  const said = el('p', 'dialog-error');
  said.setAttribute('role', 'alert');
  said.hidden = true;
  form.append(label, submit);
  form.addEventListener('submit', async e => {
    e.preventDefault();
    submit.disabled = true;
    said.hidden = true;
    const answer = await postControl('unlock', { pin: input.value });
    submit.disabled = false;
    if (!answer.ok) {
      said.textContent = pinRefusal(answer);
      said.hidden = false;
      input.select();
      return;
    }
    setControlToken(text(answer.token));
    $('dialog').close();
    toast('Unlocked on this device for 12 hours, or until you close this page.');
    await load('control');
    then?.();
  });
  openDialog(eyebrow, PIN_TITLE, [el('p', '', why), form, said]);
  requestAnimationFrame(() => input.focus());
}
/* What the Family Nest page showed, forgotten: the Recovery Kit and an invite open a
   family's backups, so they must not stay on screen after Lock or come back without the PIN. */
function forgetNest() {
  NEST.answer = null;
  // The family library too: it was read behind the PIN.
  NEST.library = null;
  NEST.libraryAsked = false;
  NEST.added = null;
  NEST.found = {};
  NEST.kit = null;
  NEST.invite = null;
  NEST.keys = null;
  NEST.said = {};
  NEST.restorePick = {};
  NEST.restoreDraft = {};
  NEST.drawn = null;
}
function lockAgain() {
  forgetNest();
  forgetReport();
  forgetRestore();
  setControlToken('');
  toast('Locked on this device.');
  void load('control');
}
function accessRow(access) {
  if (access.local) {
    return [hint('You are on your server itself, so fan and light changes need no PIN.')];
  }
  if (access.unlocked) {
    return [hint('Unlocked on this device.'), button('Lock changes', lockAgain)];
  }
  if (access.pin_set) {
    return [
      hint('Anyone on your Tailscale network can view this page. Changes from this device need your PIN.'),
      button('Unlock changes', unlockDialog, 'button small')
    ];
  }
  return [
    hint(
      'You can make changes only on the server itself. To make them from phones and other computers too, run setup again and choose a PIN.'
    )
  ];
}

/* ---------- curve editor ---------- */
function svgNode(tag, attrs, parent) {
  const n = document.createElementNS(SVG_NS, tag);
  for (const [k, v] of Object.entries(attrs)) {
    n.setAttribute(k, v);
  }
  parent?.append(n);
  return n;
}
const curveX = t =>
  CURVE.left +
  ((clamp(t, CURVE.tMin, CURVE.tMax) - CURVE.tMin) / (CURVE.tMax - CURVE.tMin)) * (CURVE.right - CURVE.left);
const curveY = d => CURVE.bottom - (clamp(d) / 100) * (CURVE.bottom - CURVE.top);
/* The same rule the control service follows: flat before the first and after the
 * last point, straight lines between. */
function curveDuty(points, t) {
  if (!points.length) {
    return 0;
  }
  if (t <= points[0][0]) {
    return points[0][1];
  }
  for (let i = 1; i < points.length; i++) {
    const [t0, d0] = points[i - 1],
      [t1, d1] = points[i];
    if (t <= t1) {
      return d0 + ((d1 - d0) * (t - t0)) / (t1 - t0);
    }
  }
  return points.at(-1)[1];
}
function curveGrid(svg) {
  for (const d of [0, 25, 50, 75, 100]) {
    svgNode('line', { x1: CURVE.left, x2: CURVE.right, y1: curveY(d), y2: curveY(d), class: 'grid' }, svg);
    svgNode('text', { x: CURVE.left - 6, y: curveY(d) + 4, class: 'axis', 'text-anchor': 'end' }, svg).textContent =
      d + '%';
  }
  for (let t = CURVE.tMin; t <= CURVE.tMax; t += 20) {
    svgNode('line', { x1: curveX(t), x2: curveX(t), y1: CURVE.top, y2: CURVE.bottom, class: 'grid' }, svg);
    svgNode('text', { x: curveX(t), y: CURVE.bottom + 16, class: 'axis', 'text-anchor': 'middle' }, svg).textContent =
      t + '°';
  }
}
/* Where a pointer is, in curve units. */
function curvePoint(svg, event) {
  const point = new DOMPoint(event.clientX, event.clientY).matrixTransform(svg.getScreenCTM().inverse());
  const t = CURVE.tMin + ((point.x - CURVE.left) / (CURVE.right - CURVE.left)) * (CURVE.tMax - CURVE.tMin);
  return [
    Math.round(clamp(t, CURVE.tMin, CURVE.tMax)),
    Math.round(clamp(((CURVE.bottom - point.y) / (CURVE.bottom - CURVE.top)) * 100))
  ];
}
/* Keep a moved point between its neighbours, inside the chart. */
function placePoint(points, i, [t, d]) {
  const low = i > 0 ? points[i - 1][0] + 1 : CURVE.tMin;
  const high = i < points.length - 1 ? points[i + 1][0] - 1 : CURVE.tMax;
  points[i] = [clamp(Math.round(t), low, high), clamp(Math.round(d))];
}
/* A point added where the chart was clicked: the curve's points with it, and where it
 * went; null when there are 8 points already or one at that temperature. */
function insertPoint(points, [t, d]) {
  if (points.length >= 8 || points.some(p => p[0] === t)) {
    return null;
  }
  const next = [...points.map(p => [...p]), [t, d]].sort((a, b) => a[0] - b[0]);
  return { points: next, index: next.findIndex(p => p[0] === t) };
}
/* The curve without point i; null when that would leave fewer than 2 (or there is no i). */
function withoutPoint(points, i) {
  if (points.length <= 2 || !Number.isInteger(i) || i < 0 || i >= points.length) {
    return null;
  }
  return points.filter((_, j) => j !== i).map(p => [...p]);
}
const ARROWS = { ArrowUp: [0, 5], ArrowDown: [0, -5], ArrowRight: [1, 0], ArrowLeft: [-1, 0] };
function placeHandle(handle, i, [t, d], selected) {
  handle.setAttribute('cx', curveX(t));
  handle.setAttribute('cy', curveY(d));
  handle.setAttribute('class', 'handle' + (selected ? ' selected' : ''));
  handle.setAttribute(
    'aria-label',
    filled('Point {number}: {temperature} °C, {speed}% (arrow keys move it, Delete removes it)', {
      number: i + 1,
      temperature: t,
      speed: d
    })
  );
}
function curveHandle(editor, i) {
  const handle = svgNode('circle', { r: 9, class: 'handle', tabindex: 0, role: 'slider' });
  handle.addEventListener('pointerdown', e => {
    if (!editor.enabled()) {
      return;
    }
    e.preventDefault();
    handle.setPointerCapture(e.pointerId);
    editor.dragging = i;
    editor.select(i);
  });
  handle.addEventListener('focus', () => {
    if (editor.selected !== i) {
      editor.select(i);
    }
  });
  handle.addEventListener('pointermove', e => {
    if (editor.dragging !== i) {
      return;
    }
    placePoint(editor.points(), i, curvePoint(editor.svg, e));
    editor.changed();
  });
  const stop = () => {
    editor.dragging = -1;
  };
  handle.addEventListener('pointerup', stop);
  handle.addEventListener('pointercancel', stop);
  handle.addEventListener('keydown', e => {
    if (!editor.enabled()) {
      return;
    }
    if (e.key === 'Delete' || e.key === 'Backspace') {
      e.preventDefault();
      editor.remove(i);
      return;
    }
    const move = ARROWS[e.key];
    if (!move) {
      return;
    }
    e.preventDefault();
    const [pt, pd] = editor.points()[i];
    placePoint(editor.points(), i, [pt + move[0], pd + move[1]]);
    editor.changed();
  });
  return handle;
}
/* points(): the draft's points (edited in place); changed(): after an edit. A click on
 * the chart adds a point there; a point is picked by pressing or focusing it. */
function curveEditor(points, enabled, changed) {
  const svg = svgNode('svg', { viewBox: '0 0 330 196', class: 'curve' });
  svg.setAttribute('aria-label', 'Fan curve: speed by temperature. Click the chart to add a point.');
  curveGrid(svg);
  const area = svgNode('path', { class: 'curve-area' }, svg);
  const line = svgNode('path', { class: 'curve-line' }, svg);
  const now = svgNode('g', { class: 'curve-now' }, svg);
  const handles = svgNode('g', {}, svg);
  const editor = { svg, points, enabled, dragging: -1, selected: -1, onDraw: () => {} };
  const replace = next => points().splice(0, points().length, ...next);
  editor.draw = () => {
    const p = points(),
      path = p.map(([t, d], i) => (i ? 'L' : 'M') + curveX(t).toFixed(1) + ' ' + curveY(d).toFixed(1)).join(' ');
    line.setAttribute(
      'd',
      'M' + CURVE.left + ' ' + curveY(p[0][1]) + ' ' + path.slice(1) + ' L' + CURVE.right + ' ' + curveY(p.at(-1)[1])
    );
    area.setAttribute(
      'd',
      line.getAttribute('d') + ' L' + CURVE.right + ' ' + CURVE.bottom + ' L' + CURVE.left + ' ' + CURVE.bottom + ' Z'
    );
    if (editor.selected >= p.length) {
      editor.selected = -1;
    }
    // Handles are moved, not replaced, so a drag or keyboard focus carries on.
    if (handles.children.length !== p.length) {
      handles.replaceChildren(...p.map((_, i) => curveHandle(editor, i)));
    }
    p.forEach((point, i) => placeHandle(handles.children[i], i, point, i === editor.selected));
    editor.onDraw();
  };
  editor.changed = () => {
    changed();
    editor.draw();
  };
  editor.select = i => {
    editor.selected = i;
    editor.draw();
  };
  editor.remove = i => {
    const next = withoutPoint(points(), i);
    if (!next) {
      toast(points().length <= 2 ? 'A curve needs at least 2 points.' : 'Select a point on the curve first.');
      return;
    }
    replace(next);
    editor.selected = Math.min(i, next.length - 1);
    editor.changed();
    handles.children[editor.selected]?.focus();
  };
  svg.addEventListener('click', e => {
    if (!enabled() || e.target.closest?.('.handle')) {
      return;
    }
    const at = insertPoint(points(), curvePoint(svg, e));
    if (!at) {
      toast(points().length >= 8 ? 'A curve has at most 8 points.' : 'There is a point at that temperature already.');
      return;
    }
    replace(at.points);
    editor.selected = at.index;
    editor.changed();
  });
  editor.marker = (temperature, duty) => {
    now.replaceChildren();
    if (!numeric(temperature)) {
      return;
    }
    svgNode('line', { x1: curveX(temperature), x2: curveX(temperature), y1: CURVE.top, y2: CURVE.bottom }, now);
    svgNode('circle', { cx: curveX(temperature), cy: curveY(duty), r: 5 }, now);
  };
  editor.draw();
  return editor;
}
/* The picked point's temperature and speed as numbers to type, and Remove. */
function pointFields(card) {
  const box = el('div', 'curve-point'),
    said = el('p', 'hint', 'Click the chart to add a point, or select a point to type its values or remove it.');
  const field = (label, unit) => {
    const wrap = el('label', 'field number', label),
      input = el('input');
    Object.assign(input, { type: 'number', step: 1, inputMode: 'numeric' });
    const row = el('span', 'number-row');
    row.append(input, el('span', 'unit', unit));
    wrap.append(row);
    return [wrap, input];
  };
  const [tWrap, tInput] = field('Temperature', '°C'),
    [dWrap, dInput] = field('Speed', '%');
  const remove = button('Remove point', () => card.editor.remove(card.editor.selected), 'button small secondary');
  const fields = el('div', 'curve-point-fields');
  fields.append(tWrap, dWrap, remove);
  box.append(said, fields);
  const typed = () => {
    const i = card.editor.selected,
      p = card.draft.points;
    if (i < 0 || i >= p.length || tInput.value === '' || dInput.value === '') {
      return;
    }
    placePoint(p, i, [Number(tInput.value), Number(dInput.value)]);
    card.editor.changed();
  };
  tInput.addEventListener('change', typed);
  dInput.addEventListener('change', typed);
  box.show = () => {
    const i = card.editor.selected,
      p = card.draft.points;
    fields.hidden = i < 0 || i >= p.length;
    if (fields.hidden) {
      return;
    }
    tInput.min = i > 0 ? p[i - 1][0] + 1 : CURVE.tMin;
    tInput.max = i < p.length - 1 ? p[i + 1][0] - 1 : CURVE.tMax;
    if (document.activeElement !== tInput) {
      tInput.value = p[i][0];
    }
    if (document.activeElement !== dInput) {
      dInput.value = p[i][1];
    }
    tWrap.firstChild.textContent = filled('Point {number}: temperature', { number: i + 1 });
    remove.disabled = p.length <= 2 || !canChange();
  };
  return box;
}

/* ---------- fan outputs and groups ---------- */
function fanNames() {
  return object(state.control?.fans?.fan_names);
}
function outputName(out, setting) {
  return (
    text(setting?.name) ||
    (out.rpm && text(out.label)) ||
    filled('Output {number} · {chip}', {
      number: technical(text(out.label).replace(/^pwm/, '')),
      chip: technical(text(out.chip))
    })
  );
}
function fanName(fan, names = fanNames()) {
  return text(names[fan.id]) || text(fan.label).replace(/^fan/, 'Fan ');
}
function temperatureName(t) {
  const named = { label: text(t.label), chip: technical(text(t.chip)) };
  return numeric(t.value) ? filled('{label} · {chip}', named) : filled('{label} · {chip} (no reading)', named);
}
/* How far a curve's temperature must fall before its fan slows down: the saved curve's
   own, or 2 °C for a new curve. */
function savedHysteresis(s) {
  return numeric(s.hysteresis) ? clamp(s.hysteresis, 0, 10) : 2;
}
/* The words before a curve's i-th temperature: "Follows", "Follows the hottest of", "and". */
function sensorLabel(i, count) {
  if (i) {
    return 'and';
  }
  return count > 1 ? 'Follows the hottest of' : 'Follows';
}
/* The temperatures a saved curve follows, or for a new curve the first one with a reading. */
function curveSensors(s, temps) {
  const given = values(s.sensors).filter(id => typeof id === 'string' && id);
  if (given.length) {
    return [...new Set(given)].slice(0, MAX_CURVE_SENSORS);
  }
  return [(temps.find(t => numeric(t.value)) || temps[0])?.id || ''];
}
/* What a curve follows now: the hottest of its temperatures, none when any can't be
 * read (the control service runs the fan at full speed then). */
function curveTemperature(sensors, temps) {
  let hottest = null;
  for (const id of sensors) {
    const t = temps.find(x => x.id === id)?.value;
    if (!numeric(t)) {
      return null;
    }
    hottest = hottest === null ? t : Math.max(hottest, t);
  }
  return hottest;
}
/* A setting as the card edits it. Which fans an output drives is not part of it: only
 * Detect fans finds that out, and a save never sends it (an old copy would undo what a
 * detection run meanwhile found). */
function draftFrom(setting, temps, floor = FAN_FLOOR) {
  const s = object(setting);
  return {
    mode: firstOf(
      [
        [s.mode === 'curve', 'curve'],
        [s.mode === 'fixed', 'fixed']
      ],
      'auto'
    ),
    fixed: numeric(s.fixed) ? Math.max(floor, s.fixed) : 60, // never below the floor
    sensors: curveSensors(s, temps),
    hysteresis: savedHysteresis(s),
    points: list(s.points).length ? s.points.map(p => [...p]) : PRESETS.balanced.points.map(p => [...p]),
    min: numeric(s.min) ? s.min : floor,
    name: text(s.name)
  };
}
function settingFrom(draft) {
  const setting = { mode: draft.mode, min: draft.min, name: draft.name.trim() };
  if (draft.mode === 'fixed') {
    setting.fixed = draft.fixed;
  }
  if (draft.mode === 'curve') {
    Object.assign(setting, {
      sensors: [...draft.sensors],
      points: draft.points.map(p => [...p]),
      hysteresis: draft.hysteresis
    });
  }
  return setting;
}
const percentWords = value => value + '%';
/* A speed as the card says it: in percent, and for a fan with a known range in RPM too. */
function speedWords(range) {
  return range
    ? value => joined([percentWords(value), rpm(Math.round(range.min + ((range.max - range.min) * value) / 100))])
    : percentWords;
}
function rangeField(label, min, max, value, onInput, say = percentWords) {
  const wrap = el('label', 'field range'),
    input = el('input'),
    shown = el('output', '', say(value));
  Object.assign(input, { type: 'range', min, max, step: 1, value });
  input.addEventListener('input', () => {
    shown.textContent = say(Number(input.value));
    onInput(Number(input.value));
  });
  wrap.say = say;
  const head = el('span', 'range-head', label);
  head.append(shown);
  wrap.append(head, input);
  return wrap;
}
// The lowest fixed speed the control service would actually run: the fan's floor or "Never
// slower than".
function fixedFloor(draft, floor = FAN_FLOOR) {
  return Math.max(floor, Number(draft.min) || floor);
}
// "Never slower than" raised: the Speed slider starts there too, and a fixed speed below it
// moves up with it (the control service would run the fan that fast anyway).
function raiseFixed(field, draft, lowest = FAN_FLOOR) {
  const floor = fixedFloor(draft, lowest),
    input = field.querySelector('input'),
    shown = field.querySelector('output');
  input.min = floor;
  if (draft.fixed < floor) {
    draft.fixed = floor;
    input.value = floor;
    shown.textContent = (field.say || percentWords)(floor);
  }
}
function modeChips(card) {
  const chips = el('div', 'chips');
  chips.setAttribute('role', 'group');
  chips.setAttribute('aria-label', 'How this fan is controlled');
  for (const [mode, label] of FAN_MODES) {
    const b = button(mode === 'auto' && card.mac ? MAC_CONTROL : label, () => {
      card.draft.mode = mode;
      card.edited();
    });
    b.className = '';
    b.dataset.mode = mode;
    chips.append(b);
  }
  return chips;
}
/* One menu per temperature the curve follows (it follows the hottest), each but the
 * first with Remove, and "+ Temperature" for up to four. */
function sensorPicker(card, temps) {
  const box = el('div', 'curve-sensors');
  box.render = () => {
    const rows = card.draft.sensors.map((id, i) => {
      const wrap = el('label', 'field', sensorLabel(i, card.draft.sensors.length)),
        select = el('select');
      for (const t of temps) {
        const option = el('option', '', temperatureName(t));
        option.value = t.id;
        // A temperature another menu has already chosen is not offered twice.
        option.disabled = t.id !== id && card.draft.sensors.includes(t.id);
        select.append(option);
      }
      select.value = id;
      // Not drawn again (that would take the focus away while choosing with the keys):
      // only which temperatures the other menus may offer changes.
      select.addEventListener('change', () => {
        card.draft.sensors[i] = select.value;
        for (const [j, other] of [...box.querySelectorAll('select')].entries()) {
          for (const option of other.options) {
            option.disabled = option.value !== card.draft.sensors[j] && card.draft.sensors.includes(option.value);
          }
        }
        card.touch();
      });
      const row = el('div', 'curve-sensor-row');
      wrap.append(select);
      row.append(wrap);
      if (i) {
        row.append(
          button('Remove temperature', () => {
            card.draft.sensors.splice(i, 1);
            card.edited();
          })
        );
      }
      return row;
    });
    const unused = temps.filter(t => !card.draft.sensors.includes(t.id));
    const add = button('+ Add temperature', () => {
      card.draft.sensors.push((unused.find(t => numeric(t.value)) || unused[0]).id);
      card.edited();
    });
    add.hidden = !unused.length || card.draft.sensors.length >= MAX_CURVE_SENSORS;
    box.replaceChildren(...rows, add);
  };
  box.render();
  return box;
}
function presetRow(card) {
  const row = el('div', 'chips presets');
  for (const [id, { label, points }] of Object.entries(PRESETS)) {
    const preset = button(
      label,
      () => {
        card.draft.points = points.map(p => [...p]);
        card.editor.selected = -1;
        card.edited();
      },
      'button small secondary'
    );
    row.append(keyed(preset, 'preset:' + id));
  }
  row.append(button('+ Add point', () => addPoint(card), 'button small secondary'));
  return row;
}
/* A new point halfway along the widest gap (a click on the chart puts one where it is). */
function addPoint(card) {
  const p = card.draft.points;
  if (p.length >= 8) {
    toast('A curve has at most 8 points.');
    return;
  }
  let at = 1;
  for (let i = 1; i < p.length; i++) {
    if (p[i][0] - p[i - 1][0] > p[at][0] - p[at - 1][0]) {
      at = i;
    }
  }
  const t = Math.round((p[at][0] + p[at - 1][0]) / 2);
  if (t <= p[at - 1][0] || t >= p[at][0]) {
    toast('No room for another point.');
    return;
  }
  p.splice(at, 0, [t, Math.round(curveDuty(p, t))]);
  card.editor.selected = at;
  card.edited();
}
function nameField(card, label, placeholder) {
  const wrap = el('label', 'field', label),
    input = el('input');
  Object.assign(input, { type: 'text', maxLength: 40, placeholder, value: card.draft.name });
  input.addEventListener('input', () => {
    card.draft.name = input.value;
    card.touch();
  });
  wrap.append(input);
  return wrap;
}
/* The setting a card shows, as the server has it: an output's own, or its group's (with
 * the group's name as the card's name). */
function savedSetting(target, fans) {
  if (target.kind === 'group') {
    const g = object(fans.groups?.[target.id]);
    return { ...object(g.setting), name: text(g.name) };
  }
  return fans.settings?.[target.id];
}
function groupOf(fans, outputId) {
  return Object.entries(object(fans.groups)).find(([, g]) => values(g?.outputs).includes(outputId))?.[0] ?? null;
}
/* What Save sends for a card. A group's name is its own, never an output's. */
function saveRequest(target, fans, draft) {
  const setting = structuredClone(settingFrom(draft));
  if (target.kind === 'group') {
    const g = object(fans.groups?.[target.id]);
    return [
      'fan-group',
      {
        group: target.id,
        name: setting.name || text(g.name),
        outputs: values(g.outputs),
        setting: { ...setting, name: '' }
      }
    ];
  }
  return ['fan', { output: target.id, setting }];
}
async function saveOutput(card) {
  const version = card.version,
    [op, body] = saveRequest(card.target, object(state.control?.fans), card.draft); // what is sent, as it is now
  if (card.target.kind === 'group' && !body.name) {
    toast('Give the group a name.');
    return;
  }
  card.saving = true;
  card.refreshButtons();
  const ok = await change(op, body);
  card.saving = false;
  if (ok) {
    card.savedAt = Date.now(); // readings asked before this are older than the save
    card.acknowledged = card.target.kind === 'group' ? { ...body.setting, name: body.name } : body.setting; // Undo goes back to this
  }
  if (ok && card.version === version) {
    card.dirty = false;
    toast(
      card.target.kind === 'group' ? 'Saved. Every fan in the group follows it now.' : 'Saved. The fan follows it now.'
    );
  } else if (ok) {
    toast('Saved, but you changed it while it was saving. Select Save setting again to keep your latest change.');
  }
  card.refreshButtons();
}
/* ---------- dialogs: groups, Copy to…, names ---------- */
/* Checkboxes, one per choice ([value, label]); the chosen values. */
function choiceList(choices, chosen = []) {
  const box = el('fieldset', 'choices');
  for (const [value, label] of choices) {
    const wrap = el('label', 'choice'),
      input = el('input');
    Object.assign(input, { type: 'checkbox', value, checked: chosen.includes(value) });
    wrap.append(input, el('span', '', label));
    box.append(wrap);
  }
  box.chosen = () => [...box.querySelectorAll('input:checked')].map(i => i.value);
  return box;
}
function dialogError() {
  const said = el('p', 'dialog-error');
  said.setAttribute('role', 'alert');
  said.hidden = true;
  said.say = message => {
    said.textContent = message;
    said.hidden = false;
  };
  return said;
}
/* Outputs a group may have: its own members and every output in no group. */
function groupableOutputs(fans, group = null) {
  return list(fans.inventory?.outputs).filter(o => {
    const g = groupOf(fans, o.id);
    return g === null || g === group;
  });
}
function textInput(value, placeholder) {
  const input = el('input');
  Object.assign(input, { type: 'text', maxLength: 40, value, placeholder, required: true });
  return input;
}
/* New group, or a group's name and members. A new group starts with the setting of the
 * first output chosen that NekoServer runs (a curve or a fixed speed), else the
 * motherboard's: outputs that had another setting change to it. */
function groupStart(fans, members) {
  const settings = object(fans.settings);
  const from = members.find(id => ['curve', 'fixed'].includes(settings[id]?.mode)) ?? members[0];
  return settingFrom(draftFrom(settings[from], list(fans.inventory?.temps)));
}
function groupDialog(groupId = null) {
  const fans = object(state.control?.fans),
    g = groupId ? object(fans.groups?.[groupId]) : {};
  const outputs = groupableOutputs(fans, groupId);
  const name = textInput(text(g.name), 'e.g. Case fans'),
    label = el('label', 'field', 'Group name');
  label.append(name);
  const choices = choiceList(
    outputs.map(o => [o.id, outputName(o, fans.settings?.[o.id])]),
    values(g.outputs)
  );
  const said = dialogError();
  const save = button(
    groupId ? 'Save group' : 'Create group',
    async () => {
      const members = choices.chosen();
      if (!name.value.trim()) {
        said.say('Give the group a name.');
        return;
      }
      if (members.length < 2) {
        said.say('Choose at least 2 fan outputs.');
        return;
      }
      const setting = groupId ? object(g.setting) : groupStart(fans, members);
      const request = {
        ...(groupId ? { group: groupId } : {}),
        name: name.value.trim(),
        outputs: members,
        setting: { ...setting, name: '' }
      };
      const done = groupId ? 'Group saved.' : 'Group created. Its fans share one setting now.';
      save.disabled = true;
      const answer = await postControl('fan-group', request);
      save.disabled = false;
      if (answer.error === 'E43' && state.control?.access?.pin_set) {
        unlockAndSend([['fan-group', request]], done);
        return;
      }
      if (!answer.ok) {
        said.say(controlMessage(answer));
        return;
      }
      $('dialog').close();
      toast(done);
      void load('control');
    },
    'button'
  );
  openDialog('FANS', groupId ? 'Edit group' : 'New fan group', [
    el(
      'p',
      '',
      groupId
        ? 'An output you take out keeps its current speed. You can then give it a setting of its own.'
        : 'Fans in a group share one setting: one curve or speed for all of them. The group starts with the setting of the first output you choose that has one. You can change it afterwards.'
    ),
    label,
    choices,
    said,
    save
  ]);
  requestAnimationFrame(() => name.focus());
}
async function ungroup(groupId) {
  if (await change('fan-group', { group: groupId, delete: true })) {
    toast('Group removed. Each fan keeps its current speed, and each can have its own setting again.');
  }
}
/* Where a card's setting can be copied: every other output not in a group, and every
 * other group. */
function copyTargets(fans, from) {
  const outputs = list(fans.inventory?.outputs)
    .filter(o => groupOf(fans, o.id) === null && !(from.kind === 'output' && from.id === o.id))
    .map(o => ['output:' + o.id, outputName(o, fans.settings?.[o.id])]);
  const groups = Object.entries(object(fans.groups))
    .filter(([id]) => !(from.kind === 'group' && from.id === id))
    .map(([id, g]) => ['group:' + id, filled('Group: {name}', { name: asGiven(text(g.name)) })]);
  return [...outputs, ...groups];
}
/* The requests that copy a setting to the chosen outputs and groups; each keeps its own
 * name. */
function copyRequests(fans, setting, chosen) {
  return chosen.map(choice => {
    const [kind, ...rest] = choice.split(':'),
      id = rest.join(':');
    const copied = structuredClone(setting);
    if (kind === 'group') {
      const g = object(fans.groups?.[id]);
      return [
        'fan-group',
        { group: id, name: text(g.name), outputs: values(g.outputs), setting: { ...copied, name: '' } }
      ];
    }
    return ['fan', { output: id, setting: { ...copied, name: text(fans.settings?.[id]?.name) } }];
  });
}
function copyDialog(card) {
  const fans = object(state.control?.fans),
    targets = copyTargets(fans, card.target);
  if (!targets.length) {
    toast('There is no other fan output or group to copy to.');
    return;
  }
  const choices = choiceList(targets),
    said = dialogError();
  const go = button(
    'Copy setting',
    async () => {
      const chosen = choices.chosen();
      if (!chosen.length) {
        said.say('Choose where to copy it.');
        return;
      }
      go.disabled = true;
      const requests = copyRequests(fans, settingFrom(card.draft), chosen);
      const answers = await Promise.all(requests.map(([op, body]) => postControl(op, body)));
      const failed = answers.filter(answer => !answer.ok).map(controlMessage);
      const done = counted(chosen.length, { one: 'Copied to {count} place.', other: 'Copied to {count} places.' });
      go.disabled = false;
      void load('control');
      if (answers.some(answer => answer.error === 'E43') && state.control?.access?.pin_set) {
        unlockAndSend(requests, done);
        return;
      }
      if (failed.length) {
        said.say(failed.join(' '));
        return;
      }
      $('dialog').close();
      toast(done);
    },
    'button'
  );
  openDialog('FANS', 'Copy setting to…', [
    el(
      'p',
      '',
      'Copies what this card shows now (saved or not): the mode, the curve or speed, and “Never slower than”. Names stay as they are.'
    ),
    choices,
    said,
    go
  ]);
}
/* Name a fan output or a fan (an empty name gives back the board's own). */
function renameDialog(kind, id, current, fallback) {
  const input = textInput(current, fallback),
    label = el('label', 'field', 'Name');
  input.required = false;
  label.append(input);
  const said = dialogError();
  const form = el('form', 'unlock');
  const save = el('button', 'button', 'Save name');
  save.type = 'submit';
  form.append(label, save);
  form.addEventListener('submit', async e => {
    e.preventDefault();
    const request = { kind, id, name: input.value.trim() };
    const done = request.name ? 'Name saved.' : 'Name removed.';
    save.disabled = true;
    const answer = await postControl('fan-name', request);
    save.disabled = false;
    if (answer.error === 'E43' && state.control?.access?.pin_set) {
      unlockAndSend([['fan-name', request]], done);
      return;
    }
    if (!answer.ok) {
      said.say(controlMessage(answer));
      return;
    }
    $('dialog').close();
    toast(done);
    void load('control');
  });
  openDialog('FANS', kind === 'fan' ? 'Name this fan' : 'Name this output', [
    el('p', '', filled('Leave it empty to use the hardware name ({name}).', { name: technical(fallback) })),
    form,
    said
  ]);
  requestAnimationFrame(() => input.focus());
}

/* ---------- a card: one output, or one group ---------- */
/* The outputs a card sets: its own, or its group's. */
function cardOutputs(target, fans) {
  const ids = target.kind === 'group' ? values(fans.groups?.[target.id]?.outputs) : [target.id];
  return list(fans.inventory?.outputs).filter(o => ids.includes(o.id));
}
/* What the card must know of them: whether they are a Mac's, the lowest speed all of them
 * take, and the range in RPM (of one output; a group's fans can each have another). */
function cardRange(outs) {
  const mac = outs.length > 0 && outs.every(o => o.rpm);
  return {
    mac,
    floor: outs.length ? Math.max(...outs.map(o => (numeric(o.floor) ? o.floor : FAN_FLOOR))) : FAN_FLOOR,
    rpm: mac && outs.length === 1 ? outs[0].rpm : null
  };
}
function outputCard(target, c) {
  const fans = object(c.fans),
    temps = list(fans.inventory?.temps),
    isGroup = target.kind === 'group',
    range = cardRange(cardOutputs(target, fans));
  const card = {
    id: target.id,
    target,
    mac: range.mac,
    floor: range.floor,
    draft: draftFrom(savedSetting(target, fans), temps, range.floor),
    dirty: false,
    saving: false,
    version: 0,
    savedAt: 0,
    acknowledged: savedSetting(target, fans),
    root: el('article', 'card fan-control' + (isGroup ? ' fan-group' : ''))
  };
  const title = el('h3'),
    badgeNode = el('span', 'badge neutral'),
    now = el('p', 'fan-now'),
    note = el('p', 'hint'),
    other = el('div', 'fan-other-program'),
    members = el('div', 'group-members');
  const head = el('div', 'card-heading');
  head.append(title, badgeNode);
  const chips = modeChips(card);
  // The control service never runs a fan below its floor (fans.rs floor_of) or below "Never
  // slower than", so neither does the Speed slider: it shows the speed the fan really gets.
  const say = speedWords(range.rpm);
  const fixed = rangeField(
    'Speed',
    fixedFloor(card.draft, card.floor),
    100,
    Math.max(card.draft.fixed, fixedFloor(card.draft, card.floor)),
    v => {
      card.draft.fixed = v;
      card.touch();
    },
    say
  );
  const curve = el('div', 'curve-box');
  card.editor = curveEditor(
    () => card.draft.points,
    canChange,
    () => card.touch()
  );
  const sensors = sensorPicker(card, temps),
    point = pointFields(card);
  card.editor.onDraw = () => point.show();
  const hysteresis = rangeField(
    'Slow down only after it cools by',
    0,
    10,
    card.draft.hysteresis,
    v => {
      card.draft.hysteresis = v;
      card.touch();
    },
    value => value + ' °C'
  );
  curve.append(sensors, card.editor.svg, point, presetRow(card), hysteresis);
  const minimum = rangeField(
    'Never slower than',
    card.floor,
    100,
    card.draft.min,
    v => {
      card.draft.min = v;
      raiseFixed(fixed, card.draft, card.floor);
      card.touch();
    },
    say
  );
  const save = button('Save setting', () => saveOutput(card), 'button small');
  const undo = button('Undo changes', () => {
    card.draft = draftFrom(card.acknowledged, temps, card.floor);
    card.dirty = false;
    card.editor.selected = -1;
    card.rebuild();
  });
  const copy = button('Copy setting to…', () => copyDialog(card));
  const actions = el('div', 'fan-actions');
  actions.append(save, undo, copy);
  const extra = [copy];
  if (isGroup) {
    const edit = button('Edit members…', () => groupDialog(target.id)),
      split = button('Ungroup', () => ungroup(target.id));
    actions.append(edit, split);
    extra.push(edit, split);
  }
  const naming = el('details', 'more');
  naming.append(
    el('summary', '', isGroup ? 'Rename this group' : 'Name this output'),
    nameField(card, isGroup ? 'Group name' : 'Name (optional)', isGroup ? 'e.g. Case fans' : 'e.g. CPU fan')
  );
  card.root.append(head, now, note, other);
  if (isGroup) {
    card.root.append(members);
  }
  const controls = el('div', 'fan-controls');
  controls.append(chips, fixed, curve, minimum, naming, actions);
  card.root.append(controls);
  card.refreshButtons = () => {
    const allowed = canChange();
    save.disabled = !card.dirty || card.saving || !allowed;
    undo.disabled = !card.dirty || card.saving;
    for (const n of card.root.querySelectorAll(
      'input, select, .chips button, .curve-sensors button, .curve-point button'
    )) {
      n.disabled = !allowed;
    }
    for (const b of [...extra, ...members.querySelectorAll('button'), ...other.querySelectorAll('button')]) {
      b.disabled = !allowed || card.saving;
    }
    point.show();
  };
  card.rebuild = () => {
    for (const b of chips.children) {
      b.setAttribute('aria-pressed', String(b.dataset.mode === card.draft.mode));
    }
    fixed.hidden = card.draft.mode !== 'fixed';
    curve.hidden = card.draft.mode !== 'curve';
    minimum.hidden = card.draft.mode === 'auto';
    // Every control and label shows the draft (after Undo, or a change elsewhere).
    for (const [field, value] of [
      [fixed, card.draft.fixed],
      [minimum, card.draft.min],
      [hysteresis, card.draft.hysteresis]
    ]) {
      field.querySelector('input').value = value;
      field.querySelector('output').textContent = field.say(value);
    }
    naming.querySelector('input').value = card.draft.name;
    sensors.render();
    card.editor.draw();
    card.refreshButtons();
  };
  // Every edit has a number, so a save only clears the edits it actually sent.
  card.touch = () => {
    card.dirty = true;
    card.version += 1;
    card.refreshButtons();
  };
  card.edited = () => {
    card.touch();
    card.rebuild();
  };
  card.update = data => updateOutput(card, data, { title, badgeNode, now, note, members, other, controls });
  card.rebuild();
  card.update(c);
  return card;
}
const OUTPUT_STATES = {
  controlled: ['running', 'Controlled by NekoServer'],
  auto: ['neutral', BOARD_CONTROL],
  stuck: ['warning', 'Couldn’t return fan control to the motherboard']
};
const MAC_OUTPUT_STATES = {
  controlled: OUTPUT_STATES.controlled,
  auto: ['neutral', MAC_CONTROL],
  stuck: ['warning', 'Couldn’t return fan control to the Mac']
};
/* A card's badge: its look and words, for the state `mode` of its outputs. */
function outputBadge(mode, mac, program) {
  if (mode === 'program') {
    return ['neutral', filled('Controlled by {program}', { program: technical(text(program?.name)) })];
  }
  const states = mac ? MAC_OUTPUT_STATES : OUTPUT_STATES;
  return states[mode] || states.auto;
}
/* A group's badge: the most serious of its outputs' states. */
function groupState(modes) {
  return ['stuck', 'controlled', 'program', 'auto'].find(m => modes.includes(m)) || 'auto';
}
/* The fans an output drives: the one it is known to (a Mac's), or those Detect fans found. */
function linkedFans(out, setting, inventory) {
  const ids = out.fan ? [out.fan] : values(setting?.fans);
  return list(inventory.fans).filter(f => ids.includes(f.id));
}
/* Another program and a Mac's fan (state.control.fans.program): what the card says of it,
 * and whether it offers to let NekoServer control the fan. Null when it says nothing. */
function otherProgram(live, program, mac) {
  const state = text(program?.state);
  if (!mac) {
    return null;
  }
  if (!state) {
    return live.why === 'checking'
      ? { words: 'NekoServer is checking whether another program controls this fan.', offer: false }
      : null;
  }
  const named = {
    program: technical(text(program.name)),
    restart: technical('sudo systemctl restart ' + text(program.unit)),
    stop: technical('sudo systemctl disable --now ' + text(program.unit))
  };
  if (state === 'returning') {
    return {
      words: filled(
        'The Mac controls this fan. NekoServer couldn’t start {program} again yet and keeps trying.',
        named
      ),
      offer: false
    };
  }
  if (!program.can_stop) {
    return {
      words: filled(
        '{program} controls this fan, and NekoServer can’t switch it off. To set the fan here, run {stop} on the server.',
        named
      ),
      offer: false
    };
  }
  if (state === 'at_start') {
    return { words: filled('{program} starts with the server and then controls this fan.', named), offer: true };
  }
  if (live.why === 'program_waits') {
    return {
      words: filled(
        '{program} is running, so NekoServer doesn’t set this fan. The Mac controls it for now. For {program} to control it, run {restart} on the server.',
        named
      ),
      offer: true
    };
  }
  return { words: filled('NekoServer doesn’t set this fan while {program} is running.', named), offer: true };
}
/* The setting a fan gets when NekoServer takes it over: the one on its card, or the curve a
 * new card starts with, following the processor's temperature where there is one. */
function takeOverDraft(draft, temps) {
  if (draft.mode !== 'auto') {
    return draft;
  }
  const processor = temps.find(t => t.chip === 'coretemp' && numeric(t.value));
  return { ...draft, mode: 'curve', sensors: processor ? [processor.id] : draft.sensors };
}
function takeOverDialog(card) {
  const fans = object(state.control?.fans),
    program = object(fans.program),
    named = { program: technical(text(program.name)) };
  if (!state.control?.access?.signed_in && state.control?.access?.pin_set) {
    unlockDialog(
      () => takeOverDialog(card),
      'FANS',
      filled('Switching off {program} needs the PIN you chose during setup.', named)
    );
    return;
  }
  const draft = takeOverDraft(card.draft, list(fans.inventory?.temps));
  const [, body] = saveRequest(card.target, fans, draft);
  const go = button(
    TAKE_FAN_OVER,
    async () => {
      go.disabled = true;
      const ok = await change('fan-take-over', body);
      $('dialog').close();
      if (ok) {
        card.savedAt = Date.now();
        card.dirty = false;
        toast('NekoServer controls this fan now.');
      }
    },
    'button'
  );
  openDialog('FANS', TAKE_FAN_OVER, [
    el(
      'p',
      '',
      filled('NekoServer stops {program} and keeps it from starting, so that two programs never set one fan.', named)
    ),
    el(
      'p',
      '',
      card.draft.mode === 'auto'
        ? 'The fan then follows the temperature with the Balanced curve, which you can change on its card.'
        : 'The fan then follows the setting on its card.'
    ),
    el(
      'p',
      '',
      filled(
        'To undo this, choose “{mode}” for every fan here. NekoServer then puts {program} back as it was before.',
        { ...named, mode: MAC_CONTROL }
      )
    ),
    go
  ]);
}
/* The card's part about another program. While that program controls a fan NekoServer has
 * no setting for, it is the card's one choice: the speed controls are left out. */
function updateOtherProgram(card, lives, fans, parts) {
  const live = lives.find(l => l.why) || object(lives[0]);
  const said = otherProgram(live, fans.program, card.mac);
  const key = JSON.stringify(said);
  if (parts.other.dataset.key !== key) {
    parts.other.dataset.key = key;
    parts.other.replaceChildren(
      ...(said ? [hint(said.words)] : []),
      ...(said?.offer ? [button(TAKE_FAN_OVER, () => takeOverDialog(card), 'button small')] : [])
    );
  }
  const inTheWay = !!said && fans.program?.state !== 'returning';
  const set = ['curve', 'fixed'].includes(object(card.acknowledged).mode);
  parts.controls.hidden = inTheWay && !set;
}
function memberLine(out, fans, inventory, names) {
  const saved = fans.settings?.[out.id],
    live = object(fans.state?.[out.id]);
  return joined([
    pct(firstOf([[numeric(live.percent), live.percent]], out.value)),
    ...linkedFans(out, saved, inventory).map(f =>
      filled('{fan} {speed}', { fan: asGiven(fanName(f, names)), speed: rpm(f.value) })
    )
  ]);
}
function updateOutput(card, c, parts) {
  const fans = object(c.fans),
    inventory = object(fans.inventory),
    names = object(fans.fan_names),
    saved = savedSetting(card.target, fans);
  adoptSaved(card, draftFrom(saved, list(inventory.temps), card.floor), saved);
  updateOtherProgram(
    card,
    cardOutputs(card.target, fans).map(o => object(fans.state?.[o.id])),
    fans,
    parts
  );
  if (card.target.kind === 'group') {
    updateGroupCard(card, fans, inventory, names, parts);
  } else {
    updateOutputCard(card, fans, inventory, names, parts, saved);
  }
  const temperature = curveTemperature(card.draft.sensors, list(inventory.temps));
  card.editor.marker(temperature, Math.max(card.draft.min, curveDuty(card.draft.points, temperature)));
  card.refreshButtons();
}
/* The server's setting taken by a card that is not being edited (changed on another device). */
function adoptSaved(card, fresh, saved) {
  // A reading asked for before the last save shows the old setting: never adopt it.
  if ((state.controlAsked ?? 0) < card.savedAt) {
    return;
  }
  card.acknowledged = saved; // the server's setting (also from another device)
  const idle = !card.dirty && !card.saving && card.editor.dragging < 0;
  if (idle && JSON.stringify(fresh) !== JSON.stringify(card.draft)) {
    card.draft = fresh; // changed elsewhere (another device)
    card.rebuild();
  }
}
/* A group's card: its name, its members' state and one line for each member. */
function updateGroupCard(card, fans, inventory, names, parts) {
  const g = object(fans.groups?.[card.id]),
    outs = values(g.outputs)
      .map(id => list(inventory.outputs).find(o => o.id === id))
      .filter(Boolean);
  parts.title.textContent = text(g.name, 'Fan group');
  const [look, label] = outputBadge(groupState(outs.map(o => object(fans.state?.[o.id]).mode)), card.mac, fans.program);
  parts.badgeNode.className = 'badge ' + look;
  parts.badgeNode.textContent = label;
  parts.now.textContent = counted(outs.length, {
    one: '{count} fan output uses this setting',
    other: '{count} fan outputs share this setting'
  });
  const notes = [...new Set(outs.map(o => text(object(fans.state?.[o.id]).note)).filter(Boolean))];
  const unknown = outs.some(o => !linkedFans(o, fans.settings?.[o.id], inventory).length);
  parts.note.textContent =
    notes.join(' ') ||
    (unknown ? 'NekoServer doesn’t know yet which fans some outputs drive. Use Detect fans to find out.' : '');
  const key = outs.map(o => o.id + '=' + text(fans.settings?.[o.id]?.name)).join('|');
  if (parts.members.dataset.key !== key) {
    parts.members.dataset.key = key;
    parts.members.replaceChildren(
      ...outs.map(o => {
        const row = el('div', 'group-member');
        const name = outputName(o, fans.settings?.[o.id]);
        row.append(
          el('strong', '', name),
          el('span', 'member-now'),
          button('Rename', () => renameDialog('output', o.id, text(fans.settings?.[o.id]?.name), outputName(o, {})))
        );
        row.dataset.output = o.id;
        return row;
      })
    );
  }
  for (const row of parts.members.children) {
    const o = outs.find(x => x.id === row.dataset.output);
    row.querySelector('.member-now').textContent = o ? memberLine(o, fans, inventory, names) : '';
  }
}
/* One fan output's card: its name, its state and what it drives now. */
function updateOutputCard(card, fans, inventory, names, parts, saved) {
  const out = list(inventory.outputs).find(o => o.id === card.id) || {};
  const live = object(fans.state?.[card.id]);
  parts.title.textContent = outputName(out, saved);
  const [look, label] = outputBadge(live.mode, card.mac, fans.program);
  parts.badgeNode.className = 'badge ' + look;
  parts.badgeNode.textContent = label;
  const linked = linkedFans(out, saved, inventory);
  parts.now.textContent = filled('Now {reading}', { reading: memberLine(out, fans, inventory, names) });
  parts.note.textContent = text(
    live.note,
    linked.length ? '' : 'NekoServer doesn’t know yet which fan this drives. Use Detect fans to find out.'
  );
}

/* ---------- detect ---------- */
function startDetect() {
  openDialog('FANS', 'Detect fans', [
    el(
      'p',
      '',
      'NekoServer sets every fan to full speed, then slows one output at a time to see which fan follows. It takes about 10 seconds per output, and the server is loud while it runs.'
    ),
    el(
      'p',
      '',
      'It stops automatically if anything gets hot, and you can select Stop detection at any time. Afterwards, the motherboard controls the fans again.'
    ),
    button(
      'Start detection',
      async () => {
        $('dialog').close();
        await change('detect', {});
      },
      'button'
    )
  ]);
}
/* Fans whose speed Linux reads while it has no output to set any of them (a laptop's, say). */
function fansOnlyRead(fans) {
  const inventory = object(fans.inventory);
  return list(inventory.fans).length > 0 && !list(inventory.outputs).length;
}
/* No fan here is waiting to be found: there is no output, or each is known to drive its own
 * fan (a Mac's). */
function nothingToDetect(fans) {
  const inventory = object(fans.inventory);
  return list(inventory.fans).length > 0 && list(inventory.outputs).every(o => o.fan);
}
/* What the Fans & lights page says when there is no fan output to show. */
function noOutputsSaid(fans) {
  if (!fansOnlyRead(fans)) {
    return 'NekoServer found no fans on this server. Many motherboards need a sensor driver first (see Help, “Fans don’t change”).';
  }
  return counted(list(fans.inventory.fans).length, {
    one: 'NekoServer can read this server’s fan but can’t control it. The computer itself or another program controls it. You don’t need to do anything.',
    other:
      'NekoServer can read this server’s fans but can’t control them. The computer itself or another program controls them. You don’t need to do anything.'
  });
}
function detectRow(fans) {
  const d = object(fans.detect);
  if (d.running) {
    const row = el('div', 'detect running');
    row.append(
      el('strong', '', text(d.step, 'Detecting fans…')),
      meter((count(d.done) / Math.max(1, count(d.total))) * 100),
      button('Stop detection', () => change('detect-cancel', {}))
    );
    return [row];
  }
  const parts = nothingToDetect(fans) ? [] : [button('Detect fans', startDetect, 'button small')];
  // A group needs two outputs that are in no group yet.
  if (groupableOutputs(fans).length >= 2) {
    const make = button('New group', () => groupDialog(), 'button small secondary');
    make.disabled = !canChange();
    parts.push(make);
  }
  if (fans.recovery) {
    parts.unshift(el('p', 'hint reason', text(fans.recovery)));
  }
  if (d.error) {
    parts.push(hint(text(d.error)));
  }
  if (d.result) {
    parts.push(hint('Detection finished. Each output below lists the fans it drives.'));
  }
  return parts;
}
function outputsBadge(c) {
  if (state.controlError) {
    return ['warning', filled('Unavailable ({code})', { code: state.controlError })];
  }
  if (!c) {
    return ['unknown', 'Waiting'];
  }
  if (c.fans?.enabled === false) {
    return ['neutral', 'Off'];
  }
  const outputs = list(c.fans?.inventory?.outputs);
  if (outputs.length) {
    return ['neutral', counted(outputs.length, { one: '{count} output', other: '{count} outputs' })];
  }
  return fansOnlyRead(object(c.fans)) ? ['neutral', 'Speed only'] : ['unknown', 'None found'];
}
/* The cards the page shows, in order: each group (its outputs are inside it), then each
 * output in no group. */
function fanTargets(fans) {
  const groups = Object.keys(object(fans.groups)).map(id => ({ kind: 'group', id }));
  const outputs = list(fans.inventory?.outputs)
    .filter(o => groupOf(fans, o.id) === null)
    .map(o => ({ kind: 'output', id: o.id }));
  return [...groups, ...outputs];
}
function renderOutputs(c) {
  const fans = object(c.fans),
    targets = fanTargets(fans);
  const key =
    targets.map(t => t.kind + ':' + t.id).join('|') +
    '#' +
    Object.values(object(fans.groups))
      .map(g => values(g?.outputs).join(','))
      .join('|') +
    '#' +
    list(fans.inventory?.temps)
      .map(t => t.id)
      .join('|') +
    '#' +
    list(fans.inventory?.fans).length +
    '#' +
    JSON.stringify(list(fans.inventory?.outputs).map(o => o.rpm ?? null)); // a Mac's fan's range
  if (key !== cooling.outputsKey) {
    cooling.outputsKey = key;
    cooling.outputs = new Map(targets.map(t => [t.kind + ':' + t.id, outputCard(t, c)]));
    put(
      'fan-outputs',
      targets.length ? [...cooling.outputs.values()].map(card => card.root) : [empty(noOutputsSaid(fans))]
    );
    return;
  }
  for (const card of cooling.outputs.values()) {
    card.update(c);
  }
}
/* Every fan (speed sensor), with its name and the output that drives it. */
function fanRows(c) {
  const fans = object(c.fans),
    inventory = object(fans.inventory),
    names = object(fans.fan_names);
  return list(inventory.fans).map(f => {
    const own = list(inventory.outputs).some(o => o.fan === f.id);
    const output = list(inventory.outputs).find(o => values(fans.settings?.[o.id]?.fans).includes(f.id));
    return {
      id: f.id,
      name: fanName(f, names),
      own: text(names[f.id]),
      board: fanName(f, {}),
      speed: rpm(f.value),
      on: firstOf(
        [
          [own, ''], // a Mac's fan has a card of its own
          [output, filled('On {output}', { output: asGiven(outputName(object(output), fans.settings?.[output?.id])) })],
          [nothingToDetect(fans), 'NekoServer reads its speed only.']
        ],
        'Not linked to an output yet. Use Detect fans to find it.'
      )
    };
  });
}
function renderFanList(c) {
  const rows = fanRows(c);
  const key = rows.map(r => r.id + '=' + r.name + '=' + r.on).join('|');
  if (key === cooling.fansKey) {
    for (const node of $('fan-loose').querySelectorAll('[data-fan]')) {
      node.querySelector('.fan-speed').textContent = rows.find(r => r.id === node.dataset.fan)?.speed || '—';
    }
  } else {
    cooling.fansKey = key;
    const cards = rows.map(r => {
      const card = el('div', 'fan-item');
      card.dataset.fan = r.id;
      const words = el('div', 'fan-item-words');
      words.append(el('strong', '', r.name), el('span', 'hint', r.on));
      card.append(
        words,
        el('span', 'fan-speed', r.speed),
        button('Rename', () => renameDialog('fan', r.id, r.own, r.board))
      );
      return card;
    });
    put('fan-loose', rows.length ? [el('h3', 'fan-list-title', 'Fans'), el('div', 'fan-list', '')] : []);
    $('fan-loose')
      .querySelector('.fan-list')
      ?.replaceChildren(...cards);
  }
  for (const b of $('fan-loose').querySelectorAll('button')) {
    b.disabled = !canChange();
  }
}

/* ---------- lighting ---------- */
function lightEffects(d) {
  return list(d.effects).filter(e => !['Direct', 'Custom', 'Static'].includes(text(e.name)));
}
function lightChosen(d) {
  const chosen = object(d.chosen);
  return {
    color: text(chosen.color, text(d.color, '#ffffff')),
    brightness: numeric(chosen.brightness) ? chosen.brightness : 100,
    effect: text(chosen.effect),
    off: chosen.off === true
  };
}
function sendLight(key, body) {
  return change('light', { device: key, ...body });
}
/* Moving a slider sends the last value a moment after it stops. */
function debounced(fn, ms = 250) {
  let timer;
  const call = value => {
    clearTimeout(timer);
    timer = setTimeout(() => fn(value), ms);
  };
  call.cancel = () => clearTimeout(timer); // a later action (Turn off) wins over it
  return call;
}
function effectSelect(d, chosen, key) {
  const wrap = el('label', 'field', 'Effect'),
    select = el('select');
  for (const [value, name] of [['', 'Steady colour'], ...lightEffects(d).map(e => [e.name, e.name])]) {
    const option = el('option', '', name);
    option.value = value;
    select.append(option);
  }
  select.value = chosen.effect;
  select.addEventListener('change', () => sendLight(key, { effect: select.value, off: false }));
  wrap.append(select);
  return wrap;
}
/* Effects such as a rainbow make their own colours: OpenRGB can't dim them. */
function effectMakesColours(d, effect) {
  return !!effect && list(d.effects).some(e => e.name === effect && e.takes_color === false);
}
/* A control shows the server's value unless someone is using it right now. */
function showIfIdle(input, value, heldUntil) {
  if (document.activeElement === input || Date.now() < heldUntil) {
    return;
  }
  if (input.value !== String(value)) {
    input.value = value;
  }
}
const LIGHT_ON = 'Turn light on';
const LIGHT_OFF = 'Turn light off';
function lightCard(d) {
  const key = text(d.key),
    chosen = lightChosen(d),
    root = el('article', 'card light');
  let held = 0; // until when the person's own edit wins over refreshed values
  const hold = () => {
    held = Date.now() + 2500;
  };
  const swatch = el('span', 'swatch');
  const head = el('div', 'card-heading');
  head.append(el('h3', '', text(d.name, 'Lighting')), swatch);
  const colorWrap = el('label', 'field', 'Colour'),
    color = el('input');
  Object.assign(color, { type: 'color', value: chosen.color });
  const sendColor = debounced(v => sendLight(key, { color: v, off: false }));
  color.addEventListener('input', () => {
    hold();
    swatch.style.setProperty('--swatch', color.value);
    sendColor(color.value);
  });
  colorWrap.append(color);
  const sendBrightness = debounced(v => sendLight(key, { brightness: v, off: false }));
  const brightness = rangeField('Brightness', 0, 100, chosen.brightness, v => {
    hold();
    sendBrightness(v);
  });
  const effect = effectSelect(d, chosen, key);
  effect.addEventListener('change', hold);
  const power = button(chosen.off ? LIGHT_ON : LIGHT_OFF, () => {
    card.cancelQueued();
    void sendLight(key, { off: !lightChosen(cooling.lights.get(key).data).off });
  });
  const own = hint('This effect makes its own colours, so colour and brightness don’t apply to it.');
  root.append(
    head,
    el(
      'p',
      'hint',
      joined([
        text(d.kind),
        d.leds ? counted(d.leds, { one: '{count} light', other: '{count} lights' }) : '',
        text(d.location)
      ])
    ),
    colorWrap,
    brightness,
    effect,
    own,
    power
  );
  const card = { root, data: d };
  // Edits still waiting to be sent; any later action on this light wins over them.
  card.cancelQueued = () => {
    sendColor.cancel();
    sendBrightness.cancel();
  };
  card.update = next => {
    card.data = next;
    const now = lightChosen(next);
    swatch.style.setProperty('--swatch', now.color);
    swatch.classList.toggle('off', now.off);
    power.textContent = now.off ? LIGHT_ON : LIGHT_OFF;
    // After "Apply to all" or a change on another device, the controls follow.
    showIfIdle(color, now.color, held);
    const level = brightness.querySelector('input');
    showIfIdle(level, now.brightness, held);
    if (Date.now() >= held && document.activeElement !== level) {
      brightness.querySelector('output').textContent = now.brightness + '%';
    }
    showIfIdle(effect.querySelector('select'), now.effect, held);
    const ownColours = effectMakesColours(next, now.effect);
    own.hidden = !ownColours;
    for (const n of root.querySelectorAll('input, select, button')) {
      n.disabled = !canChange();
    }
    color.disabled = color.disabled || ownColours;
    brightness.querySelector('input').disabled = !canChange() || ownColours;
  };
  card.update(d);
  return card;
}
/* Every light, one after another: the control service changes one light at a time, so
 * requests sent at once wait in turn and the later ones time out on the page. */
async function toAllLights(body) {
  const cards = [...cooling.lights.values()];
  for (const card of cards) card.cancelQueued();
  for (const card of cards) {
    if (!(await sendLight(card.data.key, body))) return;
  }
}
function applyAll(color, brightness) {
  return toAllLights({ color, brightness, off: false, effect: '' });
}
function allOff() {
  return toAllLights({ off: true });
}
function allLightsRow() {
  const row = el('div', 'light-all'),
    color = el('input');
  Object.assign(color, { type: 'color', value: '#c4b3fa' });
  color.setAttribute('aria-label', 'Colour for all lights');
  let level = 100;
  row.append(
    color,
    rangeField('Brightness', 0, 100, level, v => {
      level = v;
    }),
    button('Apply to all lights', () => applyAll(color.value, level), 'button small'),
    button('Turn all lights off', allOff)
  );
  return row;
}
const LIGHT_STATES = {
  detected: ['neutral', null, ''],
  none_reported: [
    'unknown',
    'None found',
    'OpenRGB is running but found no lights. Memory and motherboard lights may need the server to restart once after setup (see Help, “Lights don’t change”).'
  ],
  not_running: [
    'warning',
    'OpenRGB not running',
    'OpenRGB is not running, so you can’t change the lights. Help shows the command to check it.'
  ]
};
/* What this server's Linux doesn't offer (lights.missing), when that is why there is no
 * lighting: the program's name in Linux, and what the panel says. */
const LIGHTS_MISSING = {
  openrgb:
    'RGB lighting is switched on in setup, but this server’s Linux doesn’t offer OpenRGB, the program that controls the lights. So there is nothing to set here.',
  'systemd-socket-proxyd':
    'RGB lighting is switched on in setup, but this server’s Linux doesn’t have {program}, which NekoServer needs to keep other programs away from the lights. So there is nothing to set here.'
};
/* The lights' panel: the look and label of its badge, and what it says with no lights in it. */
function lightState(c) {
  const lights = object(c.lights);
  if (lights.status === 'not_available') {
    const said = LIGHTS_MISSING[lights.missing] || LIGHTS_MISSING.openrgb;
    return ['neutral', 'Not available', filled(said, { program: technical(lights.missing) })];
  }
  if (lights.status === 'disabled') {
    // Lighting needs fan control: with that switched off, it is the setting to change.
    const setting = technical(c.fans?.enabled === false ? FAN_CONTROL_OFF : RGB_OFF);
    return [
      'neutral',
      'Off',
      filled('RGB lighting is switched off in setup, so NekoServer leaves your lights alone. (Setting: {setting}.)', {
        setting
      })
    ];
  }
  return LIGHT_STATES[lights.status] || LIGHT_STATES.not_running;
}
function renderLights(c) {
  const devices = list(object(c.lights).devices);
  const [look, label, message] = lightState(c);
  setBadge('light-state', look, label || counted(devices.length, { one: '{count} device', other: '{count} devices' }));
  $('light-all').hidden = devices.length < 2;
  const key = devices.map(d => d.key).join('|');
  if (key !== cooling.lightsKey || !devices.length) {
    cooling.lightsKey = key;
    cooling.lights = new Map(devices.map(d => [d.key, lightCard(d)]));
    put('lights', devices.length ? [...cooling.lights.values()].map(card => card.root) : [empty(message)]);
  }
  for (const d of devices) {
    cooling.lights.get(d.key)?.update(d);
  }
  if ($('light-all').childElementCount === 0) {
    put('light-all', [allLightsRow()]);
  }
  for (const n of $('light-all').querySelectorAll('input, button')) {
    n.disabled = !canChange();
  }
}

function renderCooling() {
  const c = state.control;
  setBadge('fan-state', ...outputsBadge(c));
  const onMac = cardRange(list(c?.fans?.inventory?.outputs)).mac;
  if (onMac) {
    for (const [id, words] of Object.entries(MAC_FAN_WORDS)) {
      $(id).textContent = words;
    }
  }
  if (!c) {
    const waiting = state.controlError ? codeLine(state.controlError) : 'Looking for fans and lights…';
    put('fan-outputs', [empty(waiting)]);
    put('lights', [empty(waiting)]);
    cooling.outputsKey = cooling.fansKey = cooling.lightsKey = '';
    return;
  }
  put('control-access', accessRow(object(c.access)));
  if (c.fans?.enabled === false) {
    // Fan control switched off in setup: the motherboard runs every fan.
    put('fan-detect', []);
    put('fan-outputs', [
      empty(
        filled(
          onMac
            ? 'Fan control is switched off in setup, so the Mac runs every fan. To set curves here, switch it on in setup and run setup again. (Setting: {setting}.)'
            : 'Fan control is switched off in setup, so the motherboard runs every fan. To set curves here, switch it on in setup and run setup again. (Setting: {setting}.)',
          { setting: technical(FAN_CONTROL_OFF) }
        )
      )
    ]);
    cooling.outputsKey = cooling.fansKey = '';
    put('fan-loose', []);
  } else {
    put('fan-detect', detectRow(object(c.fans)));
    renderOutputs(c);
    renderFanList(c);
  }
  renderLights(c);
}

/* ---------- processes ---------- */
const PROCESS_STATES = {
  R: 'running',
  S: 'waiting',
  D: 'waiting for disk',
  Z: 'finished (zombie)',
  T: 'paused',
  I: 'idle'
};
const byPid = (a, b) => count(a.pid) - count(b.pid);
const biggestFirst = key => (a, b) => (numeric(b[key]) ? b[key] : -1) - (numeric(a[key]) ? a[key] : -1) || byPid(a, b);
const PROCESS_SORTS = {
  name: (a, b) => text(a.name).localeCompare(text(b.name)),
  pid: byPid,
  cpu: biggestFirst('cpu'),
  memory: biggestFirst('memory')
};
function appName(row) {
  return row.app && CATALOG[row.app] ? appSpec(row.app).name : '';
}
/* A process's own name for withFocus: its number and start time, as a number is used again
 * by a new process once the old one has ended. */
function processKey(r) {
  return 'process-' + r.pid + '-' + r.start;
}
/* The Processes table's columns that hold words; the others hold numbers. */
const WORD_COLUMNS = new Set(['process', 'app']);
function processRow(r) {
  const tr = el('tr');
  const closing = r.kind === 'desktop' && desktopAction(r)?.state === 'running' ? desktopAction(r) : null;
  const owner =
    appName(r) ||
    (r.kind === 'desktop' ? filled('{app} (desktop)', { app: asGiven(text(r.desktop, 'Desktop app')) }) : '—');
  // Each cell: its column, the column's name (shown above it on a phone), what it says.
  const cells = [
    ['process', 'Process', text(r.name, '?'), closing ? closing.message : PROCESS_STATES[r.state]],
    ['app', 'App', owner],
    ['cpu', 'CPU', pct(r.cpu)],
    ['memory', 'Memory', bytes(r.memory)],
    ['pid', 'Process ID', r.pid]
  ];
  for (const [column, label, value, sub] of cells) {
    const td = el('td', WORD_COLUMNS.has(column) ? '' : 'num');
    td.dataset.label = label;
    td.append(el('span', '', value));
    if (sub) {
      td.append(el('small', closing && column === 'process' ? 'busy' : '', sub));
    }
    if (column === 'process') {
      // Its own focus name: a refresh that reorders the rows gives the keyboard focus back
      // to this process, never to another one of the same name (withFocus).
      td.append(
        keyed(
          menuButton(text(r.name, 'this program'), () => processMenu(r)),
          processKey(r)
        )
      );
    }
    tr.append(td);
  }
  tr.addEventListener('contextmenu', e => {
    e.preventDefault();
    openMenu(processMenu(r), e);
  });
  return tr;
}
/* Why the table is empty: the list could not be fetched (said first), has not come yet,
 * has nothing the search finds (among only the busiest when the list is cut off), or has
 * nothing at all. `query`: what was typed in the search box. */
/* How many processes the list holds, as a number to read ("5,000"): past the server's
 * limit it holds only that many of them (live.rs MAX_PROCESSES). */
function listedProcesses(rows) {
  return rows.length.toLocaleString('en-GB');
}
function noProcessesMessage(query) {
  const p = state.processes;
  if (state.processError || !p) {
    return state.processError ? codeLine(state.processError) : 'Loading…';
  }
  const rows = list(p.rows);
  if (query && rows.length) {
    return p.truncated
      ? filled('No matches among the {count} listed processes', { count: listedProcesses(rows) })
      : 'No matching processes.';
  }
  return count(p.skipped)
    ? 'No processes to display. Some process details were unavailable.'
    : 'No processes to display';
}
function noProcessesRow(query) {
  const tr = el('tr'),
    td = el('td', 'empty', noProcessesMessage(query));
  td.colSpan = 5;
  tr.append(td);
  return tr;
}
/* The Processes badge: the error, how many processes there are (all of them, running or
 * not, also past the ones listed: the server counts every one), with what the search found
 * beside it, or "Waiting" before the first list came. */
function processCount(p, rows, query, found) {
  if (state.processError) {
    return filled('Unavailable ({code})', { code: state.processError });
  }
  if (!state.processes) {
    return 'Waiting';
  }
  const all = counted(numeric(p.count) ? p.count : rows.length, { one: '{count} process', other: '{count} processes' });
  const parts = [all, ...processStates(p.by_state)];
  return query
    ? joined([counted(found.length, { one: '{count} match', other: '{count} matches' }), ...parts])
    : joined(parts);
}
/* How many of them run and how many are paused right now, from the server's count by state
 * (live.rs by_state, the kernel's letters, counted before the list is cut off); nothing
 * from a server that does not send it. */
function processStates(byState) {
  if (!byState || typeof byState !== 'object' || Array.isArray(byState)) {
    return [];
  }
  const running = count(byState.R),
    paused = count(byState.T);
  return [
    counted(running, { one: '{count} running', other: '{count} running' }),
    paused ? counted(paused, { one: '{count} paused', other: '{count} paused' }) : ''
  ];
}
/* Whether a process row is found by what was typed in the search box: its name, its app's
 * name, its app's id (the same in every language) or its number. */
function processMatches(r, query) {
  return (text(r.name) + ' ' + appName(r) + ' ' + text(r.app) + ' ' + r.pid).toLowerCase().includes(query);
}
function renderProcesses() {
  const p = object(state.processes),
    rows = list(p.rows);
  const query = $('process-search').value.trim().toLowerCase();
  const shown = rows.filter(r => processMatches(r, query));
  shown.sort(PROCESS_SORTS[$('process-sort').value] || PROCESS_SORTS.cpu);
  const pages = Math.max(1, Math.ceil(shown.length / 50));
  state.processPage = Math.min(state.processPage, pages - 1);
  setBadge('process-count', state.processError ? 'warning' : 'neutral', processCount(p, rows, query, shown));
  const page = shown.slice(state.processPage * 50, (state.processPage + 1) * 50);
  put('process-rows', page.length ? page.map(processRow) : [noProcessesRow(query)]);
  $('process-page').textContent = filled('Page {page} of {pages}', { page: state.processPage + 1, pages });
  $('process-prev').disabled = state.processPage === 0;
  $('process-next').disabled = state.processPage >= pages - 1;
  $('process-note').textContent = sentences(
    '100% CPU means one full core, so busy programs can go above 100%.',
    PROCESS_MENU_HOW,
    p.truncated ? filled('Only the {count} busiest are listed.', { count: listedProcesses(rows) }) : '',
    count(p.skipped) ? 'Some process details were unavailable.' : ''
  );
}

/* ---------- app controls ----------
 * Right-click (or ⋯, or the context-menu key) on an app or a program, like a task
 * manager. Every action needs the PIN, also on the server itself, and the control
 * service checks it again: only whole server apps restart (their database keeps
 * running), only apps opened on the desktop close, and nothing runs while a backup or
 * the monthly update does. Progress and the result come back through /api/control. */
function appActions() {
  return list(state.control?.apps?.actions);
}
function actionFor(key) {
  return appActions().find(a => a.key === key) || null;
}
function desktopAction(row) {
  return appActions().find(a => a.kind === 'desktop' && (a.pid === row.pid || closingItsApp(a, row))) || null;
}
/* Whether a close at work is for the desktop app a process row belongs to: the same app
 * path (the control service's target). A live service of 2.0.0-rc.13 or earlier sends
 * no desktop_path, only the app's name, so then the names are compared. */
function closingItsApp(action, row) {
  if (action.state !== 'running') return false;
  return typeof row.desktop_path === 'string' ? action.target === row.desktop_path : action.label === row.desktop;
}
function actionNote(action) {
  const note = el('p', 'action-note ' + (action.state === 'done' ? 'pass' : 'warning'), text(action.message));
  note.setAttribute('role', 'status');
  return note;
}
/* A backup or update the collector saw running: app restarts wait for it. */
function runningJob() {
  const job = list(state.status?.backups).find(j => j.status === 'running');
  return job ? jobName(job) : null;
}
function menuButton(name, items) {
  const b = button('⋯', e => openMenu(items(), e), 'menu-button');
  b.setAttribute('aria-haspopup', 'menu');
  b.setAttribute('aria-label', filled('Actions for {name}', { name: asGiven(name) }));
  return b;
}
function restartItem(id) {
  const name = appSpec(id)?.name || id,
    busy = runningJob(),
    action = actionFor('app:' + id);
  const why = firstOf(
    [
      [!state.control || state.controlError, 'Can’t reach the control service right now'],
      [state.control?.apps?.available === false, 'App controls are off on this server. Run setup again'],
      [action?.state === 'running', 'Restarting now…'],
      [busy, filled('Wait until {task} has finished. Restarting now could disturb it.', { task: asGiven(busy) })]
    ],
    ''
  );
  return {
    label: 'Restart app',
    detail: why || (['immich', 'nextcloud'].includes(id) ? 'Its database keeps running' : ''),
    disabled: Boolean(why),
    run: () => confirmRestart(id, name)
  };
}
function appMenu(app) {
  const st = appState(app);
  const restart =
    st === 'not_set_up'
      ? { label: 'Restart app', detail: 'Not set up yet. Run setup again first', disabled: true }
      : restartItem(app.id);
  return { title: appSpec(app.id, app).name, subtitle: appStateLabel(st), items: [restart] };
}
/* A program started from another app (Firefox from a terminal, say) belongs to that
 * app's group: closing goes to the whole group, so the menu says so. */
function desktopMenu(r, name) {
  const label = text(r.desktop, name);
  const inside = startedFromApp(r, name, label);
  const named = { app: asGiven(label), program: asGiven(name) };
  return {
    title: inside ? filled('{program} · belongs to {app}', named) : label,
    subtitle: 'Opened on the desktop',
    items: [
      {
        label: inside ? filled('Close {app}…', named) : 'Close app…',
        detail: inside
          ? filled('Asks {app} and everything started from it to quit. Save your work first', named)
          : 'Asks it to quit. Save your work in it first',
        run: () => confirmClose(r, label)
      },
      {
        label: inside ? filled('Force close {app}…', named) : 'Force close app…',
        detail: inside
          ? filled('Stops {app} and everything started from it at once. Unsaved changes will be lost', named)
          : 'Stops it at once. Unsaved changes will be lost',
        danger: true,
        run: () => confirmForce(r, label)
      }
    ]
  };
}
/* Whether a desktop program is another program started from the app it belongs to: the
 * live service's desktop_own, or for one of 2.0.0-rc.13 or earlier, which does not send
 * it, a guess from the program's and the app's names. */
function startedFromApp(r, name, label) {
  if (typeof r.desktop_own === 'boolean') return !r.desktop_own;
  return (
    !label.toLowerCase().includes(name.toLowerCase().split(' ')[0]) && !name.toLowerCase().includes(label.toLowerCase())
  );
}
function processMenu(r) {
  const name = text(r.name, 'This program');
  if (r.kind === 'desktop') {
    return desktopMenu(r, name);
  }
  if (r.kind === 'app' || r.kind === 'app_part') {
    const named = { app: asGiven(appSpec(r.app)?.name || r.app) };
    const part =
      r.service === 'redis'
        ? 'You can’t stop this cache separately. Restart {app} instead.'
        : 'You can’t stop this database separately. Restart {app} instead.';
    const items = r.kind === 'app_part' ? [{ label: 'Protected', detail: filled(part, named), disabled: true }] : [];
    return {
      title: name,
      subtitle: filled('Belongs to {app}', named),
      items: [...items, { ...restartItem(r.app), label: filled('Restart {app}', named) }]
    };
  }
  return {
    title: name,
    subtitle: 'Belongs to the server',
    items: [
      {
        label: 'Protected',
        detail: 'You can’t stop the system, backups or NekoServer itself from here',
        disabled: true
      }
    ]
  };
}
let openedMenu = null;
function closeMenu() {
  if (!openedMenu) {
    return;
  }
  const { node, returnTo } = openedMenu;
  openedMenu = null;
  node.remove();
  returnTo?.focus?.({ preventScroll: true });
}
function menuItem(item) {
  const b = el('button', 'menu-item' + (item.danger ? ' danger' : ''));
  b.type = 'button';
  b.setAttribute('role', 'menuitem');
  b.disabled = Boolean(item.disabled);
  b.append(el('span', '', item.label));
  if (item.detail) {
    b.append(el('small', '', item.detail));
  }
  b.addEventListener('click', () => {
    closeMenu();
    item.run?.();
  });
  return b;
}
function moveInMenu(node, e) {
  const items = [...node.querySelectorAll('.menu-item:not(:disabled)')];
  const at = items.indexOf(document.activeElement);
  const step = { ArrowDown: 1, ArrowUp: -1 }[e.key];
  if (e.key === 'Escape' || e.key === 'Tab') {
    e.preventDefault();
    closeMenu();
    return;
  }
  if (step && items.length) {
    e.preventDefault();
    items[(at + step + items.length) % items.length].focus();
  }
}
/* Next to the pointer (right-click), or below the ⋯ button or row (keyboard). */
function placeMenu(node, e) {
  const box = node.getBoundingClientRect();
  const from = e.currentTarget?.getBoundingClientRect?.();
  const byPointer = e.clientX || e.clientY;
  const x = byPointer ? e.clientX : (from?.left ?? 16),
    y = byPointer ? e.clientY : (from?.bottom ?? 16);
  node.style.left = Math.max(8, Math.min(x, innerWidth - box.width - 8)) + 'px';
  node.style.top = Math.max(8, Math.min(y, innerHeight - box.height - 8)) + 'px';
}
function openMenu(menu, e) {
  closeMenu();
  const node = el('div', 'context-menu');
  node.setAttribute('role', 'menu');
  node.setAttribute('aria-label', menu.title);
  const head = el('div', 'menu-head');
  head.append(el('strong', '', menu.title), el('small', '', menu.subtitle));
  node.append(head, ...menu.items.map(menuItem));
  node.addEventListener('keydown', ev => moveInMenu(node, ev));
  document.body.append(node);
  openedMenu = { node, returnTo: e.currentTarget instanceof HTMLElement ? e.currentTarget : document.activeElement };
  placeMenu(node, e);
  (node.querySelector('.menu-item:not(:disabled)') || node).focus();
  if (!node.querySelector('.menu-item:not(:disabled)')) {
    node.tabIndex = -1;
    node.focus();
  }
}
document.addEventListener('pointerdown', e => {
  if (openedMenu && !openedMenu.node.contains(e.target)) {
    closeMenu();
  }
});
window.addEventListener('resize', closeMenu);
window.addEventListener('scroll', closeMenu, true);
window.addEventListener('hashchange', closeMenu);

/* Every app action needs the PIN; without one yet, the unlock comes first. */
function signedIn() {
  return state.control?.access?.signed_in === true;
}
const APP_PIN =
  'Restarting, updating or upgrading your apps and NekoServer needs your PIN on every device, including the server.';
function withPin(then) {
  if (signedIn()) {
    then();
    return;
  }
  if (state.control?.access?.pin_set === false) {
    toast(
      'App controls need a PIN, and this server has none yet. To choose one, run setup again in a terminal on the server.'
    );
    return;
  }
  unlockDialog(then, 'APP CONTROLS', APP_PIN);
}
async function appAction(op, body, starting, started = null) {
  const answer = await postControl(op, body);
  if (answer.ok) {
    state.mine.add(text(answer.key));
    started?.();
    toast(starting);
    void load('control');
    return;
  }
  if (answer.error === 'E43' && state.control?.access?.pin_set) {
    // The unlock ran out (12 hours, or the control service restarted): asked again in
    // the words of an app change, not of fans and lights.
    unlockDialog(() => appAction(op, body, starting, started), 'APP CONTROLS', APP_PIN);
    return;
  }
  toast(controlMessage(answer));
}
/* The key of a dialog's button that does what the dialog asks (beside Cancel). */
const DIALOG_GO = 'dialog-go';
function confirmDialog(eyebrow, title, message, action, run, danger = false) {
  const go = button(
    action,
    () => {
      $('dialog').close();
      run();
    },
    danger ? 'button danger' : 'button'
  );
  const cancel = button('Cancel', () => $('dialog').close(), 'button secondary');
  const row = el('div', 'dialog-actions');
  row.append(keyed(go, DIALOG_GO), cancel);
  // One paragraph, or one for each line given.
  const said = (Array.isArray(message) ? message : [message]).map(line => el('p', '', line));
  openDialog(eyebrow, title, [...said, row]);
  requestAnimationFrame(() => cancel.focus());
}
/* A restart stops each part (giving it a minute to quit) and starts it again (apps.rs
 * restart_app): usually a minute or two, not a promise. Immich and Nextcloud keep their
 * database running (restart_plan). */
function confirmRestart(id, name) {
  const named = { app: asGiven(name) };
  const said = [
    filled(
      'Anyone using {app} will be disconnected while it restarts, usually for a minute or two. This page shows when it’s back.',
      named
    ),
    ...(['immich', 'nextcloud'].includes(id) ? ['Its database keeps running.'] : [])
  ];
  withPin(() =>
    confirmDialog('', filled('Restart {app}?', named), said, filled('Restart {app}', named), () =>
      appAction('app-restart', { app: id }, filled('Restarting {app}…', named))
    )
  );
}
function closeDesktop(r, force) {
  const named = { app: asGiven(text(r.desktop, text(r.name, 'the app'))) };
  withPin(() =>
    appAction(
      force ? 'desktop-force' : 'desktop-close',
      { pid: r.pid, start: r.start },
      force ? filled('Force closing {app}…', named) : filled('Closing {app}…', named)
    )
  );
}
/* Close sends Linux's ordinary "please quit" signal. Many apps save or ask first, but
 * not all of them do, so it is confirmed like Force close. */
function confirmClose(r, label) {
  const named = { app: asGiven(label) };
  confirmDialog(
    '',
    filled('Close {app}?', named),
    filled(
      'NekoServer asks {app} to quit. Some apps save first or ask you, but others quit straight away, and anything not saved may be lost. If you can, save your work in it on the server first.',
      named
    ),
    filled('Close {app}', named),
    () => closeDesktop(r, false),
    true
  );
}
/* Force close, kept apart from Close: it says that unsaved changes will be lost. */
function confirmForce(r, label) {
  const named = { app: asGiven(label) };
  confirmDialog(
    '',
    filled('Force close {app}?', named),
    filled(
      '{app} stops at once, with no chance to save. Unsaved changes will be lost. If you haven’t yet, try closing it normally first.',
      named
    ),
    filled('Force close {app}', named),
    () => closeDesktop(r, true),
    true
  );
}
/* Say how actions started here ended (once each), and offer Force close when an app
 * didn't close. */
function announceActions() {
  for (const action of appActions()) {
    if (!state.mine.has(action.key) || action.state === 'running' || state.shown.has(action.key + action.at)) {
      continue;
    }
    state.shown.add(action.key + action.at);
    state.mine.delete(action.key);
    toast(text(action.message));
    if (action.kind === 'desktop') {
      void load('processes');
    }
    if (action.state === 'failed' && action.can_force) {
      const row = list(state.processes?.rows).find(r => r.pid === action.pid);
      if (row) {
        confirmForce(row, text(action.label, 'The app'));
      }
    }
  }
}

/* ---------- health ---------- */
function driveBadge(disk, old) {
  return old ? badge('unknown', STATUS_UNAVAILABLE) : badge(...driveState(disk));
}
/* How this PC's connection to the network storage box is (status.network_storage). */
const NAS_STATES = {
  connected: '{target}: connected',
  reconnecting: '{target}: reconnecting',
  lost: '{target}: lost, the NAS does not answer',
  not_connected: '{target}: not connected',
  unknown: '{target}: unknown'
};
function nasLine() {
  const nas = object(state.status?.network_storage);
  const targets = list(nas.targets);
  if (!targets.length) {
    return null;
  }
  const down = targets.filter(t => t.state !== 'connected');
  const said = down.length
    ? listed(
        down.map(t => filled(NAS_STATES[t.state] || NAS_STATES.unknown, { target: technical(text(t.target)) })),
        'plain'
      )
    : 'connected';
  return el(
    'p',
    down.length ? 'reason' : '',
    filled('Network storage ({portal}): {said}', { portal: technical(text(nas.portal, 'NAS')), said })
  );
}
function fullness(percent) {
  return firstOf(
    [
      [percent >= 90, 'hot'],
      [percent >= 80, 'warm']
    ],
    ''
  );
}
// A drive's own health check (SMART) in the words of its alert (driveIssues).
const SMART_WORDS = { pass: 'Passed', fail: 'Failing', warning: 'May fail' };
const TOO_HOT = 'too hot';
function smartLine(smart) {
  if (smart.status === 'nas') {
    return el('p', '', 'Health: watched by your NAS. Keep its own alerts on.');
  }
  const fine = smart.status === 'pass' || smart.status === 'unknown';
  return el(
    'p',
    fine ? '' : 'reason',
    joined([
      filled('Health: {state}', { state: SMART_WORDS[smart.status] || LABELS.unknown }),
      numeric(smart.temperature) ? degrees(smart.temperature) : '',
      smart.too_hot === true ? TOO_HOT : '',
      smart.checked_at ? filled('checked {time}', { time: ago(smart.checked_at) }) : ''
    ])
  );
}
function arrayLine(a) {
  const [, label] = ARRAY_BADGES[a.status] || ARRAY_BADGES.unknown;
  const named = { array: asGiven(text(a.name, 'Drive array')), state: label, progress: a.progress };
  return el(
    'p',
    a.status === 'healthy' ? '' : 'reason',
    a.status === 'rebuilding' && numeric(a.progress)
      ? filled('{array}: {state} ({progress} % done)', named)
      : filled('{array}: {state}', named)
  );
}
/* md's own word, in a member's state, for a drive it marks failed (the kernel's format,
 * one word in a list such as "faulty,write_mostly"). */
const MD_FAULTY = 'faulty';
/* Whether a drive array member failed: the runtime's `faulty`, or for a runtime of
 * 2.0.0-rc.13 or earlier, which sends only the state, md's word in it. */
function memberFaulty(m) {
  if (typeof m.faulty === 'boolean') return m.faulty;
  return text(m.state)
    .split(',')
    .some(word => word.trim() === MD_FAULTY);
}
function memberRow(m) {
  const errors =
    count(m.errors) > 0
      ? counted(m.errors, { one: '{count} read error fixed', other: '{count} read errors fixed' })
      : '';
  const smart = object(m.smart);
  const health = ['fail', 'warning'].includes(smart.status)
    ? text(smart.reason, 'Its health check found a problem')
    : '';
  const row = el('div', 'row');
  row.append(
    el('span', 'mono', joined([text(m.device, 'drive'), errors, health, smart.too_hot === true ? TOO_HOT : ''])),
    badge(smart.status === 'fail' || memberFaulty(m) ? 'fail' : 'pass', text(m.state, 'state unknown'))
  );
  return row;
}
function arrayCard(a, old) {
  const card = el('article', 'card'),
    [kind, label] = ARRAY_BADGES[a.status] || ARRAY_BADGES.unknown;
  card.append(
    cardHeading(text(a.name, 'Drive array'), old ? badge('unknown', STATUS_UNAVAILABLE) : badge(kind, label))
  );
  if (a.status === 'rebuilding' && numeric(a.progress)) {
    card.append(meter(a.progress, ''));
  }
  for (const m of list(a.members)) {
    card.append(memberRow(m));
  }
  if (a.reason && a.status !== 'healthy') {
    card.append(hint(text(a.reason)));
  }
  return card;
}
function driveCard(disk, old, arrays) {
  const card = el('article', 'card'),
    smart = object(disk.smart);
  card.append(
    cardHeading(text(disk.name, 'Drive'), driveBadge(disk, old)),
    el(
      'p',
      'big',
      numeric(disk.total) && numeric(disk.used)
        ? filled(FREE, { size: bytes(disk.total - disk.used) })
        : 'Space unknown'
    ),
    meter(disk.used_percent, fullness(count(disk.used_percent))),
    el('p', '', filled('{used} used of {total}', { used: bytes(disk.used), total: bytes(disk.total) })),
    smartLine(smart)
  );
  if (smart.reason && !['pass', 'nas'].includes(smart.status)) {
    card.append(hint(text(smart.reason)));
  }
  if (smart.too_hot === true) {
    card.append(hint(HOT_DRIVE));
  }
  if (disk.network === true) {
    const nas = nasLine();
    if (nas) {
      card.append(nas);
    }
  }
  if (disk.read_only === true) {
    card.append(
      hint(
        filled(
          'This drive stopped taking new files after errors, and the apps that save files there are stopped. To check it, run  {command}  and choose “{menu}”, then “{choice}”.',
          { command: technical(RECOVER_COMMAND), menu: MENU_DRIVES, choice: MENU_CHECK_DRIVE }
        )
      )
    );
  } else if (disk.waiting === true) {
    card.append(
      hint('The NAS does not answer. Anything reading or saving files on this drive waits for it, up to ten minutes.')
    );
  }
  for (const a of list(arrays).filter(a => words(a.holds).includes(disk.id))) {
    card.append(arrayLine(a));
    if (a.status !== 'healthy') {
      card.append(hint(text(a.reason)));
    }
  }
  return card;
}
function staysRunning(unit) {
  return unit.endsWith('.service') && !unit.endsWith('-resume.service') && unit !== 'nekoserver-hdd-policy.service';
}
/* Starting at boot and working now are separate: a failed or stopped service is never green. */
function startupBadge(u) {
  if (u.active === 'failed') {
    return badge('fail', u.enabled ? 'Failed · starts automatically' : 'Failed');
  }
  // Services that run all the time (collect.rs stays_running): stopped means down.
  if (staysRunning(text(u.unit)) && u.active === 'inactive') {
    return badge('fail', 'Not running');
  }
  if (!u.enabled) {
    return badge('warning', 'Doesn’t start automatically');
  }
  return badge('pass', u.active === 'active' ? 'Starts automatically · running now' : 'Starts automatically');
}
function startupRow(u) {
  const row = el('div', 'row'),
    body = el('div');
  body.append(el('h3', '', text(u.name, u.unit)), el('p', 'mono', text(u.unit)));
  if (u.active === 'failed' || !u.enabled) {
    body.append(
      keyed(
        button('View guide', () => showGuide('startup', u.unit), 'text-button'),
        'startup-' + u.unit
      )
    );
  }
  row.append(body, startupBadge(u));
  return row;
}
/* The two warnings that reach you away from the dashboard, by their guide: the card's title,
 * and what it says beside its badge ("Not set up", "Off", or its last result). */
const MONITORS = {
  heartbeat: {
    title: 'Outage warnings',
    not_set_up:
      'Optional. An outside service can warn you when your server goes offline. The guide shows how to set it up.',
    off: 'The check-ins with the outside service are off, so it cannot warn you when your server goes offline.',
    pass: 'The last check-in with the outside service worked.',
    fail: 'The last check-in with the outside service did not work.',
    stale: 'There has been no check-in with the outside service lately.',
    waiting: 'Set up. Waiting for the first check-in with the outside service.'
  },
  notifications: {
    title: 'Phone alerts',
    not_set_up:
      'Optional. Your phone can get a message when a backup or an app fails. The guide shows how to set it up.',
    off: 'Phone alerts are off, so your phone gets no message when something fails.',
    pass: 'The last check for alerts to send worked.',
    fail: 'The last check for alerts to send did not work.',
    stale: 'There has been no check for alerts to send lately.',
    waiting: 'Set up. Waiting for the first check for alerts to send.'
  }
};
function monitorMessage(said, v) {
  const timer = object(v.timer);
  return firstOf(
    [
      [!timer.installed, said.not_set_up],
      [!timer.active && timer.known !== false, said.off]
    ],
    (['pass', 'fail', 'stale'].includes(v.status) && said[v.status]) || said.waiting
  );
}
/* The badge of a check-in service: its last result, but "Not set up" or "Off" once its
 * timer is gone or stopped (switched off in setup: a result left from before says
 * nothing now). A timer systemd was too busy to tell about is not known to be off. */
function monitorBadge(v, old) {
  const timer = object(v.timer);
  if (old) {
    return ['unknown'];
  }
  if (!timer.installed) {
    return ['neutral', LABELS.not_set_up];
  }
  return timer.active || timer.known === false ? [v.status] : ['neutral', 'Off'];
}
function monitorCard(guide, value, old) {
  const card = el('article', 'card'),
    said = MONITORS[guide],
    v = object(value);
  card.append(
    cardHeading(said.title, badge(...monitorBadge(v, old))),
    el('p', '', monitorMessage(said, v)),
    keyed(
      button('View setup guide', () => showGuide(guide), 'text-button'),
      'monitor-' + guide
    )
  );
  return card;
}
function readinessNote(media) {
  const notes = {
    disabled: () => 'App health checks are off. The monthly check still tests your apps.',
    current: () =>
      numeric(media.age_seconds)
        ? filled('App health checks last ran {time}.', { time: ago(nowSeconds() - media.age_seconds) })
        : 'App health checks run, but the time of the last one is not known.',
    stale: () => 'The app health checks are overdue.'
  };
  return (notes[media.status] || (() => 'No app health check has run yet.'))();
}
function readinessRow(check, trusted) {
  const row = el('div', 'row');
  row.append(el('span', '', text(check.name, 'App check')), badge(trusted ? check.status : 'unknown'));
  return row;
}
function updatesBox(updates) {
  const box = el('div', 'callout');
  box.append(el('strong', '', 'Updates that wait for you'));
  for (const u of updates) {
    box.append(
      el(
        'p',
        '',
        filled('{app}: {current} → {available}', {
          app: asGiven(text(u.name, u.app)),
          current: technical(text(u.current)),
          available: technical(text(u.available))
        })
      )
    );
  }
  box.append(button(UPDATE_GUIDE, () => showGuide('updates'), 'text-button'));
  return box;
}
/* ---------- updates ---------- */
const APP_NAMES = {
  immich: 'Immich',
  nextcloud: 'Nextcloud',
  jellyfin: 'Jellyfin',
  navidrome: 'Navidrome',
  sonarr: 'Sonarr',
  radarr: 'Radarr',
  bazarr: 'Bazarr',
  lidarr: 'Lidarr',
  prowlarr: 'Prowlarr',
  seerr: 'Seerr',
  qbittorrent: 'qBittorrent'
};
/* The parts beside the apps (maintenance/parts.rs): updated on the same nights, checked
 * and put back to their previous image when the check fails, with no snapshot (they keep
 * no data an update changes) and no Update now. */
const PART_NAMES = {
  tailscale: 'Tailscale (Family Nest’s machines)',
  'rest-server': 'Family Nest’s backup service',
  ollama: 'Ollama (Ask Neko)'
};
/* Where each app publishes what changed in a release (its own page, never ours). */
function releaseNotes(app, version) {
  const tag = /^v\d+\.\d+\.\d+$/.test(version) ? version : '';
  const pages = {
    immich: 'https://github.com/immich-app/immich/releases' + (tag ? '/tag/' + tag : ''),
    nextcloud: 'https://nextcloud.com/changelog/',
    jellyfin: 'https://github.com/jellyfin/jellyfin/releases',
    navidrome: 'https://github.com/navidrome/navidrome/releases',
    sonarr: 'https://github.com/Sonarr/Sonarr/releases',
    radarr: 'https://github.com/Radarr/Radarr/releases',
    bazarr: 'https://github.com/morpheus65535/bazarr/releases',
    lidarr: 'https://github.com/Lidarr/Lidarr/releases',
    prowlarr: 'https://github.com/Prowlarr/Prowlarr/releases',
    seerr: 'https://github.com/seerr-team/seerr/releases',
    qbittorrent: 'https://www.qbittorrent.org/news',
    tailscale: 'https://tailscale.com/changelog',
    'rest-server': 'https://github.com/restic/rest-server/releases',
    ollama: 'https://github.com/ollama/ollama/releases'
  };
  return pages[app] || '';
}
function day(at) {
  return numeric(at) ? new Date(at * 1000).toLocaleDateString([], { day: 'numeric', month: 'short' }) : '—';
}
const UPDATE_GUIDE = 'View update guide';
const INSTALL_NEXT_NIGHT = 'Install at the next update night';
function confirmUpdateNow(app, name, version, sig) {
  const named = { app: asGiven(name), version: technical(version) };
  withPin(() =>
    confirmDialog(
      '',
      filled('Update {app} to {version} now?', named),
      filled(
        'NekoServer first takes a snapshot of {app}, then updates it and checks that it works, including signing in. If the check fails, NekoServer tries to restore the previous version. {app} is offline for a few minutes. The update continues if you close this page.',
        named
      ),
      filled('Update {app}', named),
      () => appAction('update-run', { app, sig }, filled('Updating {app}…', named))
    )
  );
}
/* Where a version waiting stands (WAITING_SAID): when it installs by itself, as the update night chooses (updates.rs
 * `due`): the one you chose; else the newest that has waited long enough and is no new
 * major version. */
function waitingState(w, waiting, now = nowSeconds()) {
  if (w.approved) {
    return 'chosen';
  }
  if (waiting.some(o => o.approved)) {
    return 'other_chosen';
  }
  if (w.major) {
    return 'major';
  }
  if (!(numeric(w.installs_from) && w.installs_from <= now)) {
    return 'waits';
  }
  const settled = waiting.filter(o => !o.major && numeric(o.installs_from) && o.installs_from <= now);
  const newest = settled.reduce((a, o) => (numeric(o.first_seen) && o.first_seen > a.first_seen ? o : a), settled[0]);
  return newest === w ? 'next_night' : 'superseded';
}
const WAITING_SAID = {
  chosen: 'installs at the next update night (you chose it)',
  other_chosen: 'won’t install automatically (you chose another version for the next update night)',
  major: 'a new major version: it installs only when you choose it (read What changed first)',
  waits: 'installs from {day}',
  next_night: 'has waited long enough: installs at the next update night',
  superseded: 'a newer version that has waited long enough installs instead'
};
/* The versions the update night installs anyway: choosing them for it would change nothing. */
const INSTALLS_NEXT = new Set(['chosen', 'next_night']);
function waitingWhen(w, waiting, now = nowSeconds()) {
  return filled(WAITING_SAID[waitingState(w, waiting, now)], { day: day(w.installs_from) });
}
/* ---------- Immich's next major version (maintenance/immich_upgrade.rs) ----------
 * It upgrades the photo database, which cannot be undone by going back a version, so it is
 * chosen in a dialog that says so. `needs` on a waiting version marks it: the minutes the
 * photos are unavailable, and the room each drive needs and has. */
const PHOTO_DRIVES = { data: 'apps drive', media: 'media drive', both: 'drive' };
function majorNumber(version) {
  return text(version).replace(/^v/, '').split('.')[0];
}
function lacksRoom(drive) {
  return drive.free < drive.needed;
}
function roomLine(drive) {
  const named = {
    drive: PHOTO_DRIVES[drive.drive],
    needed: bytes(drive.needed),
    free: bytes(drive.free),
    more: bytes(drive.needed - drive.free)
  };
  return filled(
    lacksRoom(drive)
      ? 'Your {drive} needs {needed} free, and {free} is free. Free up {more} more on it, then select Check for updates.'
      : 'Your {drive} needs {needed} free, and {free} is free.',
    named
  );
}
function needsOf(w) {
  const needs = object(w.needs);
  return { minutes: needs.minutes, drives: list(needs.drives).filter(d => Object.hasOwn(PHOTO_DRIVES, d.drive)) };
}
function immichUpgradeWords(installed, w) {
  const { minutes, drives } = needsOf(w);
  const named = { next: majorNumber(w.version), now: majorNumber(installed) };
  return [
    filled(
      'Immich {next} changes how your photo database is stored, and Immich {now} can’t read it after that. So NekoServer first makes two copies of the database and tests one of them. If anything goes wrong, Immich {now} comes back by itself.',
      named
    ),
    'Your photos and videos are not changed. Only the database is: your albums, faces, places and who shared what. NekoServer checks afterwards that every photo file is still there, unchanged.',
    ...(numeric(minutes)
      ? [
          counted(minutes, {
            one: 'Your photos are unavailable for about {count} minute. Phones keep new photos and upload them afterwards.',
            other:
              'Your photos are unavailable for about {count} minutes. Phones keep new photos and upload them afterwards.'
          })
        ]
      : []),
    ...drives.map(roomLine),
    filled(
      'Once Immich {next} runs and your phones have used it, you can’t go back to Immich {now} without losing what was added since. Phones need version 3 or newer of the Immich app.',
      named
    )
  ];
}
function confirmImmichUpgrade(installed, w) {
  const next = majorNumber(w.version),
    sig = text(w.sig),
    full = needsOf(w).drives.some(lacksRoom);
  const choose = (label, op, starting) => {
    const b = button(
      label,
      () => {
        $('dialog').close();
        withPin(() => appAction(op, { app: 'immich', sig }, filled(starting, { next })));
      },
      'button'
    );
    b.disabled = full;
    return b;
  };
  const cancel = button('Not now', () => $('dialog').close(), 'button secondary');
  const actions = el('div', 'dialog-actions');
  actions.append(
    keyed(
      choose(INSTALL_NEXT_NIGHT, 'update-now', 'Immich {next} will install at the next update night'),
      'immich-next-night'
    ),
    keyed(choose('Update now', 'update-run', 'Updating to Immich {next}…'), 'immich-now'),
    cancel
  );
  openDialog('', filled('Update to Immich {next}?', { next }), [
    ...immichUpgradeWords(installed, w).map(line => el('p', '', line)),
    notesLink('immich', text(w.version)),
    actions
  ]);
  requestAnimationFrame(() => cancel.focus());
}
function immichUpgradeActions(installed, w) {
  const about = filled('About Immich {next}…', { next: majorNumber(w.version) });
  return [
    keyed(
      button(about, () => confirmImmichUpgrade(installed, w)),
      'about-immich'
    )
  ];
}
const IMMICH_STEPS = {
  copy: 'Copying your photo database',
  test: 'Checking the copy',
  upgrade: 'Upgrading the database',
  start: 'Starting the new Immich',
  check: 'Checking that it works',
  photos: 'Checking that your photos are all there'
};
function photosChecked(record) {
  if (!numeric(record.files)) {
    return '';
  }
  return counted(
    record.files,
    {
      one: 'Your photos were checked: the {count} file is there and unchanged.',
      other: 'Your photos were checked: all {count} files are there and unchanged.'
    },
    { count: record.files.toLocaleString(LOCALE) }
  );
}
const IMMICH_ENDED = {
  installed: 'Immich {next} is running.',
  undone: 'Immich {next} could not be set up, so the previous Immich is back, as it was before.',
  stopped: 'Immich {next} was not installed. Nothing was changed.',
  broken:
    'Immich {next} could not be set up, and NekoServer couldn’t bring the previous Immich back yet. It tries again every hour. Your photo files are safe, and two copies of the database are on your media drive.'
};
function immichEnded(record) {
  const next = majorNumber(record.version);
  const same = record.state === 'installed' || (record.state === 'undone' && record.photos_same === true);
  const again = ['undone', 'stopped'].includes(record.state)
    ? filled('NekoServer does not try again by itself. To try again, select About Immich {next}….', { next })
    : '';
  return [
    filled(IMMICH_ENDED[record.state], { next }),
    same ? photosChecked(record) : '',
    text(record.reason) ? filled('The reason: {reason}.', { reason: withoutStop(text(record.reason)) }) : '',
    again
  ].filter(Boolean);
}
/* What the Immich card says of this update: the steps while it runs, then how it ended. */
function immichUpgradeNote(record) {
  const box = marked(el('div', 'callout'), 'immich-upgrade');
  if (record.state === 'running') {
    const steps = Object.keys(IMMICH_STEPS),
      at = steps.indexOf(record.step);
    const shown = el('ol');
    shown.append(
      ...steps.map((step, i) => {
        const line = el('li', '', IMMICH_STEPS[step]);
        if (i === at) line.setAttribute('aria-current', 'step');
        if (i < at) line.append(' ✓');
        return line;
      })
    );
    box.append(
      el('strong', '', filled('Updating to Immich {next}', { next: majorNumber(record.version) })),
      shown,
      el('p', '', 'This can’t be stopped half way. If anything fails, the previous Immich comes back by itself.')
    );
    return [box];
  }
  if (!Object.hasOwn(IMMICH_ENDED, text(record.state))) {
    return [];
  }
  box.append(...immichEnded(record).map(line => el('p', '', line)));
  return [box];
}
function notesLink(app, version) {
  const link = el('a', 'text-button', 'What changed');
  link.href = releaseNotes(app, version);
  link.target = '_blank';
  link.rel = 'noopener noreferrer';
  return link;
}
/* A version chosen for the update night, chosen no more. */
function notTonight(app, name, w) {
  return button('Don’t install it', () =>
    withPin(() =>
      appAction(
        'update-not-now',
        { app, sig: text(w.sig) },
        filled('{app} stays as it is at the next update night', { app: asGiven(name) })
      )
    )
  );
}
function waitingRow(app, name, w, waiting = [w], installed = '') {
  const row = el('div', 'row update-row');
  const when = waitingWhen(w, waiting);
  row.append(
    el('span', '', joined([text(w.version, 'new version'), filled('found {day}', { day: day(w.first_seen) }), when]))
  );
  const actions = el('div', 'update-actions');
  const state = waitingState(w, waiting);
  if (state === 'chosen') {
    actions.append(notTonight(app, name, w));
  }
  if (app === 'immich' && w.needs) {
    actions.append(...immichUpgradeActions(installed, w));
    row.append(actions);
    return row;
  }
  if (!(app in PART_NAMES)) {
    actions.append(
      keyed(
        button('Update now', () => confirmUpdateNow(app, name, text(w.version, 'the new version'), text(w.sig))),
        'update-now:' + app
      )
    );
  }
  if (!INSTALLS_NEXT.has(state)) {
    actions.append(
      button(INSTALL_NEXT_NIGHT, () =>
        withPin(() =>
          appAction(
            'update-now',
            { app, sig: text(w.sig) },
            filled('{app} will install at the next update night', { app: asGiven(name) })
          )
        )
      )
    );
  }
  if (releaseNotes(app, text(w.version))) {
    actions.append(notesLink(app, text(w.version)));
  }
  row.append(actions);
  return row;
}
/* How the app's last update ended: installed, or undone (its previous version runs). */
const LAST_UPDATE = {
  installed: 'Last update installed {time}',
  undone: 'Last update undone {time}',
  unfinished: 'Last update stopped half way, started {time}'
};
function lastUpdate(last) {
  return Object.hasOwn(LAST_UPDATE, last.result) ? filled(LAST_UPDATE[last.result], { time: ago(last.at) }) : '';
}
/* "Update night: passed", in the words the Backups page uses for the same job (it said
 * the report's own: "pass", "partial", "unknown (No recorded successful run)"). */
function jobLine(label, job) {
  if (!job) {
    return '';
  }
  if (!numeric(job.last_success) && !['running', 'fail', 'partial', 'stale'].includes(job.status)) {
    return filled('{job}: not run yet', { job: label });
  }
  const named = { job: label, state: text(jobLabel(job), LABELS.ambiguous), why: text(job.reason) };
  return job.reason ? filled('{job}: {state} ({why})', named) : filled('{job}: {state}', named);
}
function updateCard(u, immichUpgrade = {}) {
  const app = text(u.app),
    name = APP_NAMES[app] || PART_NAMES[app] || app;
  const card = el('div', 'card');
  card.append(el('strong', '', name));
  card.append(
    el(
      'p',
      '',
      text(u.installed)
        ? filled('Installed: {version}', { version: technical(u.installed) })
        : 'Installed: not checked yet'
    )
  );
  const history = object(u.history),
    last = object(history.last_update);
  if (!(app in PART_NAMES)) {
    card.append(
      marked(
        el(
          'p',
          'section-note',
          joined([
            numeric(history.last_snapshot)
              ? filled('Last snapshot {time}', { time: ago(history.last_snapshot) })
              : 'No snapshot yet',
            lastUpdate(last)
          ])
        ),
        'last-snapshot'
      )
    );
  }
  if (app === 'immich') {
    card.append(...immichUpgradeNote(immichUpgrade));
  }
  const waiting = list(u.waiting);
  card.append(
    ...(waiting.length
      ? waiting.map(w => waitingRow(app, name, w, waiting, text(u.installed)))
      : [el('p', '', 'No update waiting.')])
  );
  return card;
}
function appsTab(s) {
  const found = s.waiting_updates,
    job = s.backups.find(b => b.id === 'updates'),
    check = s.backups.find(b => b.id === 'update_check');
  const intro = el(
    'p',
    'section-note',
    counted(numeric(found.settle_days) ? found.settle_days : 7, {
      one: 'NekoServer looks for new app versions every day. Each one waits {count} day, so there is time for a bad release to be reported. Then it installs on the weekly update night, one app at a time. To skip the wait, select Update now or Install at the next update night beside a version below. Before updating an app, NekoServer takes a snapshot. If the app fails its check afterwards, NekoServer tries to restore the previous version. Major version jumps wait for you.',
      other:
        'NekoServer looks for new app versions every day. Each one waits {count} days, so there is time for a bad release to be reported. Then it installs on the weekly update night, one app at a time. To skip the wait, select Update now or Install at the next update night beside a version below. Before updating an app, NekoServer takes a snapshot. If the app fails its check afterwards, NekoServer tries to restore the previous version. Major version jumps wait for you.'
    })
  );
  const actions = el('div', 'update-actions');
  actions.append(
    button('Check for updates', () => withPin(() => appAction('update-check', {}, 'Looking for new versions…'))),
    button(UPDATE_GUIDE, () => showGuide('updates'))
  );
  const status = el(
    'p',
    'section-note',
    joined([jobLine('Update night', job), check ? filled('Last check {time}', { time: ago(check.last_success) }) : ''])
  );
  const cards = found.apps.length
    ? found.apps.map(u => updateCard(u, object(found.immich_upgrade)))
    : [empty('No app versions are listed yet. Select Check for updates to look now.')];
  const grid = el('div', 'card-grid two');
  grid.append(...cards);
  return [intro, actions, status, ...(s.updates.length ? [updatesBox(s.updates)] : []), grid];
}
function confirmUpgrade(tag) {
  const named = { tag: technical(tag) };
  withPin(() =>
    confirmDialog(
      '',
      filled('Upgrade NekoServer to {tag}?', named),
      filled(
        'NekoServer downloads {tag} and runs setup with your saved settings. It uses the checked, ready-made background program when there is one, or builds it on your server. Your apps may restart. Linux updates are not part of this. If the check afterwards fails, NekoServer tries to restore your previous release. You can close this page while it runs.',
        named
      ),
      'Upgrade NekoServer',
      () =>
        appAction('upgrade-nekoserver', { tag }, filled('Upgrading NekoServer to {tag}…', named), () => {
          state.upgradeAsked = state.status?.generated_at ?? null;
        })
    )
  );
}
/* How far an upgrade at work is (1.2.8): its stage, one of four, and while the background
 * program is compiled (most of an upgrade's time), the crates compiled of those to
 * compile. The share of the bar each stage takes is about the time it takes on a server.
 * Null while there is nothing to say yet, or for the way back after a failure. */
const UPGRADE_STAGES = 4;
function upgradeStage(p) {
  if (!p || typeof p !== 'object') return null;
  const runtime = object(p.runtime);
  if (p.phase === 'downloading') return { step: 1, words: 'Downloading the release', percent: 3 };
  if (p.phase === 'verifying') return { step: 4, words: 'Checking that every app and service runs it', percent: 95 };
  if (p.phase !== 'installing') return null;
  if (runtime.state === 'ready') {
    return { step: 3, words: 'Setting up the apps and services', percent: 75 };
  }
  if (runtime.state === 'building' && numeric(runtime.crates_done) && numeric(runtime.crates_total)) {
    const done = Math.min(runtime.crates_done, runtime.crates_total);
    return {
      step: 2,
      words: filled('Building the background program: {done} of {total} parts built', {
        done,
        total: runtime.crates_total
      }),
      percent: 5 + Math.floor((65 * done) / Math.max(runtime.crates_total, 1))
    };
  }
  return { step: 2, words: 'Getting the background program ready', percent: 5 };
}
function upgradeProgress(p) {
  const stage = upgradeStage(p);
  if (!stage) return null;
  const box = el('div', 'upgrade-progress');
  const bar = meter(stage.percent);
  bar.setAttribute('role', 'progressbar');
  bar.setAttribute('aria-valuemin', '0');
  bar.setAttribute('aria-valuemax', '100');
  bar.setAttribute('aria-valuenow', String(stage.percent));
  bar.setAttribute('aria-label', 'Upgrade progress');
  box.append(
    el(
      'p',
      '',
      filled('Upgrading to {release}: step {step} of {steps}', {
        release: technical(text(p.to, '?')),
        step: stage.step,
        steps: UPGRADE_STAGES
      })
    ),
    bar,
    el('p', 'section-note', filled('{stage}. This page updates about once a minute.', { stage: stage.words }))
  );
  return box;
}
/* The upgrade failed, and so did every try to restore the release before: its record stays
 * until a person runs setup, and nothing is at work. What failed, what still works (the
 * apps running in this reading), and the one thing to do. Only here is setup's command
 * given, by its full path: only root can open the folder the previous release is in. */
function upgradeStopped(s, upgrade) {
  const running = serverApps(s)
    .filter(a => a.state === 'running')
    .map(a => asGiven(appSpec(a.id, a).name));
  const command = upgrade.previous ? `sudo bash ${text(upgrade.previous)}/install.sh` : SETUP_COMMAND;
  const box = el('div', 'callout');
  box.append(
    el('p', '', 'The upgrade failed, and restoring the previous version failed too. NekoServer has stopped trying.'),
    el(
      'p',
      '',
      running.length
        ? filled('Running now: {apps}. App updates and the monthly check are paused.', { apps: listed(running) })
        : 'The Apps page shows how your apps are. App updates and the monthly check are paused.'
    ),
    el('p', '', filled('To fix it, run this in a terminal on your server:  {command}', { command: technical(command) }))
  );
  return marked(box, 'upgrade-stopped');
}
/* An upgrade is at work: the reading says so, or one was started here and no reading
 * has come since (so the tab does not offer the button again in the meantime). Reading
 * times are the server's, so a phone's clock doesn't matter. */
function upgradeAtWork(release, s, asked) {
  return !!release.upgrading || (asked !== null && asked !== undefined && s.generated_at === asked);
}
/* The recommended download sources an update found Prowlarr lacking: the update
 * had nobody to ask, so the question is here. Either answer is kept by setup, so the
 * card goes for good; until the next reading it is hidden once answered. */
function recommendedSourcesCard(s) {
  const names = (Array.isArray(s.recommended_sources) ? s.recommended_sources : []).map(n => text(n)).filter(Boolean);
  if (!names.length || state.sourcesAnswered === s.generated_at) return null;
  const said = listed(names);
  const card = el('div', 'card');
  card.append(
    el('strong', '', 'New recommended download sources'),
    el(
      'p',
      '',
      filled(
        'This version of NekoServer recommends {sources}. Prowlarr does not have them yet. Do you want to add them? Sites that Cloudflare guards open through Byparr. Your own sources stay as they are.',
        { sources: said }
      )
    )
  );
  const answered = () => {
    state.sourcesAnswered = s.generated_at;
    render();
  };
  const actions = el('div', 'update-actions');
  actions.append(
    button(
      'Add these sources',
      () => withPin(() => appAction('update-sources', { answer: 'yes' }, 'Adding them to Prowlarr…', answered)),
      'button small'
    ),
    button('Don’t add them', () =>
      withPin(() => appAction('update-sources', { answer: 'no' }, 'Prowlarr stays as it is.', answered))
    )
  );
  card.append(actions);
  return card;
}
/* The channel chosen: the server's own words said (when the beta is offered), and the
   page read again at once, so the button changes now, not a minute later. */
async function chooseChannel(channel) {
  const answer = await postControl('release-channel', { channel });
  if (answer.ok) {
    toast(text(answer.message, 'Saved.'));
    void load('status');
    return;
  }
  if (answer.error === 'E43' && state.control?.access?.pin_set) {
    unlockDialog(() => chooseChannel(channel), 'APP CONTROLS', APP_PIN);
    return;
  }
  toast(controlMessage(answer));
}
/* "Join the beta" or "Leave the beta": the release channel, chosen here (asks the PIN). */
function betaChoice(r) {
  const onBeta = text(r.channel) === 'beta';
  const join = () =>
    confirmDialog(
      'NEKOSERVER UPGRADE',
      'Join the beta?',
      'Betas get new features first, and they will have bugs. This page then offers you each beta as well as the stable releases. When automatic upgrades are on, the update night installs a beta like any other release. You can leave the beta here at any time.',
      'Join the beta',
      () => withPin(() => chooseChannel('beta'))
    );
  const leave = () =>
    confirmDialog(
      'NEKOSERVER UPGRADE',
      'Leave the beta?',
      'From now on, you are offered only stable releases. Your server stays on the release it runs now until a newer stable release comes out.',
      'Leave the beta',
      () => withPin(() => chooseChannel('stable'))
    );
  const row = el('div', 'update-actions');
  row.append(
    onBeta
      ? keyed(button('Leave the beta', leave, 'button small secondary'), 'beta-leave')
      : keyed(button('Join the beta', join, 'button small secondary'), 'beta-join')
  );
  return row;
}
/* Whether the update night upgrades NekoServer by itself (setup's choice), and after how
 * long a release has waited; '' when the reading does not say. */
function autoUpgradeWords(r) {
  if (r.auto_upgrade === false) {
    return 'Automatic upgrades: off';
  }
  return r.auto_upgrade === true && numeric(r.settle_days)
    ? counted(r.settle_days, {
        one: 'Upgrades automatically after a release has waited {count} day',
        other: 'Upgrades automatically after a release has waited {count} days'
      })
    : '';
}
function nekoserverTab(s) {
  const r = s.nekoserver_release,
    job = s.backups.find(b => b.id === 'upgrade'),
    next = object(r.available);
  const nodes = [
    el('p', '', filled('This server runs NekoServer {version}.', { version: technical(s.version) })),
    el(
      'p',
      'section-note',
      joined([
        filled('Channel: {channel}', { channel: technical(text(r.channel, 'stable')) }),
        numeric(r.checked_at) ? filled('Checked {time}', { time: ago(r.checked_at) }) : 'Not checked yet',
        autoUpgradeWords(r),
        jobLine('Last upgrade', job)
      ])
    )
  ];
  if (job?.status === 'pass') {
    // Upgraded from here: the folder the person downloaded still has the old release.
    nodes.push(
      el(
        'p',
        'section-note',
        'You upgraded from this dashboard, so the NekoServer folder you downloaded may still hold the old release. Before you run setup from it, make sure it matches the release on this server. For a stable server, update a copy of main with git pull.'
      )
    );
  }
  nodes.push(betaChoice(r));
  const sources = recommendedSourcesCard(s);
  if (sources) nodes.push(sources);
  const upgrade = object(r.upgrade_progress);
  if (text(upgrade.phase) === 'back_failed') {
    nodes.push(upgradeStopped(s, upgrade));
  } else if (text(upgrade.phase) === 'back_waits') {
    // Restoring the previous release waits for a restart or for a person: nothing is at
    // work. The upgrade's own reason says which (a restart a system update asked for, or
    // services to stop first), so the page never says to run the installation again.
    nodes.push(
      el(
        'p',
        'callout',
        text(job?.reason)
          ? filled('The upgrade failed. Restoring the previous version needs another step: {reason}', {
              reason: text(job.reason)
            })
          : 'The upgrade failed. Restoring the previous version needs another step, which the last upgrade above names.'
      )
    );
  } else if (upgradeAtWork(r, s, state.upgradeAsked)) {
    nodes.push(
      marked(
        el(
          'p',
          'callout',
          'An upgrade is running, or NekoServer is fixing one that stopped half way. App updates and the monthly check wait for it.'
        ),
        'upgrade-at-work'
      )
    );
    const progress = upgradeProgress(r.upgrade_progress);
    if (progress) nodes.push(progress);
    if (text(upgrade.phase) === 'going_back' && count(upgrade.tries) > 1) {
      nodes.push(
        marked(
          el(
            'p',
            'section-note',
            'The upgrade failed, and restoring the previous version failed once. NekoServer is trying a last time by itself. If that fails too, this page says what to do.'
          ),
          'second-try'
        )
      );
    }
  } else if (next.tag) {
    const card = el('div', 'card');
    card.append(
      el('strong', '', text(next.name, next.tag)),
      el(
        'p',
        '',
        joined([
          filled('Available: {tag}', { tag: technical(text(next.tag)) }),
          next.published_at ? filled('published {date}', { date: text(next.published_at).slice(0, 10) }) : ''
        ])
      )
    );
    if (r.put_back) {
      card.append(
        el(
          'p',
          'section-note',
          'The last attempt at this release failed, so it won’t install automatically. The last upgrade above says why. Select Upgrade NekoServer to try again.'
        )
      );
    } else if (r.auto_upgrade && numeric(next.first_seen) && numeric(r.settle_days)) {
      // The update night upgrades by itself once the release has waited.
      const from = new Date((next.first_seen + r.settle_days * 86400) * 1000);
      card.append(
        marked(
          el(
            'p',
            'section-note',
            filled(
              'Installs automatically on the first update night from {date}. Select Upgrade NekoServer to install it now.',
              { date: from.toLocaleDateString() }
            )
          ),
          'installs-by-itself'
        )
      );
    }
    const actions = el('div', 'update-actions');
    actions.append(button('Upgrade NekoServer', () => confirmUpgrade(text(next.tag))));
    if (text(next.notes).startsWith('https://github.com/fp581/NekoServer-All/releases/')) {
      const link = el('a', 'text-button', 'What changed');
      link.href = text(next.notes);
      link.target = '_blank';
      link.rel = 'noopener noreferrer';
      actions.append(link);
    }
    card.append(actions);
    nodes.push(card);
  } else {
    nodes.push(
      el(
        'p',
        '',
        numeric(r.checked_at)
          ? 'There is no newer release on this channel.'
          : 'NekoServer has not finished a release check yet.'
      )
    );
  }
  // The daily check looks for a new release once a day; this button looks now, so a
  // release out since then need not wait for the next day.
  const look = el('div', 'update-actions');
  look.append(
    button('Check for updates', () => withPin(() => appAction('update-check', {}, 'Looking for a new release…')))
  );
  nodes.push(look);
  nodes.push(
    el(
      'p',
      'section-note',
      filled(
        'A NekoServer upgrade doesn’t install Linux updates. On Arch, a release that needs a new package stops and asks you to run  {command}  in a terminal, which updates the system first.',
        { command: technical(SETUP_COMMAND) }
      )
    )
  );
  return nodes;
}
function systemUpdateRow(u) {
  const row = el('div', 'row');
  const notes = [
    u.security ? 'security fix' : '',
    u.reboot ? 'needs your server to restart' : '',
    ...words(u.restarts).map(r => filled('restarts {service}', { service: technical(text(r)) }))
  ];
  const named = { name: technical(text(u.name)), from: technical(text(u.from)), to: technical(text(u.to)) };
  row.append(
    el('span', '', u.from ? filled('{name} {from} → {to}', named) : filled('{name} {to}', named)),
    el('span', 'section-note', joined(notes))
  );
  return row;
}
/* What NekoServer installs of the system's own updates by itself (setup's
 * "security_updates" and "system_updates_monthly", both on unless switched off). A Linux
 * that updates only as a whole (Arch, openSUSE Tumbleweed: "rolling") has no security
 * updates alone, and its monthly night installs only after a startable snapshot. CentOS
 * Stream ("centos") publishes no security notices, so its weekly night installs nothing. */
function systemUpdatesNote(sys) {
  const weekly = sys?.security_weekly !== false,
    monthly = sys?.all_monthly !== false;
  let installs;
  if (sys?.rolling) installs = rollingUpdatesNote(monthly);
  else if (sys?.centos) installs = centosUpdatesNote(monthly);
  else installs = updateNightsNote(weekly, monthly);
  const recovery =
    sys?.rolling && monthly && sys?.boot_snapshots
      ? 'OS recovery backup: that snapshot, taken before each month’s Linux updates. After a bad update, start your server from it in the boot menu.'
      : 'OS recovery backup: NekoServer has not made one yet. The server settings backup saves the settings of this server and NekoServer, Samba’s settings and accounts, Steam’s settings and saves, and the extra folders you listed, not the whole system drive.';
  return sentences(
    installs,
    filled(
      'The app snapshots cannot undo a Linux, kernel or Docker upgrade. A move to a new Linux release (a new Ubuntu, say) is a separate step you do yourself. Running  {command}  also installs what NekoServer needs, and on Arch that updates the whole system.',
      { command: technical(SETUP_COMMAND) }
    ),
    recovery
  );
}
/* What NekoServer installs of a Linux that updates only as a whole. */
function rollingUpdatesNote(monthly) {
  const rolling =
    'This Linux only updates as a whole, so it has no separate security updates for the weekly update night.';
  if (monthly)
    return sentences(
      rolling,
      'NekoServer installs all Linux updates on the monthly night (the 1st), after the rest of that night’s work went well. It does so only after taking a snapshot of the system drive that the boot menu can start. Without such a snapshot, it leaves the updates to you. (The snapshot needs snapper with grub-btrfs and its grub-btrfsd service on, limine-snapper-sync and its service on, or openSUSE’s own.)'
    );
  return sentences(
    rolling,
    filled(
      'You switched off the monthly Linux updates in setup, so NekoServer does not install Linux updates. Update Linux yourself. (Setting: {setting}.)',
      { setting: technical(MONTHLY_UPDATES_OFF) }
    )
  );
}
/* What NekoServer installs of CentOS Stream, which publishes no security notices. */
function centosUpdatesNote(monthly) {
  if (monthly)
    return 'CentOS Stream publishes no security notices. So NekoServer installs all its updates, security fixes included, on the monthly night (the 1st), after the rest of that night’s work went well.';
  return filled(
    'CentOS Stream publishes no security notices, so it has no separate security updates for the weekly update night. You switched off the monthly Linux updates in setup. Update Linux yourself. (Setting: {setting}.)',
    { setting: technical(MONTHLY_UPDATES_OFF) }
  );
}
/* What NekoServer installs on the weekly and monthly update nights of any other Linux. */
function updateNightsNote(weekly, monthly) {
  if (weekly && monthly)
    return 'NekoServer installs security updates on the weekly update night, and all Linux updates on the monthly night (the 1st). Each time, it waits until the rest of that night’s work went well.';
  if (weekly)
    return filled(
      'NekoServer installs security updates on the weekly update night, after the rest of that night’s work went well. You switched off the other Linux updates in setup, so install those yourself. (Setting: {setting}.)',
      { setting: technical(MONTHLY_UPDATES_OFF) }
    );
  if (monthly)
    return filled(
      'NekoServer installs all Linux updates on the monthly night (the 1st), after the rest of that night’s work went well. You switched off the weekly security updates in setup. (Setting: {setting}.)',
      { setting: technical(SECURITY_UPDATES_OFF) }
    );
  return filled(
    'NekoServer does not install Linux updates, because you switched both kinds off in setup. Update Linux yourself. (Settings: {security} and {monthly}.)',
    { security: technical(SECURITY_UPDATES_KEY), monthly: technical(MONTHLY_UPDATES_OFF) }
  );
}
function systemTab(s) {
  const sys = s.system_updates;
  const nodes = [
    el(
      'p',
      'section-note',
      joined([
        text(sys.system, 'This system'),
        numeric(sys.checked_at) ? filled('Checked {time}', { time: ago(sys.checked_at) }) : 'Not checked yet'
      ])
    )
  ];
  const reasons = { reasons: listed(words(sys.restart_reasons), 'plain') };
  if (sys.restart === 'required') {
    nodes.push(el('p', 'callout', filled('Your server needs a restart: {reasons}.', reasons)));
  } else if (sys.restart === 'unknown' && numeric(sys.checked_at)) {
    nodes.push(
      el('p', 'section-note', filled('NekoServer cannot tell whether your server needs a restart: {reasons}.', reasons))
    );
  } else if (sys.restart === 'not_required' && reasons.reasons) {
    nodes.push(
      el('p', 'section-note', filled('No restart needed, as far as NekoServer can tell: {reasons}.', reasons))
    );
  }
  if (sys.unsupported) {
    nodes.push(el('p', 'callout', filled('{said}.', { said: withoutStop(text(sys.unsupported)) })));
  }
  if (sys.security_note) {
    nodes.push(el('p', 'section-note', filled('{said}.', { said: withoutStop(text(sys.security_note)) })));
  }
  if (numeric(sys.count)) {
    nodes.push(
      el(
        'p',
        '',
        sys.count
          ? counted(sys.count, { one: '{count} package update waiting.', other: '{count} package updates waiting.' })
          : 'No package updates waiting.'
      )
    );
    const rows = el('div', 'row-list');
    rows.append(...list(sys.updates).map(systemUpdateRow));
    nodes.push(rows);
  } else if (sys.note) {
    nodes.push(
      el(
        'p',
        '',
        filled('NekoServer cannot tell which updates are waiting: {why}.', { why: withoutStop(text(sys.note)) })
      )
    );
  }
  nodes.push(el('p', 'section-note', systemUpdatesNote(sys)));
  return nodes;
}
function renderUpdates() {
  const s = state.status;
  if (!s) {
    return;
  }
  const tab = ['apps', 'nekoserver', 'system'].includes(state.updatesTab) ? state.updatesTab : 'apps';
  for (const b of document.querySelectorAll('[data-tab]')) {
    b.setAttribute('aria-selected', String(b.dataset.tab === tab));
    b.onclick = () => {
      state.updatesTab = b.dataset.tab;
      renderUpdates();
    };
  }
  const tabs = { apps: () => appsTab(s), nekoserver: () => nekoserverTab(s), system: () => systemTab(s) };
  put('updates-tab', tabs[tab]());
}
function renderHealth() {
  const s = state.status;
  if (!s) {
    return;
  }
  const old = statusStale(),
    media = s.media,
    trusted = !old && media.status === 'current';
  const arrays = list(s.arrays),
    held = new Set(s.storage.map(d => d.id));
  const apart = arrays.filter(a => !words(a.holds).some(id => held.has(id)));
  const driveCards = s.storage.map(disk => driveCard(disk, old, arrays)).concat(apart.map(a => arrayCard(a, old)));
  put('drives', driveCards.length ? driveCards : [empty('No drives found.')]);
  put(
    'startup',
    s.startup.length ? s.startup.map(startupRow) : [empty('The startup check runs with the next status update.')]
  );
  put('monitoring', [monitorCard('heartbeat', s.heartbeat, old), monitorCard('notifications', s.notifications, old)]);
  put('readiness', [el('p', 'section-note', readinessNote(media)), ...media.checks.map(c => readinessRow(c, trusted))]);
}

/* ---------- help ---------- */
function shellQuote(v) {
  return "'" + v.replaceAll("'", String.raw`'\''`) + "'";
}
// A release's number as the server names it (shared.json "release_number").
const RELEASE_NUMBER = /^\d{1,6}\.\d{1,6}\.\d{1,6}(?:-(?:beta|rc)\.\d{1,6})?$/;
function installedScript(name) {
  const root = state.status?.storage.find(d => d.id === 'data_ssd')?.mount,
    version = state.status?.version || '';
  const safeRoot = typeof root === 'string' && /^\/[A-Za-z0-9_./-]+$/.test(root) && !root.split('/').includes('..');
  // A release's number, numbered betas and release candidates too (2.0.0-beta.2), so the
  // Help guides keep their ready-to-copy commands on a beta.
  return safeRoot && RELEASE_NUMBER.test(version) ? root + '/installer/releases/v' + version + '/' + name : null;
}
function installer(recover = false) {
  const script = installedScript('install.sh');
  if (!script) {
    return null;
  }
  return 'sudo bash ' + shellQuote(script) + (recover ? ' --recover' : '');
}
/* Where the longer guides are read: the same place the Add apps cards link to (add_apps.py). */
const GUIDE_PAGES = 'https://github.com/fp581/NekoServer-All/blob/main/nekoserver/';
const GUIDES = {
  general: {
    title: 'Find out what needs attention',
    intro: 'Start with the first urgent item. Leave your files as they are while you look.',
    steps: [
      'Check whether a backup, an update or the monthly check is running. Apps being down for a short while during those is normal.',
      'Open Server health for missing drives, full storage or stopped apps.',
      'If the server’s status is out of date, follow “Server status is out of date” in Help.'
    ],
    unit: 'nekoserver-dashboard-collect.service'
  },
  collector: {
    title: 'Server status is out of date',
    intro: 'This page can still open when the service that collects your server’s status has stopped.',
    steps: [
      'On the server, open a terminal window.',
      'Check that service and its schedule with the commands below.',
      'Make sure the apps drive is connected. If it still fails, run setup again.'
    ],
    unit: 'nekoserver-dashboard-collect.service',
    extra: 'systemctl status nekoserver-dashboard-collect.timer --no-pager'
  },
  dashboard: {
    title: 'Restart the dashboard',
    intro: 'Live readings come from the dashboard service itself. You can safely restart it.',
    steps: ['On the server, open a terminal window.', 'Run the restart command below, then reload this page.'],
    unit: 'nekoserver-dashboard.service',
    extra: 'sudo systemctl restart nekoserver-dashboard.service'
  },
  apps: {
    title: 'An app is stopped or not responding',
    intro: 'First check whether a backup, an update or the monthly check explains it.',
    steps: [
      'Open Backups and look for a task that is running. Let it finish.',
      'Try the app again. On a phone, turn on Tailscale.',
      'On Apps, right-click the app (on a phone, tap ⋯ on it) and choose Restart app. For Immich and Nextcloud, the database keeps running.',
      'Still stuck? Look at Docker on the server, or run setup again. Setup starts again whatever should be running.'
    ],
    unit: 'docker.service',
    extra: 'sudo docker ps -a',
    setup: true
  },
  vpn: {
    title: 'Downloads stopped: the download VPN is not connected',
    intro:
      'While the VPN is down, qBittorrent sends nothing at all (the kill switch). So nothing downloads from your home address.',
    steps: [
      'Open Apps and look at the Downloads through a VPN card. It says what the server knows.',
      'Check that your VPN plan is still active and allows torrents. Free plans usually forbid them.',
      'Servers and keys change, so download a fresh WireGuard or OpenVPN file from your provider and add it on that card.',
      'To download without the VPN for now, select Switch VPN off on that card.'
    ],
    unit: 'docker.service',
    extra: 'sudo docker logs --tail 50 neko-qbittorrent-gluetun-1'
  },
  /* No name on the internet is found, or nothing on it answers (collect.rs internet_alerts). */
  name_lookup: {
    title: 'Your server can’t look up names on the internet',
    intro:
      'Your server reaches the internet, but it can’t find the addresses of websites by their names. This can happen after a power cut. Your files are safe, and your apps still work at home. Updates, new downloads and setup wait until it works again.',
    steps: [
      'Restart your server. As it starts, it repairs this by itself.',
      'Wait 30 minutes. Your server checks every 10 minutes, and the alert goes away once names are found.',
      'If the alert is back, restart your router. It usually looks up the names for your whole home.',
      'If that doesn’t help either, open the guide below on your phone or another computer. It shows the repair by hand.'
    ],
    unit: 'nekoserver-name-lookup-check.service',
    page: 'RECOVERY.md#no-name-lookup-after-a-power-cut'
  },
  internet: {
    title: 'Your server can’t reach the internet',
    intro:
      'Your files are safe, and your apps still work at home. Updates and new downloads wait until the connection is back.',
    steps: [
      'Open a website on your phone, with the phone on your home Wi-Fi. If it doesn’t open, the whole home is offline. Restart your router, or ask your internet provider.',
      'If other devices are online, check the network cable or the Wi-Fi of your server.',
      'Restart your server. It checks the connection every 10 minutes, and the alert goes away once it is back.'
    ],
    unit: 'nekoserver-name-lookup-check.service',
    page: 'RECOVERY.md#no-name-lookup-after-a-power-cut'
  },
  /* Streaming in Jellyfin without its TMDB key: the key is pasted on the Apps page's card. */
  streaming: {
    title: 'Give streaming in Jellyfin its TMDB key',
    intro:
      'Jellyfin looks up films and shows that your server doesn’t have on TMDB. Without a key, they keep loading and never play. The key is free.',
    steps: [
      'On themoviedb.org, make a free account and sign in.',
      'Open Settings, then API, and copy the API Key (32 letters and digits).',
      'Open Apps, paste it in the card “Streaming in Jellyfin needs a TMDB key”, and select Save this key.',
      'After a minute, search in Jellyfin for a film you don’t have.'
    ],
    unit: 'nekoserver-streaming-key.service'
  },
  startup: {
    title: 'Get a service running again',
    intro:
      'One of your server’s services stopped with an error, or doesn’t start automatically when your server starts.',
    steps: [
      'Read its log with the commands below. The last lines usually say why.',
      'Run setup again. It switches every NekoServer service back on and starts it.',
      filled('Or start just that service with “{command}”. Its name is shown under it.', {
        command: technical(ENABLE_SERVICE_COMMAND)
      })
    ],
    unit: null,
    setup: true
  },
  backup: {
    title: 'Check a backup',
    intro: 'Don’t delete the copies you have. One failed run doesn’t mean older backups are bad.',
    steps: [
      'Check the reason shown and the free space, and that the backup drive is connected.',
      'Look at the log below. For damaged or missing files, use the repair guide.',
      'Fix the cause, then wait for the next scheduled run, or run setup again.'
    ],
    unit: null
  },
  /* The backups held from before a drive change (collect.rs backups:old-kept). */
  old_backups: {
    title: 'Backups from before the drive change',
    intro:
      'New backups are saved beside these old ones. The old ones stay, because they may be the only copy of what was on the drive before.',
    steps: [
      'Check that your apps have everything they had before the drive change.',
      'If something is missing, start the recovery menu with the command below. Its lists mark these backups as from before the drive change.',
      'When you no longer need them, open Backups and select Delete old backups. Each new backup then deletes the oldest of them.'
    ],
    recover: true,
    page: 'RECOVERY.md#backups-from-before-a-new-drive'
  },
  recovery: {
    title: 'Get your files back',
    intro: 'A restore puts the files in a new folder, so it overwrites nothing.',
    steps: [
      'Connect the backup drive you want to use.',
      'Open Restore in the menu. Choose what you want back, the backup and its date, and select Check this restore.',
      'For music, Steam and Samba settings, backup cards or a monthly snapshot, open a terminal window on the server and start the recovery menu with the command below.',
      'Check the restored files before replacing anything.',
      USB_COMES_BACK
    ],
    recover: true
  },
  integrity: {
    title: 'Repair a damaged or missing copy',
    intro:
      'When a backup copy fails the file check (its SHA-256 checksum no longer matches), you need another copy that still passes. Never delete the other copies.',
    steps: [
      'Connect the USB backup drive if you have one, so both copies are checked.',
      filled('Start the recovery menu with the command below and choose “{menu}”, then “{choice}”.', {
        menu: MENU_DRIVES,
        choice: MENU_FIX_COPIES
      }),
      'If no copy matches any more, the menu asks what to do. You can leave it as it is for now, or accept that this saved copy is lost (the menu then moves it to the folder neko-damaged). Until you decide, the monthly snapshot and updates wait.'
    ],
    recover: true
  },
  storage: {
    title: 'Check a drive or free up space',
    intro: 'Make sure the right drive is connected. A folder at the usual place doesn’t mean the drive is there.',
    steps: [
      'On the server, list the drives with the commands below.',
      'Compare sizes with the drives chosen during setup. Never format a drive to fix this.',
      'For low space, remove large files you don’t need. Never delete your only backup.'
    ],
    extra: 'lsblk -f\nfindmnt\ndf -h'
  },
  /* A drive whose own health check (SMART) warns: it may die, so the backups and a new
   * drive come first. */
  health: {
    title: 'A drive is wearing out or failing',
    intro: 'When a drive’s health check warns, the drive can stop working any day. Act while it still works.',
    steps: [
      'Open Backups and check that every backup shows a recent good copy. Connect the USB backup drive if it is not connected.',
      'Get a new drive at least as big. Connect it next to the old one and format it yourself first, because the move below never formats a drive.',
      'For the apps drive or the media drive, run the first command below in the NekoServer folder. It lists where each drive can move. Then move it with the second command (STORAGE.md, “Moving to a bigger drive”). The old drive stays as it is.',
      'For the system drive, follow RECOVERY.md, “Replace the OS and reattach the existing store”.'
    ],
    extra: 'sudo python3 migrate.py list\nsudo python3 migrate.py move --drive media_hdd --to <UUID>'
  },
  /* A drive that is too hot, and not failing (drive_health.rs). */
  drive_heat: {
    title: 'A drive is too hot',
    intro: 'A hot drive slows itself down to protect itself. Heat alone does not mean that the drive is failing.',
    steps: [
      'Check that your server’s fans turn and that nothing covers its air openings. Fans & lights shows the fans.',
      'Switch your server off and remove the dust inside.',
      'Give the drive more air: move your server out of a closed cupboard, or fit a small heat sink on the SSD.',
      'Wait 30 minutes. NekoServer then reads the temperature again, and the alert goes away once the drive has cooled down.'
    ]
  },
  acceptance: {
    title: 'Check that everything really works',
    intro: 'An app that runs, a backup that completed and a restore test that passed are three different facts.',
    steps: [
      'Play something in each app, and try your phone if you use one.',
      'Run the checker below. It saves a report.',
      'Test a restore with the recovery menu, then record that you did it with the second command (--manual).'
    ],
    acceptance: true
  },
  remote: {
    title: 'Open your apps on a phone or tablet',
    intro: 'On a phone, “localhost” means the phone itself, so your apps open through Tailscale instead.',
    steps: [
      'Install Tailscale on your phone or tablet and sign in to the same account as the server.',
      'Open this dashboard at its Tailscale address (setup showed it to you), then use the app links here.',
      'Management apps only open on the server itself.'
    ]
  },
  heartbeat: {
    title: MONITORS.heartbeat.title,
    intro: 'An outside service notices when your whole server goes offline, and warns you. This is optional.',
    steps: [
      filled(
        'To set it up, run  {command}  on the server and switch on “Warn me if the server stops checking in”. HEARTBEAT.md has the steps. The outside service must run somewhere other than this server.',
        { command: technical(SETUP_COMMAND) }
      ),
      'Check the service below, which checks in with the outside one.',
      'Test it once. You should get an alert when it stops, and another when it is back.'
    ],
    unit: 'nekoserver-heartbeat.service'
  },
  notifications: {
    title: MONITORS.notifications.title,
    intro:
      'Phone alerts come from your server even when no dashboard page is open. Browser alerts appear only while this page is open in a browser.',
    steps: [
      filled(
        'To set up phone alerts, run  {command}  on the server and switch on “Send alerts to my phone” on its first page. NOTIFICATIONS.md has the steps for the phone.',
        { command: technical(SETUP_COMMAND) }
      ),
      'Check the service below. Keep private addresses out of screenshots.'
    ],
    unit: 'nekoserver-notifications.service'
  },
  updates: {
    title: 'App updates and the monthly check',
    intro:
      'Every day, NekoServer looks for new app versions. Each one waits a few days, then installs on the weekly update night, one app at a time, after a snapshot of that app. On the 1st, the monthly check compares every backup copy and tests that a snapshot restores. It updates nothing.',
    steps: [
      'App updates on the Updates page shows each app’s version, what is waiting and when it installs. Update now and Install at the next update night take the same steps: a snapshot, the update, a check, and an attempt to restore the previous version if the check fails.',
      'An app is offline for a few minutes while it updates. If an update fails and the previous version is restored, the app runs that version, and NekoServer tries the update again next week.',
      'If an update stopped half way, NekoServer finishes it automatically. Let it finish before you change anything else.',
      filled(
        'If the same app’s update is undone every week, a big update may keep it busy for longer. Setup can give apps more time to start: “{setting}” under “{section}”, up to 1800.',
        { setting: technical(HEALTH_WAIT_KEY), section: technical(MAINTENANCE_KEY) }
      ),
      'Major version jumps wait for you to approve them.',
      'The command below shows the log of the update night. The daily check is nekoserver-update-check.service, and the monthly check is nekoserver-maintenance.service.'
    ],
    unit: 'nekoserver-updates.service'
  },
  setup: {
    title: 'Finish setting up',
    intro:
      'Setup stopped before it set up every app. The apps it has not set up yet are not broken. They are just not there yet.',
    steps: [
      'On the server, open a terminal in the NekoServer folder you downloaded.',
      filled('Run  {command}  again. It carries on where it stopped and says what still needs you.', {
        command: technical(SETUP_COMMAND)
      }),
      'Come back here. Each app appears once setup has set it up.'
    ]
  },
  fans: {
    title: 'Fans not found or not changing',
    intro:
      'NekoServer can only set fans that Linux can control. Many laptops and some motherboards control their fans themselves: the page then shows each fan’s speed but nothing to set, and you don’t need to do anything. The fans of most Intel Macs can be set.',
    steps: [
      'Check the control service with the commands below.',
      filled(
        'No fans listed at all? Install your Linux’s sensors package, run “{command}”, accept its suggestions, and restart. The package is “lm_sensors” on Arch, Fedora and RHEL, “lm-sensors” on Debian and Ubuntu, and “sensors” on openSUSE. DASHBOARD.md, “A sensor is missing”, has the command for each.',
        { command: technical(SENSORS_DETECT_COMMAND) }
      ),
      'On an Intel Mac, mbpfan or macfanctld may control the fan. The fan’s card then names the program and offers “Let NekoServer control this fan”.',
      'Fans plugged into a hub or a case controller may only show up in that device’s own app.'
    ],
    unit: 'nekoserver-control.service'
  },
  lights: {
    title: 'Lights not found or not changing',
    intro: 'NekoServer controls lights through OpenRGB, which setup installs and starts.',
    steps: [
      'Check the OpenRGB service with the commands below.',
      'Memory and motherboard lights need the i2c driver, which setup switches on. Restart your server once after setup.',
      'OpenRGB doesn’t support every device yet. Its website lists the ones it does.'
    ],
    unit: 'nekoserver-openrgb.service'
  },
  /* "The PC got slow": Processes alone does not say what is normal, so Help explains it. */
  slow: {
    title: 'The server is slow',
    intro: 'Usually one app is busy for a while, and that is normal. Processes shows which one.',
    steps: [
      'Open Processes and sort by CPU, then by memory. The top lines show what keeps the server busy.',
      'Some things are normal for a while: Immich looking at new photos (its machine learning), Jellyfin converting a video for a device, and the backups and the monthly check at night. Backups shows a task that is running. Let it finish.',
      'Memory nearly full on Hardware? With less than 8 GB, apps slow down, or Linux stops them when they need more. Close desktop apps you don’t use, or add memory.',
      'One app at the top for hours, with nothing to do? On Processes or Apps, right-click it (on a phone, tap ⋯) and choose Restart app. For Immich and Nextcloud, the database keeps running.',
      'With the assistant set up, Ask Neko what a reading means.'
    ]
  },
  sensors: {
    title: 'Why a sensor is missing',
    intro: 'The dashboard finds every sensor Linux reports, automatically.',
    steps: [
      filled(
        'Some motherboards need a driver. For many boards, install your Linux’s sensors package, run “{command}”, then restart. The package is “lm_sensors” on Arch, Fedora and RHEL, “lm-sensors” on Debian and Ubuntu, and “sensors” on openSUSE. DASHBOARD.md, “A sensor is missing”, has the command for each.',
        { command: technical(SENSORS_DETECT_COMMAND) }
      ),
      'Virtual machines usually have no sensors.',
      'NVIDIA graphics need the NVIDIA driver. Their readings update once a minute.'
    ],
    extra: '/usr/local/lib/nekoserver-dashboard/v{version}/nekoserver-runtime hardware'
  }
};
/* Whether the text was copied. A page opened over plain http has no Clipboard API at
 * all (navigator.clipboard is not there), and a browser may refuse: both are "no", so
 * the caller can say so and offer the text to select, rather than doing nothing. */
async function copied(value) {
  if (typeof navigator.clipboard?.writeText !== 'function') {
    return false;
  }
  try {
    await navigator.clipboard.writeText(value);
    return true;
  } catch {
    return false;
  }
}
async function copy(value) {
  toast(
    (await copied(value))
      ? 'Copied. Paste it into a terminal on the server.'
      : 'Couldn’t copy it. Select the command and copy it by hand.'
  );
}
function commandBox(command) {
  const box = el('div', 'command-box');
  box.append(
    el('code', '', command),
    keyed(
      button('Copy command', () => copy(command)),
      'copy'
    )
  );
  return box;
}
function note(message) {
  return el('p', 'guide-note', message);
}
function openDialog(eyebrow, title, children) {
  $('dialog-eyebrow').textContent = eyebrow;
  $('dialog-eyebrow').hidden = !eyebrow; // a title that says it all needs no line above it
  $('dialog-title').textContent = title;
  put('dialog-content', children);
  if (!$('dialog').open) {
    $('dialog').showModal();
  }
}
/* The commands a guide offers, each only when the installed paths are known. */
function guideCommands(guide, unit) {
  const nodes = [];
  if (unit) {
    nodes.push(
      commandBox(
        filled('systemctl status {unit} --no-pager\nsudo journalctl -u {unit} -n 60 --no-pager', {
          unit: technical(unit)
        })
      )
    );
  }
  if (guide.extra) {
    nodes.push(commandBox(guide.extra.replace('{version}', state.status?.version || '')));
  }
  if (guide.recover) {
    const cmd = installer(true);
    nodes.push(
      cmd
        ? commandBox(cmd)
        : note(
            filled('In the saved NekoServer folder on the server, run: {command}', {
              command: technical(RECOVER_COMMAND)
            })
          )
    );
  }
  if (guide.acceptance) {
    const script = installedScript('acceptance.py'),
      config = installedScript('config.json');
    const run =
      script && config
        ? filled('sudo python3 {script} --config {config} --profile full --save', {
            script: technical(shellQuote(script)),
            config: technical(shellQuote(config))
          })
        : null;
    // The tests you watch yourself (a test restore, say) are recorded with --manual; a
    // test recorded before is kept by later checks.
    nodes.push(
      run
        ? commandBox(run)
        : note(filled('In the saved NekoServer folder, run: {command}', { command: technical(ACCEPTANCE_COMMAND) })),
      note('To record a test you did yourself, such as a restore test, add --manual. It asks you about each one.')
    );
    if (run) {
      nodes.push(commandBox(run + ' --manual'));
    }
  }
  const setup = guide.setup ? installer() : null;
  if (setup) {
    nodes.push(note('Run setup again (it may restart your apps):'), commandBox(setup));
  }
  return nodes;
}
function showGuide(id, requestedUnit) {
  const guide = GUIDES[id] || GUIDES.general,
    steps = el('ol');
  for (const step of guide.steps) {
    steps.append(el('li', '', step));
  }
  const listed = list(state.status?.startup).some(u => u.unit === requestedUnit);
  const job = list(state.status?.backups).some(b => jobUnit(b) === requestedUnit);
  const unit = Object.values(JOB_UNITS).includes(requestedUnit) || listed || job ? requestedUnit : guide.unit;
  openDialog('HELP', guide.title, [
    el('p', '', guide.intro),
    steps,
    ...guideCommands(guide, unit),
    ...(guide.page ? [outsideLink(READ_GUIDE, GUIDE_PAGES + guide.page)] : []),
    note(
      'These commands run only when you paste them into a terminal on the server. Opening this guide changes nothing.'
    )
  ]);
}
const HELP_CARDS = [
  ['collector', 'Server status is out of date', 'Check the service that collects it.'],
  ['dashboard', 'Live hardware data stopped', 'Restart the dashboard safely.'],
  ['recovery', 'Get files back', 'Restore a backup into a separate folder.'],
  ['apps', 'An app needs help', 'Stopped apps, downtime and setup.'],
  ['remote', 'Use it on your phone', 'Tailscale, app links and logins.'],
  ['sensors', 'A sensor is missing', 'Why, and how to add one.'],
  ['fans', 'Fans don’t change', 'Find your fans and check fan control.'],
  ['lights', 'Lights don’t change', 'Check OpenRGB and the i2c driver.'],
  ['acceptance', 'Check it really works', 'Playback, backups and a restore test.'],
  ['updates', 'Updates', 'Weekly app updates, the monthly check, major versions.'],
  ['slow', 'The server is slow', 'What keeps it busy, and what is normal.']
];
function helpCard([id, title, description]) {
  const card = el('article', 'card');
  card.append(
    el('h3', '', title),
    el('p', '', description),
    keyed(
      button('View guide →', () => showGuide(id), 'text-button'),
      'help-' + id
    )
  );
  return card;
}
function errorRow([code, [title, fix]]) {
  const row = el('div', 'row'),
    body = el('div');
  body.append(el('h3', '', title), el('p', '', fix));
  row.append(el('span', 'code', code), body);
  return row;
}
function renderHelp() {
  put('help-cards', HELP_CARDS.map(helpCard));
  put('error-codes', Object.entries(ERRORS).map(errorRow));
  put('install-help', [installHelp()]);
}
/* How to install the dashboard as an app on the device being used. */
const INSTALL_STEPS = [
  [
    ua => /iPhone|iPad|iPod/.test(ua) || (/Macintosh/.test(ua) && navigator.maxTouchPoints > 1),
    'On iPhone or iPad: tap Share (□↑) in Safari, then “Add to Home Screen”.'
  ],
  [ua => /Android/.test(ua), 'On Android: open the browser menu (⋮) and choose “Install app” or “Add to Home screen”.'],
  [
    ua => /Firefox/.test(ua),
    'Firefox can’t install sites as apps. On the server, open “NekoServer Dashboard” from the app menu, and it opens in its own window. On other devices, bookmark this page, or install it with Chrome, Edge or Safari.'
  ]
];
async function installNow() {
  state.installPrompt.prompt();
  await state.installPrompt.userChoice.catch(() => null);
  state.installPrompt = null;
  renderHelp();
}
function installHelp() {
  const box = el('div', 'install'),
    ua = navigator.userAgent;
  if (matchMedia('(display-mode: standalone)').matches || navigator.standalone === true) {
    box.append(el('p', '', 'You’re using the NekoServer app.'));
    return box;
  }
  if (state.installPrompt) {
    box.append(
      el('p', '', 'Add NekoServer to your home screen or app list. It opens in its own window, without browser bars.'),
      button('Install the app', installNow, 'button')
    );
  } else {
    const step = INSTALL_STEPS.find(([matches]) => matches(ua));
    box.append(
      el(
        'p',
        '',
        step
          ? step[1]
          : 'In Chrome or Edge, use the install icon in the address bar (or menu → “Install NekoServer”). On the server itself, “NekoServer Dashboard” is in the app menu.'
      )
    );
  }
  if (!window.isSecureContext) {
    box.append(
      hint('To install it, open the dashboard at its secure Tailscale address (https://…), or on the server itself.')
    );
  }
  return box;
}
/* ---------- the report for a helper (Help page) ---------- */
/* Made by the server (report.rs) behind the PIN, and kept in this page alone. What is saved
 * and copied is the text shown, never asked for a second time. `round` goes up when the
 * report is forgotten, so one still being made then is not shown any more. */
const REPORT = { answer: null, working: false, round: 0 };
const REPORT_PIN =
  'The report brings together details of your server, so it needs your PIN on every device, including the server.';
function forgetReport() {
  REPORT.answer = null;
  REPORT.working = false;
  REPORT.round += 1;
  renderReport();
}
async function makeReport() {
  if (!signedIn()) {
    unlockDialog(makeReport, 'HELP', REPORT_PIN);
    return;
  }
  const round = (REPORT.round += 1);
  REPORT.answer = null;
  REPORT.working = true;
  renderReport();
  const answer = await postControl('diagnostic-report');
  if (round !== REPORT.round) {
    return;
  }
  REPORT.working = false;
  REPORT.answer = answer.ok ? answer : null;
  renderReport();
  if (answer.error === 'E43' && state.control?.access?.pin_set) {
    unlockDialog(makeReport, 'HELP', REPORT_PIN);
  } else if (!answer.ok) {
    toast(controlMessage(answer));
  }
}
function saveReport({ text: shown, name }) {
  const url = URL.createObjectURL(new Blob([shown], { type: 'text/plain;charset=utf-8' })),
    a = el('a');
  a.href = url;
  a.download = name;
  document.body.append(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}
async function copyReport(area) {
  if (await copied(area.value)) {
    toast('Report copied.');
    return;
  }
  // The browser cannot copy here, or did not allow it: the report is selected instead.
  area.select();
  toast('Your browser could not copy it, so the report is selected. Copy it from there.');
}
function reportBox(answer) {
  const area = el('textarea', 'report-text'),
    actions = el('div', 'dialog-actions');
  area.readOnly = true;
  area.rows = 20;
  area.value = answer.text;
  area.setAttribute('aria-label', 'The report');
  actions.append(
    keyed(
      button('Save the report', () => saveReport(answer), 'button'),
      'report-save'
    ),
    keyed(
      button('Copy the report', () => copyReport(area), 'button secondary'),
      'report-copy'
    ),
    keyed(button('Close', forgetReport, 'button secondary'), 'report-close')
  );
  return [
    el(
      'p',
      '',
      'This report leaves out your passwords, keys, addresses, names and the names of your files. Read it before you send it. If you see anything private, do not send it, and tell us.'
    ),
    area,
    actions
  ];
}
function renderReport() {
  $('report-make').disabled = REPORT.working;
  put('report', REPORT.answer ? reportBox(REPORT.answer) : []);
  $('report-working').hidden = !REPORT.working;
}

/* ---------- settings ---------- */
function systemTheme() {
  return matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light';
}
/* The two themes (DASHBOARD.md, "Themes"), each light and dark: Professional, a calm panel
 * where only the status has colour (professional.css), and Moonlit Neko, with the cat. The
 * names its light and dark are given in the switch and in Settings. Professional is the
 * one a browser starts with (index.html names it too, so the first paint is its
 * colours); the cat is a choice in Settings, kept by a browser that made it. */
const LOOKS = {
  professional: {
    name: 'Professional (quiet, no cat)',
    short: 'Professional',
    base: 'professional',
    dark: 'Dark',
    light: 'Light',
    words: 'A calm panel where only the status has colour. New browsers start with it.'
  },
  neko: {
    name: 'Moonlit Neko (with the cat)',
    short: 'Moonlit Neko',
    base: 'neko',
    dark: 'Neko night',
    light: 'Lamplight',
    words: 'Purple and peach, with the cat on every page.'
  },
  // More colours for the Professional layout (the Themes page; theme.css).
  'high-contrast': {
    name: 'High contrast',
    short: 'High contrast',
    base: 'professional',
    colours: 'contrast',
    dark: 'Dark',
    light: 'Light',
    words: 'Black on white, or white on black, with strong lines: for eyes that want more contrast.'
  },
  ocean: {
    name: 'Ocean',
    short: 'Ocean',
    base: 'professional',
    colours: 'ocean',
    dark: 'Dark',
    light: 'Light',
    words: 'The same quiet panel in deep blue-greens.'
  },
  rose: {
    name: 'Rose',
    short: 'Rose',
    base: 'professional',
    colours: 'rose',
    dark: 'Dark',
    light: 'Light',
    words: 'The same quiet panel in warm greys, with a rose accent.'
  }
};
const FIRST_LOOK = 'professional';
function look() {
  const chosen = readStore('look', FIRST_LOOK);
  return Object.hasOwn(LOOKS, chosen) ? chosen : FIRST_LOOK;
}
/* The layout without the cat (Professional's own colours, or another set of them). */
function professional() {
  return LOOKS[look()].base === 'professional';
}
let themeChoice = null; // the switch's choice, for when this browser cannot store it
function applyPreferences() {
  let theme = themeChoice ?? readStore('theme', 'dark');
  if (!['light', 'dark', 'system'].includes(theme)) {
    theme = 'dark';
  }
  const shown = theme === 'system' ? systemTheme() : theme;
  const chosen = LOOKS[look()];
  document.documentElement.dataset.nekoLook = chosen.base;
  if (chosen.colours) {
    document.documentElement.dataset.nekoColours = chosen.colours;
  } else {
    delete document.documentElement.dataset.nekoColours;
  }
  document.documentElement.dataset.nekoTheme = shown;
  // On the root itself too: no stylesheet (of a page this one is shown in) outranks it.
  document.documentElement.style.colorScheme = shown;
  labelThemeToggle();
  // The phone's browser bar (and the installed app's title bar) in the page's own colour.
  const bar = document.querySelector('meta[name="theme-color"]');
  if (bar) {
    bar.setAttribute('content', window.getComputedStyle(document.body).backgroundColor);
  }
  const size = readStore('size', 'normal');
  document.body.classList.toggle('large', size === 'large');
  document.body.classList.toggle('tv', size === 'tv');
  if (state.routed) {
    renderCats(); // a new motion setting; before the first route, route() draws them
    themesShown(); // the Themes page marks what is chosen now, however it was chosen
  }
}
/* The toggle at the top right: night or Lamplight, whichever is not showing (a "Same as
 * this device" setting becomes the one chosen). The page crossfades into it, or its
 * colours ease over where crossfading is not offered; with less motion asked for it
 * simply switches. */
function shownTheme() {
  return document.documentElement.dataset.nekoTheme === 'light' ? 'light' : 'dark';
}
function labelThemeToggle() {
  const toLight = shownTheme() === 'dark';
  const names = LOOKS[look()];
  const button = $('theme-toggle');
  button.title = filled('Switch to {theme}', { theme: toLight ? names.light : names.dark });
  button.setAttribute(
    'aria-label',
    toLight ? filled('Switch to the light theme ({theme})', { theme: names.light }) : 'Switch to the dark theme'
  );
}
function toggleTheme() {
  themeChoice = shownTheme() === 'dark' ? 'light' : 'dark';
  saveStore('theme', themeChoice);
  void keepPreferences(['theme']);
  const root = document.documentElement;
  if (matchMedia('(prefers-reduced-motion: reduce)').matches) {
    applyPreferences();
    return;
  }
  if (typeof document.startViewTransition === 'function') {
    document.startViewTransition(applyPreferences);
    return;
  }
  root.classList.add('theme-easing');
  applyPreferences();
  setTimeout(() => root.classList.remove('theme-easing'), 500);
}
/* ---------- each person's theme, kept on the server (the Themes page) ----------
 * The choices (theme, light or dark, text size, the cat's motion) are kept by the server
 * for the person Tailscale names, and for the
 * server's own browser, so they follow that person to every device; someone on the home
 * network has no name there, and their choice stays in their browser (the page says
 * which). The browser's own copy is still what the page starts with, so nothing flashes. */
const KEPT = ['look', 'theme', 'size', 'motion'];
const KEPT_FIRST = { look: FIRST_LOOK, theme: 'dark', size: 'normal', motion: 'system' };
// What each may be, as the server takes it (preferences.rs): anything else a browser kept
// (from an older release, say) is said as the first one, or the whole request is refused.
const KEPT_VALUES = {
  theme: ['light', 'dark', 'system'],
  size: ['normal', 'large', 'tv'],
  motion: ['system', 'on', 'off']
};
// edits: how many times a choice was made here (an answer asked for before one is old).
const PREFS = { who: null, local: false, kept: false, asked: false, asking: false, edits: 0 };
function preferencesNow() {
  const kept = key => {
    const value = readStore(key, KEPT_FIRST[key]);
    return KEPT_VALUES[key].includes(value) ? value : KEPT_FIRST[key];
  };
  // The theme: one this release has, whatever the browser kept.
  return { look: look(), theme: kept('theme'), size: kept('size'), motion: kept('motion') };
}
/* Whether this browser keeps anything (a private window may not). One that does not has
 * only the choices it started with: they are never sent to the server over what the
 * person chose elsewhere, and the server's are not taken (they could not be kept here). */
function browserKeeps() {
  return saveStore('keeps', true) && readStore('keeps', false) === true;
}
async function askPreferences(body) {
  try {
    const response = await fetch('/api/preferences', {
      method: body ? 'POST' : 'GET',
      cache: 'no-store',
      credentials: 'same-origin',
      headers: body ? { 'Content-Type': 'application/json' } : {},
      body: body ? JSON.stringify(body) : undefined
    });
    return object(await response.json());
  } catch {
    return {};
  }
}
/* Who the server says is asking, and whether it keeps choices for them. */
function whoIsAsking(answer) {
  PREFS.asked = true;
  PREFS.who = typeof answer.who === 'string' ? answer.who : null;
  PREFS.local = askedOnServer(answer);
  PREFS.kept = answer.kept === true;
}
/* The name a runtime of 2.0.0-rc.13 or earlier gives the browser on the server itself, the
 * only way it says so (it sends no `local`). Kept as it was for that older runtime. */
const OLD_LOCAL_WHO = 'this server';
/* Whether the preferences answer is for the browser on the server itself. */
function askedOnServer(answer) {
  return typeof answer.local === 'boolean' ? answer.local : answer.who === OLD_LOCAL_WHO;
}
/* What the server keeps for this person, taken over what this browser had (they chose
 * it on another device since). A theme this release does not have is left alone. */
function takePreferences(answer) {
  whoIsAsking(answer);
  const theirs = object(answer.preferences);
  let changed = false;
  for (const key of KEPT) {
    const value = theirs[key];
    const known = typeof value === 'string' && (key !== 'look' || Object.hasOwn(LOOKS, value));
    if (known && value !== readStore(key, KEPT_FIRST[key])) {
      saveStore(key, value);
      changed = true;
    }
  }
  return changed;
}
async function loadPreferences() {
  const edits = PREFS.edits;
  const answer = await askPreferences(null);
  PREFS.asking = false; // asked: one that got no answer is asked again when Themes is next opened
  if (answer.ok !== true) {
    return;
  }
  const onServer = object(answer.preferences);
  const unsent = words(readStore('unsent', []));
  if (edits !== PREFS.edits || !browserKeeps()) {
    // A choice made here while the server was being asked is the newer one (and is on its
    // way there); a browser that keeps nothing shows who it is, and stays as it is.
    takePreferences({ ...answer, preferences: null });
  } else if (unsent.length) {
    // Chosen here while the server could not be reached: sent now, and never undone by
    // what the server still has. The rest is taken from the server as always.
    const notChosenHere = Object.fromEntries(Object.entries(onServer).filter(([key]) => !unsent.includes(key)));
    if (takePreferences({ ...answer, preferences: notChosenHere })) {
      themeChoice = null;
      applyPreferences();
    }
    void keepPreferences(unsent);
  } else if (takePreferences(answer)) {
    themeChoice = null;
    applyPreferences();
  } else if (PREFS.kept && !KEPT.some(key => typeof onServer[key] === 'string')) {
    void keepPreferences(KEPT); // nothing kept for them yet: what this browser has is the start
  }
  if (state.route === 'themes') {
    withFocus(renderThemes);
  }
}
/* The choices just made (`keys`) sent to the server: only those, so a device that switches
 * to light does not send its own theme over the one chosen on another. One that could not
 * be sent is remembered ("unsent") and sent at the next start. */
async function keepPreferences(keys) {
  PREFS.edits += 1;
  if (!browserKeeps()) {
    return;
  }
  const waiting = words(readStore('unsent', []));
  const sending = [...new Set([...waiting, ...keys])].filter(key => KEPT.includes(key));
  saveStore('unsent', sending);
  const now = preferencesNow();
  const answer = await askPreferences(Object.fromEntries(sending.map(key => [key, now[key]])));
  if (answer.ok === true) {
    whoIsAsking(answer);
  }
  if (typeof answer.ok === 'boolean') {
    // Answered, kept or refused: these are no longer waiting (one the server refuses is not
    // sent for ever). What another save added meanwhile stays on the list.
    saveStore(
      'unsent',
      words(readStore('unsent', [])).filter(key => !sending.includes(key))
    );
  }
}
/* Who the choice is remembered for, in a sentence. */
function themesRemembered() {
  if (!PREFS.asked) {
    return 'Your theme is saved in this browser.';
  }
  if (PREFS.kept && PREFS.local) {
    return 'Your theme is saved for the browser on the server itself.';
  }
  if (PREFS.kept && PREFS.who) {
    return filled('Your theme is saved for {who}, on every device where you open the dashboard through Tailscale.', {
      who: asGiven(PREFS.who)
    });
  }
  return 'Your theme is saved in this browser only, because on the home network the dashboard does not know who you are. Open it through Tailscale, and your theme follows you to every device.';
}
/* `from`: the control pressed (a picture's id, the checkbox's), which is drawn anew with
 * the page: the keyboard stays on it. */
function chooseTheme(key, scheme, from) {
  saveStore('look', key);
  if (scheme) {
    themeChoice = scheme;
    saveStore('theme', scheme);
  }
  const done = () => {
    applyPreferences();
    renderThemes();
    if (from) {
      $(from)?.focus();
    }
  };
  if (typeof document.startViewTransition === 'function' && !matchMedia('(prefers-reduced-motion: reduce)').matches) {
    document.startViewTransition(done);
  } else {
    done();
  }
  void keepPreferences(scheme ? ['look', 'theme'] : ['look']);
}
/* A small picture of a theme in one scheme: a strip of the side bar, a panel with a
 * heading, a line of text, the three statuses and a button, all in the theme's own
 * colours (theme.css gives them to [data-neko-preview]). Pressing it chooses that. */
function themePicture(key, scheme, chosen) {
  const names = LOOKS[key];
  const schemeName = scheme === 'dark' ? names.dark : names.light;
  const picture = el('button', 'theme-picture' + (chosen ? ' chosen' : ''));
  picture.type = 'button';
  picture.dataset.nekoPreview = names.colours || names.base;
  picture.style.colorScheme = scheme;
  picture.id = 'theme-' + key + '-' + scheme;
  // Chosen or not is said by aria-pressed alone (in the name too, it was read out twice).
  picture.setAttribute('aria-pressed', chosen ? 'true' : 'false');
  picture.setAttribute('aria-label', names.short + ', ' + schemeName);
  const side = el('span', 'theme-picture-side');
  side.append(el('i'), el('i'), el('i'));
  const panel = el('span', 'theme-picture-panel');
  const statuses = el('span', 'theme-picture-statuses');
  for (const status of ['pass', 'warning', 'fail']) {
    statuses.append(el('i', status));
  }
  panel.append(el('b', '', 'Aa'), el('span', 'theme-picture-line'), statuses, el('span', 'theme-picture-button'));
  picture.append(side, panel, el('span', 'theme-picture-name', schemeName));
  picture.addEventListener('click', () => chooseTheme(key, scheme, picture.id));
  return picture;
}
/* Settings' way to the page that shows every theme. */
function themesLink() {
  const link = el('a', 'text-link', 'View all themes →');
  link.href = '#themes';
  link.addEventListener('click', () => $('dialog').close?.());
  return link;
}
/* The Themes page drawn again when it is the one shown (a choice made in Settings or with
 * the switch at the top is its choice too). */
function themesShown() {
  if (state.route === 'themes') {
    const held = document.activeElement?.id || ''; // the page's own controls keep their ids
    renderThemes();
    if (held.startsWith('theme')) {
      $(held)?.focus();
    }
  }
}
function renderThemes() {
  if (!PREFS.asked && !PREFS.asking) {
    PREFS.asking = true;
    void loadPreferences();
  }
  const now = look(),
    setting = text(themeChoice ?? readStore('theme', 'dark'), 'dark'),
    shown = shownTheme();
  const cards = Object.entries(LOOKS).map(([key, names]) => {
    const card = el('article', 'card theme-card' + (key === now ? ' chosen' : ''));
    card.append(cardHeading(names.short, key === now ? badge('pass', 'Chosen') : el('span')), el('p', '', names.words));
    const pictures = el('div', 'theme-pictures');
    for (const scheme of ['dark', 'light']) {
      pictures.append(themePicture(key, scheme, key === now && shown === scheme));
    }
    card.append(pictures);
    return card;
  });
  const follow = el('label', 'media-choice'),
    box = el('input');
  Object.assign(box, { type: 'checkbox', id: 'themes-follow', checked: setting === 'system' });
  // As things are when it is pressed, not when the page was drawn: the theme may have been
  // changed in Settings or with the switch at the top since (the page then put the old one back).
  box.addEventListener('change', () => chooseTheme(look(), box.checked ? 'system' : shownTheme(), box.id));
  follow.append(box, el('span', '', 'Match this device’s light or dark setting'));
  put('themes-list', cards);
  put('themes-more', [follow, hint(themesRemembered()), hint('Text size and the cat’s motion are in Settings (⚙).')]);
}
function choice(label, key, options, fallback) {
  const wrap = el('label', 'field', label),
    select = el('select');
  for (const [value, name] of options) {
    const option = el('option', '', name);
    option.value = value;
    select.append(option);
  }
  select.value = readStore(key, fallback);
  select.addEventListener('change', () => {
    if (key === 'theme') {
      themeChoice = select.value;
    }
    saveStore(key, select.value);
    applyPreferences();
    void keepPreferences([key]);
    if (key === 'look') {
      preferences(); // again, so the light and dark choices carry the theme's own names
      $('dialog').querySelector('select')?.focus();
    }
  });
  wrap.append(select);
  return wrap;
}
async function toggleAlerts() {
  if (readStore('notify', false)) {
    saveStore('notify', false);
    preferences();
    return;
  }
  if (!('Notification' in window)) {
    toast('This browser can’t show alerts.');
    return;
  }
  const permission = await Notification.requestPermission().catch(() => 'denied');
  if (permission !== 'granted') {
    toast('This browser did not allow notifications. Allow them in this site’s browser settings, then try again.');
    return;
  }
  saveStore('notify', true);
  toast('Browser alerts are on while this page is open.');
  preferences();
}
function alertsOn() {
  return 'Notification' in window && Notification.permission === 'granted' && readStore('notify', false) === true;
}
function preferences() {
  const names = LOOKS[look()];
  openDialog('', 'Settings', [
    el('p', '', sentences(themesRemembered(), 'These settings change only how the dashboard looks.')),
    themesLink(),
    choice(
      'Theme',
      'look',
      Object.entries(LOOKS).map(([key, l]) => [key, l.name]),
      FIRST_LOOK
    ),
    choice(
      'Appearance',
      'theme',
      [
        ['dark', names.dark],
        ['light', professional() ? names.light : 'Lamplight (soft and warm)'],
        ['system', 'Same as this device']
      ],
      'dark'
    ),
    // The cat's setting, only where there is a cat.
    ...(professional()
      ? []
      : [
          choice(
            'Cat animation',
            'motion',
            [
              ['system', 'Same as this device'],
              ['on', 'Moving'],
              ['off', 'Still pictures']
            ],
            'system'
          )
        ]),
    choice(
      'Text size',
      'size',
      [
        ['normal', 'Normal'],
        ['large', 'Large'],
        ['tv', 'TV (across the room)']
      ],
      'normal'
    ),
    el(
      'p',
      '',
      'This browser can alert you to urgent problems while this page is open. Phone alerts are separate, and you set them up in setup.'
    ),
    keyed(button(alertsOn() ? 'Turn off browser alerts' : 'Turn on browser alerts', toggleAlerts), 'browser-alerts'),
    el('h3', 'sub-head', OWNERS_TITLE),
    el('p', '', 'The dashboard opens only for you. You can also let other people in your Tailscale network see it.'),
    keyed(button('Choose who can see it', showOwners), 'owners'),
    el('h3', 'sub-head', 'Use it like an app'),
    installHelp()
  ]);
}
/* ---------- who can see this dashboard ---------- */
/* The owner's own Tailscale account, and the people they added (runtime owners.rs). Reading
 * the list and changing it both need the PIN, on the server too. */
const OWNERS_TITLE = 'Who can see this dashboard';
const OWNERS_PIN =
  'You need your PIN on every device, including the server, to see or change who can open the dashboard.';
const NO_OUTSIDERS =
  'You can’t add a device from someone else’s Tailscale network, because your server can’t be sure who uses it. You can’t add a device with a Tailscale tag either, because it belongs to no person.';
/* Asks the control service; `then` gets its answer. The PIN is asked for when it is needed. */
async function askOwners(op, body, then) {
  if (state.control?.access?.pin_set === false) {
    toast('This needs a PIN, and your server has none yet. To choose one, run setup again on the server.');
    return;
  }
  const answer = await postControl(op, body);
  if (answer.ok) {
    then(answer);
  } else if (answer.error === 'E43') {
    unlockDialog(() => void askOwners(op, body, then), '', OWNERS_PIN);
  } else {
    toast(controlMessage(answer));
  }
}
function showOwners() {
  void askOwners('owners-state', {}, ownersDialog);
}
function changeOwners(change, login) {
  void askOwners('owners-change', { change, ...(login ? { login } : {}) }, answer => {
    ownersDialog(answer);
    toast(text(answer.message, 'Saved.'));
    void load('status');
  });
}
/* "Sam (sam@example.com)", or the login alone for someone without a name. */
function personWords(person) {
  const login = text(person.login),
    name = text(person.name);
  return name && name !== login ? filled('{name} ({login})', { name: asGiven(name), login: technical(login) }) : login;
}
function confirmAddOwner(person) {
  const named = { person: asGiven(personWords(person)) };
  confirmDialog(
    '',
    filled('Let {person} see this dashboard?', named),
    [
      'They will see everything you see here: your server’s status, drives and backups. If they know the PIN, they can also change everything.',
      'You can remove them here at any time.'
    ],
    'Let them see it',
    () => changeOwners('add', text(person.login))
  );
}
function confirmRemoveOwner(person) {
  confirmDialog(
    '',
    filled('Remove {person}?', { person: asGiven(personWords(person)) }),
    'They can no longer open this dashboard. Their logins for your apps stay as they are.',
    'Remove them',
    () => changeOwners('remove', text(person.login))
  );
}
function ownerRow(words, action = null) {
  const row = el('div', 'update-actions');
  row.append(el('span', '', words), ...(action ? [action] : []));
  return row;
}
/* The server's own account: always in, so it has no button. */
function ownAccountRow(answer) {
  if (answer.account) {
    return ownerRow(
      filled('{person}: your own account, which always works', { person: asGiven(personWords(answer.account)) })
    );
  }
  return hint(
    answer.tailscale === true
      ? 'Your server has a Tailscale tag, so it can’t tell which account is yours. Add yourself here.'
      : 'Tailscale did not answer just now, so the people in your network can’t be shown. Try again in a minute.'
  );
}
/* A login typed by hand, for someone Tailscale does not know here yet. */
function ownerForm() {
  const form = el('form', 'unlock'),
    input = inputOf('text', '', { autocomplete: 'off', required: true, maxLength: 200 });
  const add = button('Add this person', () => {}, 'button small');
  add.type = 'submit';
  form.append(field('Someone else’s Tailscale login', input, 'For example sam@example.com'), keyed(add, 'owner-typed'));
  form.addEventListener('submit', event => {
    event.preventDefault();
    const login = input.value.trim();
    if (login) {
      confirmAddOwner({ login });
    }
  });
  return form;
}
function ownersDialog(answer) {
  const owners = list(answer.owners),
    people = list(answer.people);
  const remove = person =>
    keyed(
      button('Remove', () => confirmRemoveOwner(person)),
      'owner-remove-' + text(person.login)
    );
  const add = person =>
    keyed(
      button(filled('Add {person}', { person: asGiven(personWords(person)) }), () => confirmAddOwner(person)),
      'owner-add-' + text(person.login)
    );
  openDialog('', OWNERS_TITLE, [
    ownAccountRow(answer),
    ...owners.map(person => ownerRow(personWords(person), remove(person))),
    ...(people.length ? [el('h3', 'sub-head', 'Other people in your Tailscale network'), ...people.map(add)] : []),
    ownerForm(),
    hint(NO_OUTSIDERS),
    ...(answer.chosen === true
      ? []
      : [
          keyed(
            button('Keep it only for me', () => changeOwners('only_me')),
            'owners-only-me'
          )
        ])
  ]);
}
function notify() {
  if (statusStale() || !alertsOn()) {
    return;
  }
  const urgent = state.issues.filter(i => i.level === 'critical');
  for (const id of notified) {
    // deleting while iterating a Set is safe
    if (!urgent.some(i => i.id === id)) {
      notified.delete(id);
    }
  }
  for (const issue of urgent.slice(0, 3).filter(i => !notified.has(i.id))) {
    notified.add(issue.id);
    try {
      new Notification(filled('NekoServer · {alert}', { alert: issue.title }), {
        body: 'Open the dashboard to see what to do.',
        tag: 'neko-' + issue.id
      });
    } catch {
      /* optional */
    }
  }
}
let toastTimer;
function toast(message) {
  clearTimeout(toastTimer);
  // An open dialog dims everything behind it, so the message goes inside it (top layer).
  const host = $('dialog').open ? $('dialog') : document.body;
  if ($('toast').parentElement !== host) {
    host.append($('toast'));
  }
  $('toast').hidden = false;
  $('toast').textContent = message;
  toastTimer = setTimeout(() => {
    $('toast').hidden = true;
  }, 4500);
}
function moreMenu() {
  const nav = el('nav', 'more-list');
  nav.setAttribute('aria-label', 'All pages');
  for (const [id, name] of Object.entries(ROUTES)) {
    if (id === 'ask' && !assistantSetUp()) {
      continue;
    }
    if ((id === 'cards' && !cardsOn()) || (id === 'nest' && !nestOn())) {
      continue;
    }
    if (id === 'broken') {
      continue; // opened from the drive's alert and its card
    }
    const a = el('a', id === state.route ? 'nav active' : 'nav', name);
    a.href = '#' + id;
    a.addEventListener('click', () => $('dialog').close());
    nav.append(a);
  }
  openDialog('', 'All pages', [nav, button('Open settings', preferences)]);
}

/* ---------- restore ---------- */
/* The Restore page (DASHBOARD.md, "Restore"): choose what to get back, from which backup and
 * date; see exactly what would be restored; then restore it into a new folder. The page only
 * asks: the control service checks each request and has it done as root by restore_page.py,
 * with the recovery menu's own code. Everything here needs the PIN, as the lists show the
 * person's own file names. */
const RESTORE = {
  answer: null, // restore-state's last answer
  asked: false, // the backups were looked for since the page was opened
  refused: '', // why the last request was not done, until the next one
  waiting: null, // {job, id}: what was asked for here and has not answered yet
  checked: null, // {id, key}: the check asked for last, and the choice it was of
  password: null, // the backup password's box, kept while the page is drawn again
  states: 0, // restore-state asked for so far: only the newest answer is taken
  timer: 0,
  drawn: '', // what the form was last drawn from: typing in it is never undone
  form: newRestoreForm()
};
const RESTORE_POLL = 1500; // how often the page looks while a job is at work
const RESTORE_ANSWERS = { look: 'found', names: 'names', check: 'plan', restore: 'result' };
const RESTORE_PIN =
  'Restoring shows the names of your files and needs the server’s administrator rights, so NekoServer asks for your PIN on every device.';
const RESTORE_REFRESH = 'Refresh backups';
const RESTORE_NOT_ANSWERED = 'Your server stopped before it could answer. Try again.';
const RESTORE_WORKING = {
  look: 'Looking for your backups…',
  names: 'Reading the backup’s list of files…',
  check: 'Checking what would be restored…',
  restore: 'Restoring your files…'
};
const RESTORE_OUTCOME = {
  done: ['pass', 'Done'],
  partial: ['warning', 'Partly done'],
  refused: ['warning', 'Not done'],
  failed: ['fail', 'Failed']
};
// The kinds whose files can be picked one by one: the others are restored as they are.
const RESTORE_WITH_FILES = new Set(['photos', 'cloud']);

function newRestoreForm() {
  return { what: '', place: '', backup: '', who: '', one: false, path: '', folder: '', find: '' };
}
/* What the page showed of the backups, forgotten: Lock hides the names of the files. */
function forgetRestore() {
  clearTimeout(RESTORE.timer);
  Object.assign(RESTORE, { answer: null, asked: false, refused: '', waiting: null, checked: null, password: null });
  Object.assign(RESTORE, { drawn: '', form: newRestoreForm() });
}
function restoreFound() {
  return object(object(RESTORE.answer).found);
}
function restoreWorking() {
  return object(RESTORE.answer).working === true;
}
/* What is chosen now, as the server takes it. */
function restoreChoice(f = RESTORE.form) {
  return { what: f.what, who: f.who, backup: f.backup, path: f.one ? f.path : '' };
}
function restoreKey(choice) {
  return JSON.stringify([choice.what, choice.who, choice.backup, choice.path]);
}
async function restoreState() {
  const asked = ++RESTORE.states;
  const answer = await postControl('restore-state');
  if (asked !== RESTORE.states) {
    return; // a newer one was asked for meanwhile: its answer is the one shown
  }
  clearTimeout(RESTORE.timer);
  if (answer.ok) {
    RESTORE.answer = answer;
    restoreAnswered(answer);
  } else if (answer.error === 'E43') {
    forgetRestore();
    RESTORE.asked = true; // not asked again by itself: the unlock ran out
    void load('control');
  }
  const draw = { restore: renderRestore, broken: renderBroken }[state.route];
  if (!draw) {
    return;
  }
  if (restoreWorking()) {
    RESTORE.timer = setTimeout(() => void restoreState(), RESTORE_POLL);
  }
  withFocus(draw);
}
/* What was asked for here has ended: its answer is there, or its run was cut off. */
function restoreAnswered(answer) {
  const { waiting } = RESTORE;
  if (answer.working || !waiting) {
    return;
  }
  RESTORE.waiting = null;
  const given = object(answer[RESTORE_ANSWERS[waiting.job]]);
  if (given.id !== waiting.id) {
    RESTORE.refused = RESTORE_NOT_ANSWERED;
  } else if (['look', 'names'].includes(waiting.job) && given.state !== 'done') {
    RESTORE.refused = text(given.message);
  }
}
async function restoreAsk(job, fields = {}) {
  const answer = await postControl('restore-start', { job, ...fields });
  if (answer.error === 'E43' && state.control?.access?.pin_set) {
    unlockDialog(() => void restoreAsk(job, fields), 'RESTORE', RESTORE_PIN);
    return;
  }
  RESTORE.refused = answer.ok ? '' : controlMessage(answer);
  if (answer.ok) {
    RESTORE.waiting = { job, id: text(answer.id) };
    if (job === 'check') {
      RESTORE.checked = { id: text(answer.id), key: restoreKey(fields) };
      RESTORE.password = null;
    }
  }
  await restoreState();
}
async function restoreOpen() {
  RESTORE.asked = true;
  await restoreState();
  if (signedIn() && RESTORE.answer && !restoreWorking()) {
    await restoreAsk('look');
  }
}

/* ---- the choices ---- */
function restoreKind() {
  return list(restoreFound().kinds).find(k => k.kind === RESTORE.form.what) || null;
}
function restorePlace(kind) {
  return list(kind?.places).find(p => p.place === RESTORE.form.place) || null;
}
/* The choice made whole: a kind's newest place, a place's recommended date and its first
 * person are chosen until another is, and what a new choice does not have is let go. */
function restoreFit(kind) {
  const f = RESTORE.form,
    places = list(kind?.places);
  if (!places.length) {
    Object.assign(f, { place: '', backup: '', who: '', path: '' });
    return;
  }
  if (!restorePlace(kind)) {
    f.place = places.reduce((best, p) => (text(p.date) > text(best.date) ? p : best)).place;
  }
  const place = restorePlace(kind),
    backups = list(place.backups);
  if (!backups.some(b => b.id === f.backup)) {
    f.backup = text((backups.find(b => b.recommended) || backups[0])?.id);
  }
  const people = restorePeople(kind, place);
  if (!people.some(([id]) => id === f.who)) {
    f.who = people[0]?.[0] ?? '';
  }
}
/* Whose files, or which app's settings, a backup can give back: [[id, words]]. */
function restorePeople(kind, place) {
  if (kind.kind === 'cloud') {
    return words(place.who).map(user => [user, user]);
  }
  if (kind.kind !== 'apps') {
    return [];
  }
  const chosen = list(place.backups).find(b => b.id === RESTORE.form.backup);
  return [['', 'Every app'], ...words(chosen?.apps).map(app => [app, appSpec(app)?.name || app])];
}
/* A new choice: the file or folder picked in the backup chosen before is not in this one. */
function restoreChoose(change) {
  Object.assign(RESTORE.form, { path: '', folder: '', find: '' }, change);
  RESTORE.refused = '';
  withFocus(renderRestore);
}
function restoreRadios(name, title, options, chosen, change) {
  const box = el('fieldset', 'media-how');
  box.append(el('legend', '', title));
  for (const [value, label] of options) {
    const choice = mediaRadio('restore-' + name, value, label, value === chosen, () => restoreChoose(change(value)));
    keyed(choice.radio, 'restore-' + name + ':' + value);
    box.append(choice);
  }
  return box;
}
function restoreSelect(name, title, options, chosen, change) {
  const select = keyed(el('select'), 'restore-' + name);
  for (const [value, label] of options) {
    const option = el('option', '', label);
    option.value = value;
    select.append(option);
  }
  select.value = chosen;
  select.addEventListener('change', () => restoreChoose(change(select.value)));
  return field(title, select);
}
const RESTORE_WHO = { cloud: 'Whose files?', apps: 'Which app’s settings?' };
/* Where the backup is, its date, and whose files or which app's settings. */
function restoreBackupFields(kind) {
  const f = RESTORE.form,
    place = restorePlace(kind);
  const nodes = [
    restoreRadios(
      'place',
      'Which backup?',
      kind.places.map(p => [p.place, text(p.words)]),
      f.place,
      value => ({ place: value, backup: '' })
    )
  ];
  if (kind.newest) {
    nodes.push(hint(text(kind.newest)));
  }
  nodes.push(...words(place.notes).map(note => longText('hint', note)));
  const dates = list(place.backups).map(b => [b.id, text(b.words)]);
  nodes.push(restoreSelect('date', 'From which date?', dates, f.backup, value => ({ backup: value })));
  const people = restorePeople(kind, place);
  if (people.length) {
    nodes.push(restoreSelect('who', RESTORE_WHO[kind.kind], people, f.who, value => ({ who: value })));
  }
  return nodes;
}
const RESTORE_PARTS = [
  ['all', 'All of it'],
  ['one', 'One file or folder']
];
function restorePartFields(kind) {
  if (!RESTORE_WITH_FILES.has(kind.kind)) {
    return [];
  }
  const f = RESTORE.form;
  const parts = restoreRadios('part', 'How much of it?', RESTORE_PARTS, f.one ? 'one' : 'all', value => ({
    one: value === 'one'
  }));
  return f.one ? [parts, restoreBrowser()] : [parts];
}

/* ---- one file or folder ---- */
function restoreNames(folder, find = '') {
  Object.assign(RESTORE.form, { folder, find });
  void restoreAsk('names', { ...restoreChoice(), path: '', folder, find });
}
/* The names listed last, when they are of the backup chosen now. */
function restoreListed() {
  const names = object(object(RESTORE.answer).names),
    of = object(names.choice);
  const now = { ...restoreChoice(), path: '' };
  return names.state === 'done' && restoreKey({ ...of, path: '' }) === restoreKey(now) ? names : null;
}
function restoreBrowser() {
  const box = el('div', 'media-browse'),
    f = RESTORE.form,
    names = restoreListed();
  if (f.path) {
    box.append(
      el('p', '', filled('Chosen: {path}', { path: technical(f.path) })),
      keyed(
        button('Choose another', () => {
          f.path = '';
          withFocus(renderRestore);
        }),
        'restore-another'
      )
    );
    return box;
  }
  if (!names) {
    const open = keyed(
      button('Show files', () => restoreNames('')),
      'restore-show-files'
    );
    open.disabled = restoreWorking();
    box.append(hint('Look through this backup’s files, then choose one file or folder.'), open);
    return box;
  }
  box.append(restoreFinder(), ...restoreCrumbs(names), restoreEntries(names), ...restoreListNotes(names));
  if (f.what === 'photos') {
    box.append(hint('Immich may store a photo under a name of its own, not the one it had on your phone.'));
  }
  return box;
}
function restoreFinder() {
  const form = el('form', 'restore-find'),
    input = inputOf('search', RESTORE.form.find);
  keyed(input, 'restore-find');
  const go = el('button', 'button small secondary', 'Find files');
  go.type = 'submit';
  form.append(field('Part of a file’s name', input), go);
  form.addEventListener('submit', e => {
    e.preventDefault();
    restoreNames('', input.value.trim());
  });
  return form;
}
function restoreCrumbs(names) {
  const row = el('div', 'update-actions');
  if (names.find) {
    row.append(button('Show all folders', () => restoreNames('')));
    return [hint(filled('Files with “{word}” in their name:', { word: asGiven(names.find) })), row];
  }
  if (!names.folder) {
    return [];
  }
  const above = names.folder.split('/').slice(0, -1).join('/');
  row.append(
    keyed(
      button('Up', () => restoreNames(above)),
      'restore-up'
    )
  );
  return [hint(filled('In {path}:', { path: technical(names.folder) })), row];
}
function restoreEntries(names) {
  const entries = list(names.entries);
  if (!entries.length) {
    return hint(names.find ? 'No file with that in its name.' : 'Nothing in this folder.');
  }
  const listing = el('ul', 'restore-names');
  listing.append(...entries.map(restoreEntry));
  return listing;
}
function restoreEntry(entry) {
  const row = el('li'),
    path = text(entry.path),
    folder = entry.type === 'folder';
  const name = folder
    ? button(filled('{name}/', { name: asGiven(entry.name) }), () => restoreNames(path), 'text-button')
    : el('span', '', asGiven(text(entry.name)));
  const pick = button(folder ? 'Choose folder' : 'Choose file', () => {
    RESTORE.form.path = path;
    withFocus(renderRestore);
  });
  pick.setAttribute('aria-label', filled('Choose {path}', { path: technical(path) }));
  const size = folder ? counted(count(entry.files), FILES) : numeric(entry.bytes) && bytes(entry.bytes);
  row.append(name, el('span', 'hint', size || ''), pick);
  return row;
}
function restoreListNotes(names) {
  const notes = [];
  if (names.more) {
    notes.push(
      hint(
        counted(list(names.entries).length, {
          one: 'Only the first {count} is listed. To see others, search for part of a name.',
          other: 'Only the first {count} are listed. To see others, search for part of a name.'
        })
      )
    );
  }
  if (count(names.not_shown)) {
    notes.push(
      hint(
        counted(names.not_shown, {
          one: '{count} name can’t be shown here. Restore the whole folder to get it back.',
          other: '{count} names can’t be shown here. Restore the whole folder to get them back.'
        })
      )
    );
  }
  return notes;
}

/* ---- the check, and the restore ---- */
function restoreCheckButton() {
  const choice = restoreChoice();
  const go = keyed(
    button('Check this restore', () => void restoreAsk('check', choice), 'button'),
    'restore-check'
  );
  go.disabled = restoreWorking() || !choice.backup || (RESTORE.form.one && !choice.path);
  return go;
}
/* The check of what is chosen now: null while it is of something else, or not there yet. */
function restorePlan() {
  const plan = object(object(RESTORE.answer).plan),
    { checked } = RESTORE;
  return checked && checked.id === plan.id && checked.key === restoreKey(restoreChoice()) ? plan : null;
}
function restorePlanCard(plan) {
  const card = marked(el('article', 'card'), 'restore-plan:' + text(plan.state));
  if (plan.state !== 'done') {
    card.append(cardHeading('This can’t be restored now', badge('warning', 'Not done')));
    card.append(el('p', '', text(plan.message)));
    return card;
  }
  card.append(el('h3', '', 'Review this restore'));
  const rows = el('dl', 'restore-plan');
  for (const [label, said] of list(plan.rows)) {
    rows.append(el('dt', '', label), el('dd', '', said));
  }
  card.append(rows, ...restorePasswordField(plan));
  const go = keyed(
    button('Restore into the new folder', () => restoreGo(plan), 'button'),
    'restore-go'
  );
  go.disabled = restoreWorking();
  card.append(go);
  return card;
}
function restorePasswordField(plan) {
  if (!plan.password) {
    return [];
  }
  RESTORE.password ??= keyed(inputOf('password', '', { autocomplete: 'off' }), 'restore-password');
  return [field('Backup password', RESTORE.password, 'NekoServer uses it for this restore only and does not save it.')];
}
/* The restore that was checked, by its id. The password leaves the page's box at once. */
function restoreGo(plan) {
  const password = plan.password ? RESTORE.password.value : '';
  if (plan.password && !password) {
    toast('Type the backup password first.');
    RESTORE.password.focus();
    return;
  }
  if (RESTORE.password) {
    RESTORE.password.value = '';
  }
  void restoreAsk('restore', { plan: plan.id, password });
}

/* ---- what happened ---- */
/* The restore at work, or how the last one ended: where the files are and what to do next. */
function restoreResult(answer) {
  const result = object(answer.result),
    outcome = RESTORE_OUTCOME[result.state];
  const box = el('div', 'callout media-outcome');
  box.setAttribute('role', 'status');
  if (answer.restoring) {
    marked(box, 'restore-result:working');
    box.append(cardHeading(RESTORE_WORKING.restore, badge('starting', 'Working')), ...mediaProgress(answer.progress));
    box.append(hint('You can close this page. The restore goes on, and this page shows how it ends.'));
    return [box];
  }
  if (!outcome) {
    return [];
  }
  marked(box, 'restore-result:' + result.state);
  box.append(cardHeading('Last restore', badge(...outcome)), hint(when(result.at)));
  box.append(longText('', text(result.message)), ...words(result.notes).map(note => longText('hint', note)));
  box.append(...restoreNext(result));
  return [box];
}
function restoreNext(result) {
  const steps = words(result.next),
    commands = words(result.commands),
    nodes = [];
  if (steps.length) {
    const listing = el('ul', 'media-next');
    listing.append(...steps.map(step => el('li', '', step)));
    nodes.push(el('h4', '', 'What to do next'), listing);
  }
  if (commands.length) {
    nodes.push(...copyBox(commands.join('\n')));
  }
  return nodes;
}
/* The folders of restores that did not finish: they hold only part of the files. */
function restoreUnfinished() {
  const folders = words(restoreFound().unfinished);
  if (!folders.length) {
    return [];
  }
  const box = marked(el('div', 'callout media-outcome'), 'restore-unfinished');
  const listing = el('ul', 'media-next');
  listing.append(...folders.map(folder => el('li', '', technical(folder))));
  box.append(
    cardHeading('A restore did not finish', badge('warning', 'Incomplete')),
    el(
      'p',
      '',
      'These folders hold only part of the files. Delete them, then restore again. If the recovery menu is restoring into one right now, wait until it has finished.'
    ),
    listing
  );
  return [box];
}
/* What this page does not restore, and where that is done. */
function restoreElsewhere() {
  return [
    hint(
      filled(
        'To restore music, Steam and Samba settings, a monthly snapshot or backup cards, start the recovery menu on the server with {command}. Use it too when this dashboard does not open.',
        { command: technical(RECOVER_COMMAND) }
      )
    ),
    ...(nestOn() ? [hint('To restore from a Family Nest, open the Family Nest page.')] : [])
  ];
}
function restoreForm() {
  const found = restoreFound(),
    kinds = list(found.kinds),
    nodes = words(found.notes).map(note => longText('hint', note));
  if (!kinds.length) {
    return [...nodes, empty(restoreWorking() ? RESTORE_WORKING.look : 'No backups are listed yet.')];
  }
  const f = RESTORE.form,
    kind = restoreKind();
  const what = kinds.map(k => [k.kind, text(k.words)]);
  nodes.push(restoreRadios('what', 'What do you want back?', what, f.what, value => ({ what: value })));
  if (kind) {
    nodes.push(...words(kind.notes).map(note => longText('hint', note)));
  }
  if (kind && list(kind.places).length) {
    nodes.push(...restoreBackupFields(kind), ...restorePartFields(kind), restoreCheckButton());
    const plan = restorePlan();
    nodes.push(...(plan ? [restorePlanCard(plan)] : []));
  }
  return nodes;
}
/* What is being done, or why the last request was not: under the form, where it was asked. */
function restoreSaid() {
  const said = marked(el('p', RESTORE.refused ? 'reason' : 'hint'), 'restore-said');
  said.setAttribute('role', 'status');
  const job = RESTORE.waiting?.job;
  said.textContent = RESTORE.refused || (restoreWorking() && job && RESTORE_WORKING[job]) || '';
  return said;
}
function restoreUnlock() {
  // The page may have been drawn, and the backups looked for, as soon as it was unlocked.
  unlockDialog(() => RESTORE.asked || void restoreOpen(), 'RESTORE', RESTORE_PIN);
}
function renderRestoreLocked() {
  forgetRestore();
  put('restore-now', []);
  if (state.controlError) {
    // Unlocking needs the control service too: no PIN asked for when it can't be reached.
    put('restore-form', [hint(codeLine(state.controlError))]);
    return;
  }
  if (state.control?.access?.pin_set === false) {
    put('restore-form', [
      hint(
        'Restoring needs a PIN, and this server has none yet. To choose one, run setup again in a terminal on the server.'
      )
    ]);
    return;
  }
  put('restore-form', [
    hint('Enter your PIN to restore files. It is needed on every device, including the server.'),
    keyed(button('Unlock restore', restoreUnlock, 'button small'), 'restore-unlock')
  ]);
}
function renderRestore() {
  if (!signedIn()) {
    renderRestoreLocked();
    return;
  }
  if (!RESTORE.asked) {
    void restoreOpen();
  }
  const answer = object(RESTORE.answer);
  put('restore-now', [...restoreResult(answer), ...restoreUnfinished()]);
  restoreFit(restoreKind());
  // The form is drawn again only when what it shows changes: typing in it is never undone.
  const { found, names, plan, working, restoring } = answer;
  const shown = [found, names, plan, working, restoring, RESTORE.form, RESTORE.refused, RESTORE.waiting];
  const key = JSON.stringify(shown);
  if (key === RESTORE.drawn) {
    return;
  }
  RESTORE.drawn = key;
  const refresh = keyed(
    button(RESTORE_REFRESH, () => void restoreAsk('look')),
    'restore-refresh'
  );
  refresh.disabled = restoreWorking();
  put('restore-form', [...(restoring ? [] : restoreForm()), restoreSaid(), refresh, ...restoreElsewhere()]);
}

/* ---------- media folders ---------- */
/* The Media folders page (DASHBOARD.md, "Media folders"): the folders of films, shows and
 * music the server plays, and where new downloads go. The page only asks: the control
 * service checks each change and has it made as root by media_locations.py, the code
 * setup uses for the same choice. Everything here needs the PIN. */
const MEDIA = {
  answer: null, // what /api/control/media-state said last: {working, result}
  asked: false, // a look was asked for since the page was opened
  refused: null, // the server's refusal of the last look (the app SSD away, say), or null
  timer: 0,
  browse: null, // the folders offered to pick from, as media-browse said them
  path: null, // the form's folder box and the list to pick from (made with the form)
  box: null,
  // how: 'in_place', 'copy', or 'made' (a new folder on the Extra drive `drive`, part C).
  // asked: the Extra drive whose "Use for films, shows or music" was pressed on the Drives
  // page, until the form has been drawn for it.
  // way: how a new folder on an Extra drive is used ('room', 'continue', 'replace', 'own').
  form: { kind: '', path: '', how: 'in_place', downloads: false, backup: true, drive: '', asked: '', way: '' },
  formKey: '',
  looks: 0, // how many looks have been sent and answered (a look asked for a drive just made)
  askedAt: 0, // `looks` when a drive's own button was pressed: the form waits for a look after it
  states: 0, // media-state asked for so far: only the newest answer is taken (mediaState)
  browsed: 0 // media-browse asked for so far: only the folder opened last is shown (mediaBrowse)
};
const MEDIA_POLL = 2000; // how often the page looks while a change is at work
const MEDIA_KIND = { movies: 'Films', tv: 'Shows', music: 'Music' };
const MEDIA_ROLE = { in_place: 'Used where it is', new_files: 'For new downloads only' };
const MEDIA_KEPT = 'Nothing in the folder is deleted, moved or changed.';
const MEDIA_LOOK = 'Refresh folders';
function mediaKinds(answer = MEDIA.answer) {
  return list(object(object(answer).result).kinds).filter(k => Object.hasOwn(MEDIA_KIND, k.kind));
}
/* What the last answer says, as the page shows it at the top: [badge state, title, words]. */
function mediaOutcome(answer) {
  const a = object(answer),
    r = object(a.result);
  if (a.working) {
    return ['starting', 'Working on it…', text(r.state) === 'working' ? text(r.message) : ''];
  }
  return firstOf(
    [
      [!a.result, null],
      [r.state === 'done', ['pass', 'Done', text(r.message)]],
      // Saved, but a step after it did not finish: What to do next names it (nothing is undone).
      [r.state === 'partial', ['warning', 'Partly done', text(r.message)]],
      // A refusal can come after a change that could only be partly put back (its message
      // says so), so the badge does not promise that nothing changed.
      [r.state === 'refused', ['warning', 'Not done', text(r.message)]],
      [r.state === 'failed', ['fail', 'Failed', text(r.message)]]
    ],
    null
  );
}
async function mediaState() {
  const asked = ++MEDIA.states;
  const answer = await postControl('media-state');
  if (asked !== MEDIA.states) {
    return answer; // a newer one was asked for meanwhile: its answer is the one shown
  }
  clearTimeout(MEDIA.timer);
  if (answer.ok) {
    const shown = mediaKinds();
    MEDIA.answer = answer;
    if (answer.working && !mediaKinds().length && shown.length) {
      // A change at work has no folders to say yet: the ones shown stay (a copy into
      // the library takes hours, and the page said "Looking at your folders…" for all
      // of them, with no folder shown).
      MEDIA.answer = { ...answer, result: { ...object(answer.result), kinds: shown } };
    }
    if (answer.working) {
      MEDIA.refused = null; // the look was refused only because this change is at work
      MEDIA.timer = setTimeout(() => void mediaState(), MEDIA_POLL);
    }
  } else if (answer.error === 'E43') {
    MEDIA.answer = null;
  } else if (object(MEDIA.answer).working) {
    // One look that did not get an answer (a network hiccup, the server busy) while a
    // change is at work: look again, or the page says "Working on it" for ever.
    MEDIA.timer = setTimeout(() => void mediaState(), MEDIA_POLL);
  }
  if (state.route === 'media') {
    withFocus(renderMedia);
  }
  return answer;
}
/* A change sent (or a look): refused at once with its words, else followed until it ends. */
async function mediaChange(body, starting) {
  const answer = await postControl('media-change', body);
  if (body.change === 'look') {
    MEDIA.looks += 1; // sent and answered: what the page shows next is from after it
  }
  if (body.change === 'look' && answer.error !== 'E43') {
    // Said on the page until a look goes through: otherwise a look refused (the app SSD
    // away) would leave the page saying "This server plays no films, shows or music", or
    // showing the last answer as if it were now. One refused because a change is at work
    // follows it.
    MEDIA.refused = answer.ok ? null : answer;
  }
  if (answer.ok) {
    if (starting) {
      toast(starting);
    }
    MEDIA.answer = { ...object(MEDIA.answer), working: true };
  } else if (answer.error === 'E43' && state.control?.access?.pin_set) {
    unlockDialog(() => void mediaChange(body, starting), 'MEDIA FOLDERS', MEDIA_PIN);
    return answer;
  } else if (body.change !== 'look' || answer.error !== 'E47') {
    toast(controlMessage(answer)); // a look while a change is at work just follows it
  }
  await mediaState();
  return answer;
}
const MEDIA_PIN =
  'Changing your media folders needs the server’s administrator rights, so NekoServer asks for your PIN on every device.';
function mediaLook() {
  MEDIA.asked = true;
  void mediaChange({ change: 'look' });
}
function mediaUnlock() {
  if (state.control?.access?.pin_set === false) {
    toast(
      'Your media folders need a PIN, and this server has none yet. To choose one, run setup again in a terminal on the server.'
    );
    return;
  }
  unlockDialog(mediaLook, 'MEDIA FOLDERS', MEDIA_PIN);
}
function mediaFolderRow(kind, f) {
  const row = el('div', 'row media-folder'),
    info = el('div');
  info.append(el('h3', '', technical(text(f.path))), el('p', '', text(MEDIA_ROLE[f.use], 'Your folder')));
  if (f.new_files) {
    info.append(el('p', 'media-target', 'New downloads go here'));
  }
  if (f.made) {
    info.append(
      el('p', '', filled('NekoServer made this folder on Extra drive {drive}', { drive: technical(f.made) }))
    );
  }
  if (f.when_full) {
    info.append(el('p', 'media-target', 'Extra room: new downloads go here once their current drive is full'));
  }
  if (f.backup_said) {
    info.append(el('p', '', filled('Backup: {said}', { said: text(f.backup_said) })));
  }
  if (!f.ready) {
    info.append(longText('reason', text(f.reason, 'This folder cannot be reached right now.')));
  }
  const actions = el('div', 'update-actions');
  if (kind.downloads && f.use === 'in_place' && !f.new_files) {
    actions.append(
      button('Send new downloads here', () =>
        mediaChange(
          // The folder shown goes too: a page left open must not change one added since in its slot.
          { change: 'target', kind: kind.kind, target: f.slot, path: f.path },
          filled('Checking that new {kind} can be saved in {path}…', { kind: kind.words, path: technical(f.path) })
        )
      )
    );
  }
  const away = button('Disconnect folder', () => confirmTakeAway(kind, f));
  away.setAttribute('aria-label', filled('Disconnect {path}', { path: technical(f.path) }));
  actions.append(away);
  info.append(actions);
  row.append(info, badge(f.ready ? 'pass' : 'warning', f.ready ? 'Ready' : 'Not ready'));
  return row;
}
/* Disconnecting only takes the folder out of the settings (media_locations.py remove):
 * its files stay on the drive, untouched. */
function confirmTakeAway(kind, f) {
  const named = { path: technical(f.path), kind: kind.words };
  confirmDialog(
    'MEDIA FOLDERS',
    filled('Disconnect {path}?', named),
    sentences(
      filled('Your apps stop showing the {kind} in this folder.', named),
      MEDIA_KEPT,
      'An app that has a file from it open keeps that file until the app restarts. This page tells you if a restart is needed.'
    ),
    'Disconnect folder',
    () =>
      void mediaChange(
        { change: 'remove', kind: kind.kind, slot: f.slot, path: f.path },
        filled('Disconnecting {path}…', named)
      )
  );
}
function mediaKindCard(kind) {
  const card = el('article', 'card media-kind'),
    rows = el('div', 'row-list');
  card.append(
    cardHeading(
      text(MEDIA_KIND[kind.kind]),
      badge('pass', counted(list(kind.folders).length + 1, { one: '{count} place', other: '{count} places' }))
    )
  );
  const library = el('div', 'row media-folder'),
    info = el('div');
  info.append(el('h3', '', 'NekoServer library'), el('p', '', technical(text(kind.library))));
  if (kind.target === 'library') {
    info.append(el('p', 'media-target', 'New downloads go here'));
  } else if (kind.downloads) {
    const back = button('Send new downloads here', () =>
      mediaChange(
        { change: 'target', kind: kind.kind, target: 'library' },
        filled('Sending new {kind} to the library from now on…', { kind: kind.words })
      )
    );
    back.setAttribute('aria-label', filled('Send new {kind} to the NekoServer library', { kind: kind.words }));
    const actions = el('div', 'update-actions');
    actions.append(back);
    info.append(actions);
  }
  library.append(info, badge('pass', 'Ready'));
  rows.append(library, ...list(kind.folders).map(f => mediaFolderRow(kind, f)));
  card.append(rows);
  for (const path of words(kind.copies)) {
    card.append(hint(filled('Waiting to be copied into the library: {path}', { path: technical(path) })));
  }
  if (!kind.downloads) {
    card.append(
      hint(
        filled('This server does not download new {kind}, so there is no download folder to choose.', {
          kind: kind.words
        })
      )
    );
  }
  return card;
}
function mediaOutcomeNodes(answer) {
  // A look that went well says nothing more than the folders below it, except how the
  // change before it ended when that was not well (a copy that failed overnight).
  const result = object(object(answer).result);
  const look = object(result.asked).change === 'look' && mediaOutcome(answer)?.[0] === 'pass';
  if (look) {
    answer = { result: result.last_change };
  }
  const said = mediaOutcome(answer);
  if (!said || (look && said[0] === 'pass')) {
    return [];
  }
  const [level, title, message] = said,
    r = object(object(answer).result),
    box = marked(
      el('div', 'callout media-outcome'),
      'media-outcome:' + (level === 'starting' ? 'working' : text(r.state))
    );
  box.setAttribute('role', 'status');
  box.append(
    cardHeading(level === 'starting' ? title : 'Last change', badge(level, level === 'starting' ? 'Working' : title))
  );
  if (message) {
    box.append(longText('', message));
  }
  if (level === 'starting') {
    box.append(...mediaProgress(object(answer).progress));
  }
  for (const note of words(r.notes)) {
    box.append(longText('hint', note));
  }
  const next = words(r.next);
  if (next.length && !object(answer).working) {
    box.append(el('h4', '', 'What to do next'));
    const steps = el('ul', 'media-next');
    for (const step of next) {
      steps.append(el('li', '', step));
    }
    box.append(steps);
  }
  return [box];
}
/* How far a copy into the library is, as the server's job writes it (media-state's
 * "progress"): the same on every browser and after a reload. [] when nothing is copied. */
function mediaProgress(p) {
  const done = numeric(p?.bytes_done) && numeric(p?.bytes_total) && numeric(p?.files_done) && numeric(p?.files_total);
  if (!done) {
    return [];
  }
  const bar = el('progress', 'media-progress');
  bar.max = Math.max(p.bytes_total, 1);
  bar.value = Math.min(p.bytes_done, bar.max);
  bar.setAttribute('aria-label', 'Copied so far');
  const said = counted(
    p.files_total,
    {
      one: '{done} of {count} file copied ({copied} of {size})',
      other: '{done} of {count} files copied ({copied} of {size})'
    },
    { done: p.files_done, copied: bytes(p.bytes_done), size: bytes(p.bytes_total) }
  );
  return [bar, el('p', 'media-progress-said', said)];
}
/* The Media folders page on a device that is not signed in: nothing of the folders. */
function renderMediaLocked() {
  MEDIA.answer = null;
  MEDIA.asked = false;
  MEDIA.refused = null;
  MEDIA.formKey = '';
  put('media-add', []);
  const pin = state.control?.access?.pin_set;
  if (state.controlError) {
    // Unlocking needs the control service too: no PIN asked for when it can't be reached.
    put('media-folders', [hint(codeLine(state.controlError))]);
    return;
  }
  put('media-folders', [
    hint(
      pin === false
        ? 'Your media folders need a PIN, and this server has none yet. To choose one, run setup again in a terminal on the server.'
        : 'Enter your PIN to view and change your media folders. It is needed on every device, including the server.'
    ),
    pin === false ? el('span') : keyed(button('Unlock media folders', mediaUnlock, 'button small'), 'media-unlock')
  ]);
}
function renderMedia() {
  if (!signedIn()) {
    renderMediaLocked();
    return;
  }
  if (!MEDIA.asked) {
    mediaLook();
  }
  const kinds = mediaKinds();
  const nodes = mediaOutcomeNodes(MEDIA.answer);
  const refused = MEDIA.answer?.working ? null : MEDIA.refused;
  if (refused) {
    const box = marked(el('div', 'callout media-outcome'), 'media-not-looked');
    box.setAttribute('role', 'status');
    box.append(
      cardHeading('NekoServer can’t check your folders right now', badge('warning', 'Not checked')),
      longText('', controlMessage(refused))
    );
    if (kinds.length) {
      box.append(longText('hint', 'What you see below is from the last check, and may have changed since.'));
    }
    nodes.unshift(box);
  }
  if (!kinds.length) {
    nodes.push(
      empty(
        firstOf(
          [
            [
              refused,
              filled('Your folders appear here once the server can check them. Then select {button}.', {
                button: MEDIA_LOOK
              })
            ],
            [MEDIA.answer?.working || !MEDIA.answer, 'Checking your folders…']
          ],
          'This server does not play films, shows or music.'
        )
      )
    );
  } else {
    const grid = el('div', 'card-grid auto media-kinds');
    grid.append(...kinds.map(mediaKindCard));
    nodes.push(grid);
  }
  nodes.push(button(MEDIA_LOOK, mediaLook, 'button small secondary'));
  put('media-folders', nodes);
  // The form is drawn again only when what it offers changes: typing in it is never undone.
  // (And again when the look a drive's own button asked for has ended.)
  const key = JSON.stringify([
    kinds.map(k => [k.kind, k.downloads, k.room, list(k.drives).map(d => d.drive)]),
    MEDIA.form.asked && mediaLookedSince()
  ]);
  if (kinds.length && key !== MEDIA.formKey) {
    MEDIA.formKey = key;
    withFocus(() => put('media-add', [mediaForm(kinds)]));
  }
}
/* A small (i) after a choice: what the choice means, in a box that floats beside it. It
 * opens when the (i) is pressed (and stays until it is pressed again, Escape, or a press
 * anywhere else), and by itself when the pointer has rested on the (i) for three seconds
 * (and closes when it leaves). One box at a time. For the keyboard the (i) is a button,
 * and the box is what it describes. */
const INFO_HOVER = 3000;
let infoOpen = null; // the box shown now: {close}
function infoTip(label, words) {
  const wrap = el('span', 'info-tip'),
    press = el('button', 'info-button', 'i'),
    box = el('span', 'info-pop', words);
  let pinned = false,
    timer = 0;
  box.id = 'info-' + Math.random().toString(36).slice(2, 10);
  box.setAttribute('role', 'tooltip');
  box.hidden = true;
  Object.assign(press, { type: 'button' });
  press.setAttribute('aria-label', filled('What “{choice}” means', { choice: label }));
  press.setAttribute('aria-describedby', box.id);
  press.setAttribute('aria-expanded', 'false');
  const close = () => {
    clearTimeout(timer);
    pinned = false;
    box.hidden = true;
    press.setAttribute('aria-expanded', 'false');
    if (infoOpen?.close === close) {
      infoOpen = null;
    }
  };
  const open = pin => {
    if (infoOpen && infoOpen.close !== close) {
      infoOpen.close();
    }
    pinned = pin;
    box.hidden = false;
    press.setAttribute('aria-expanded', 'true');
    infoOpen = { close };
  };
  press.addEventListener('click', e => {
    e.preventDefault();
    e.stopPropagation(); // a press on the (i) is not a press on the choice beside it
    clearTimeout(timer);
    if (box.hidden || !pinned) {
      open(true);
    } else {
      close();
    }
  });
  wrap.addEventListener('mouseenter', () => {
    clearTimeout(timer);
    if (box.hidden) {
      timer = setTimeout(() => open(false), INFO_HOVER);
    }
  });
  wrap.addEventListener('mouseleave', () => {
    clearTimeout(timer);
    if (!pinned) {
      close();
    }
  });
  press.addEventListener('keydown', e => {
    if (e.key === 'Escape' && !box.hidden) {
      e.stopPropagation();
      close();
    }
  });
  wrap.append(press, box);
  return wrap;
}
document.addEventListener('click', e => {
  if (infoOpen && !e.target.closest?.('.info-tip')) {
    infoOpen.close();
  }
});
/* The three ways to use a new drive for a kind, and a fourth where this server
 * downloads none of that kind. [value, the choice, what it means]. `all`: what is moved by
 * "Replace the old drive" (films and shows are kept together, so both go). */
function mediaWays(kind) {
  const said = MEDIA_WAYS[kind.kind] || MEDIA_WAYS.movies;
  const replace = ['replace', 'Replace the old drive', said.replace];
  if (!kind.downloads) {
    return [['own', said.ownLabel, said.own], replace];
  }
  return [['room', 'Add as extra room', said.room], ['continue', 'Continue on this drive', said.continue], replace];
}
/* What each way means, a whole sentence for each kind: music is said as one thing, films
 * and shows as many. "Replace the old drive" moves films and shows together (they share a
 * drive), so both say so. */
const MEDIA_WAYS = {
  movies: {
    ownLabel: 'Keep your own films there',
    own: 'NekoServer makes a folder for your films on this drive, and the apps play what you put in it. This server does not download new films, so nothing new appears there unless you add it.',
    room: 'New films keep going to their current drive until it is nearly full (less than 10 GB free). From then on, they go to this drive automatically. Nothing is moved: what you have stays where it is and keeps playing.',
    continue:
      'New films are saved on this drive from now on. Everything you already have stays on the old drive and keeps playing. Nothing is copied or moved.',
    replace:
      'All your films and shows are copied to this drive, and from then on the apps use them there. The apps pause for the last step and then start again. The old copy stays on the old drive until you delete it on the Drives page.'
  },
  tv: {
    ownLabel: 'Keep your own shows there',
    own: 'NekoServer makes a folder for your shows on this drive, and the apps play what you put in it. This server does not download new shows, so nothing new appears there unless you add it.',
    room: 'New shows keep going to their current drive until it is nearly full (less than 10 GB free). From then on, they go to this drive automatically. Nothing is moved: what you have stays where it is and keeps playing.',
    continue:
      'New shows are saved on this drive from now on. Everything you already have stays on the old drive and keeps playing. Nothing is copied or moved.',
    replace:
      'All your films and shows are copied to this drive, and from then on the apps use them there. The apps pause for the last step and then start again. The old copy stays on the old drive until you delete it on the Drives page.'
  },
  music: {
    ownLabel: 'Keep your own music there',
    own: 'NekoServer makes a folder for your music on this drive, and the apps play what you put in it. This server does not download new music, so nothing new appears there unless you add it.',
    room: 'New music keeps going to its current drive until it is nearly full (less than 10 GB free). From then on, it goes to this drive automatically. Nothing is moved: what you have stays where it is and keeps playing.',
    continue:
      'New music is saved on this drive from now on. Everything you already have stays on the old drive and keeps playing. Nothing is copied or moved.',
    replace:
      'All your music is copied to this drive, and from then on the apps use it there. The apps pause for the last step and then start again. The old copy stays on the old drive until you delete it on the Drives page.'
  }
};
/* "Replace the old drive": the Drives page's own move of that kind onto the drive, asked
 * for from here. A drive it cannot go to (no room, the backups beside it) is said in the
 * server's words, as "Move to…" says it. */
function mediaReplace(kind, drive) {
  const moved = kind.kind === 'music' ? 'music' : 'movies';
  const k = list(state.status?.data_kinds).find(x => x.kind === moved);
  const t = list(k?.targets).find(x => x.to === drive);
  if (!k || !t) {
    toast('That drive cannot take them right now. The Drives page says why, under Move to….');
    location.hash = '#drives';
    return;
  }
  if (!t.ok) {
    toast(text(t.why_not, 'That drive cannot take them right now.'));
    return;
  }
  if (besideTick(t)) {
    besideDialog(k, t);
    return;
  }
  const words = text(k.words, 'files').toLowerCase(); // the Drives page's moveWords takes them so
  const said = REPLACE_WORDS[moved],
    named = { drive: asGiven(text(t.words, drive)), place: text(k.place_words, 'old drive') };
  confirmDialog(
    'REPLACE THE OLD DRIVE',
    filled(said.title, named),
    sentences(
      moveWords(words, storageJob().result),
      filled('The old copy on the {place} stays there until you delete it.', named)
    ),
    'Move everything',
    () => {
      void drivesChange('data-move', { kind: k.kind, to: t.to }, said.moving);
      location.hash = '#drives'; // where the move is followed
    }
  );
}
const REPLACE_WORDS = {
  movies: { title: 'Move all your films and shows to the {drive}?', moving: 'Moving your films and shows…' },
  music: { title: 'Move all your music to the {drive}?', moving: 'Moving your music…' }
};
function mediaRadio(name, value, label, checked, onChange) {
  const wrap = el('label', 'media-choice'),
    input = el('input');
  Object.assign(input, { type: 'radio', name, value, checked });
  input.addEventListener('change', onChange);
  wrap.append(input, el('span', '', label));
  wrap.radio = input; // the choice itself, for a form that sets it again
  return wrap;
}
/* The form opened from a drive's own "Use for films, shows or music" (the Drives page) is
 * about that drive: the first kind it can still take a folder of is chosen, so the form never
 * picks another drive without a word.
 * Returns what to say when that drive can take nothing more (said under the form).
 * `fresh`: the folders were looked at since the button was pressed. A drive made a minute
 * ago is in no earlier look, so the form would open without it: until a look has ended
 * the form waits, and what was asked for is kept. */
function mediaAskedDrive(kinds, f, fresh = true) {
  const drive = f.asked;
  if (!drive) {
    return '';
  }
  const offers = k => list(k.drives).some(d => d.drive === drive);
  const kind = kinds.find(k => k.kind === f.kind && offers(k)) || kinds.find(offers);
  if (kind) {
    Object.assign(f, { kind: kind.kind, how: 'made', drive, asked: '' });
    return '';
  }
  if (!fresh) {
    return 'Looking at what that drive can be used for…';
  }
  Object.assign(f, { how: 'in_place', asked: '' });
  return 'That drive cannot take a new folder for films, shows or music right now. Either it has one of each already, or it is not connected. Its folders are in the lists above.';
}
/* Whether the folders were looked at since a drive's own button was pressed. */
function mediaLookedSince() {
  return MEDIA.looks > MEDIA.askedAt && !object(MEDIA.answer).working;
}
function mediaForm(kinds) {
  const f = MEDIA.form;
  if (!kinds.some(k => k.kind === f.kind)) {
    f.kind = kinds[0].kind;
  }
  const askedSaid = mediaAskedDrive(kinds, f, mediaLookedSince());
  const form = marked(el('form', 'card media-form'), 'media-add-form');
  form.append(el('h3', '', 'Add a folder'));
  const kindField = el('label', 'field', 'What is in it'),
    kindSelect = el('select');
  kindSelect.id = 'media-kind';
  for (const k of kinds) {
    const option = el('option', '', text(MEDIA_KIND[k.kind]));
    option.value = k.kind;
    kindSelect.append(option);
  }
  kindSelect.value = f.kind;
  kindField.append(kindSelect);
  const pathField = el('label', 'field', 'The folder’s path on this server'),
    path = el('input');
  Object.assign(path, { type: 'text', id: 'media-path', value: f.path, autocomplete: 'off', spellcheck: false });
  path.placeholder = '/mnt/nas/films';
  path.addEventListener('input', () => {
    f.path = path.value;
  });
  pathField.append(path);
  const pick = keyed(
    button('Pick a folder', () => void mediaBrowse('')),
    'media-pick'
  );
  pick.id = 'media-pick';
  // A new folder on an Extra drive (part C): the drives the server offers for the kind.
  const driveField = el('label', 'field', 'The Extra drive'),
    driveSelect = el('select');
  driveSelect.id = 'media-drive';
  driveSelect.addEventListener('change', () => {
    f.drive = driveSelect.value;
    fit();
  });
  driveField.append(driveSelect);
  const browse = el('div', 'media-browse');
  MEDIA.path = path;
  MEDIA.box = browse;
  const how = el('fieldset', 'media-how');
  how.append(el('legend', '', 'How'));
  const downloadsBox = el('input'),
    downloadsField = el('label', 'media-choice');
  Object.assign(downloadsBox, { type: 'checkbox', id: 'media-downloads', checked: f.downloads });
  downloadsField.append(downloadsBox, el('span', '', 'New downloads go there'));
  const note = el('p', 'hint');
  const backup = mediaBackupField(kinds.find(k => k.backup_question)?.backup_question);
  // How a new folder on an Extra drive is used (mediaWays): one of them, each with its (i).
  const ways = el('fieldset', 'media-how media-ways');
  ways.id = 'media-ways';
  const drawWays = kind => {
    const offered = mediaWays(kind);
    if (!offered.some(w => w[0] === f.way)) {
      f.way = offered[0][0] === 'own' ? 'own' : 'continue';
    }
    ways.replaceChildren(
      el('legend', '', 'How should this drive be used?'),
      ...offered.map(([value, label, means]) => {
        const row = el('div', 'media-way');
        const choice = mediaRadio('media-way', value, label, f.way === value, () => {
          f.way = value;
          fit();
        });
        choice.radio.id = 'media-way-' + value;
        row.append(choice, infoTip(label, means));
        return row;
      })
    );
  };
  const fit = () => {
    const kind = kinds.find(k => k.kind === f.kind) || kinds[0];
    const drives = list(kind.drives);
    if (f.how === 'made' && !drives.length) {
      f.how = 'in_place';
    }
    const made = f.how === 'made';
    if (made && !drives.some(d => d.drive === f.drive)) {
      f.drive = drives[0].drive;
    }
    madeChoice.hidden = !drives.length;
    for (const [value, input] of choices) {
      input.checked = value === f.how;
    }
    driveSelect.replaceChildren(
      ...drives.map(d => {
        const option = el('option', '', text(d.words, d.drive));
        option.value = d.drive;
        return option;
      })
    );
    driveSelect.value = f.drive;
    driveField.hidden = !made;
    for (const node of [pathField, pick, browse]) {
      node.hidden = made;
    }
    // A folder made on a drive is used one of three ways; a folder of the person's is
    // asked the one question it always was.
    ways.hidden = !made;
    downloadsField.hidden = made;
    if (made) {
      drawWays(kind);
    }
    const replacing = made && f.way === 'replace';
    go.textContent = firstOf(
      [
        [replacing, 'Move everything here'],
        [made, 'Make the folder']
      ],
      'Connect folder'
    );
    const copying = f.how === 'copy';
    // Setup's "Back this up too?": music used where it is (the server asks it only of a
    // NAS's, and of a folder it makes on an Extra drive).
    // Not asked for "Replace the old drive": that is a move, and the backups go on as they are.
    backup.hidden = !(kind.backup_question && !copying && !replacing);
    backup.said?.(made);
    downloadsBox.disabled = copying || !kind.downloads;
    if (downloadsBox.disabled) {
      downloadsBox.checked = f.downloads = false;
    }
    const where = drives.find(d => d.drive === f.drive);
    note.textContent = firstOf(
      [
        [copying, 'NekoServer copies its files into the NekoServer library. Your folder stays as it is.'],
        [!kind.downloads && !made, filled('This server does not download new {kind}.', { kind: kind.words })],
        // The server's words (shared.json media_folders.full), as setup says them.
        [!kind.room, text(kind.full)],
        [replacing, 'Nothing changes until you have seen what moves and selected Move everything.'],
        [
          made,
          where?.path
            ? filled('NekoServer makes {path} for the apps. Nothing else on the drive changes.', {
                path: technical(where.path)
              })
            : 'NekoServer makes a folder for the apps. Nothing else on the drive changes.'
        ]
      ],
      'Nothing in the folder is copied, moved or changed. The apps read it where it is.'
    );
  };
  const choices = [
    ['in_place', 'Use it where it is'],
    ['copy', 'Copy its files into the library'],
    ['made', 'A new folder on an Extra drive']
  ].map(([value, label]) => {
    const choice = mediaRadio('media-how', value, label, f.how === value, () => {
      f.how = value;
      fit();
    });
    choice.radio.id = 'media-how-' + value;
    return [value, choice.radio, choice];
  });
  const madeChoice = choices[2][2];
  how.append(...choices.map(c => c[2]), downloadsField, note);
  choices.forEach(c => c.pop());
  kindSelect.addEventListener('change', () => {
    f.kind = kindSelect.value;
    fit();
  });
  downloadsBox.addEventListener('change', () => {
    f.downloads = downloadsBox.checked;
  });
  const go = el('button', 'button', 'Connect folder');
  go.type = 'submit';
  fit();
  if (askedSaid) {
    note.textContent = askedSaid;
  }
  form.addEventListener('submit', e => {
    e.preventDefault();
    if (f.how === 'made') {
      const kind = kinds.find(k => k.kind === f.kind) || kinds[0];
      const where = list(kind.drives).find(d => d.drive === f.drive);
      if (f.way === 'replace') {
        mediaReplace(kind, f.drive);
        return;
      }
      const body = { change: 'make', kind: f.kind, drive: f.drive, downloads: f.way === 'continue' };
      if (f.way === 'room') {
        body.when_full = true; // new downloads go there once the drive they go to now is full
      }
      if (!backup.hidden) {
        body.backup = f.backup;
      }
      void mediaChange(
        body,
        filled('Making a folder for your {kind} on {drive}…', {
          kind: kind.words,
          drive: asGiven(text(where?.words, f.drive))
        })
      );
      return;
    }
    if (!f.path.trim()) {
      toast('Type the folder’s path first, or pick a folder.');
      path.focus();
      return;
    }
    // A folder that is copied is not connected: new downloads can't go there.
    const downloads = f.how === 'in_place' && !downloadsBox.disabled && f.downloads;
    // A path typed with a slash at its end (as a terminal completes it) names the same
    // folder: it was refused as "Type the folder as a full path, starting with /".
    const typed = withoutEndSlashes(f.path.trim());
    const body = { change: 'add', kind: f.kind, path: typed, how: f.how, downloads };
    if (!backup.hidden) {
      body.backup = f.backup;
    }
    void mediaChange(body, filled('Checking {path} as the apps would see it…', { path: technical(body.path) }));
  });
  form.append(kindField, pathField, pick, browse, driveField, how, ways, backup, go);
  return form;
}
// The characters JavaScript's "." does not match: \n, \r, the line and the paragraph separator.
const LINE_BREAKS = new Set(['\n', '\r', '\u2028', '\u2029']);
/* A path without the slashes at its end (as a terminal completes it), keeping the
 * character before them: "/" stays "/". Exactly what replace(/(.)\/+$/, '$1') did, a
 * line break before the slashes included, without its backtracking. */
function withoutEndSlashes(path) {
  let start = path.length;
  while (start > 0 && path[start - 1] === '/') {
    start--;
  }
  const kept = start === 0 || LINE_BREAKS.has(path[start - 1]) ? start + 1 : start;
  return path.slice(0, Math.min(kept, path.length));
}
/* The place the music backup question names in the words of a server of 2.0.0-rc.13 or
 * earlier, which sends no hint_made, and the words the form puts in its place for a new
 * folder. Kept as they were for that older server. */
const OLD_SHARE_PLACE = 'on the network share';
const OLD_MADE_PLACE = 'in the new folder';
/* The music backup question's words for a folder made on an Extra drive: the server's
 * hint_made, else its words for a share with the share's place replaced. */
function madeFolderHint(asked) {
  return text(asked.hint_made) || text(asked.hint).replace(OLD_SHARE_PLACE, OLD_MADE_PLACE);
}
/* The music backup question, in setup's own words (the server sends them: existing_page
 * backup_question). The answer counts only for a folder on a NAS, as in setup. */
function mediaBackupField(asked) {
  const box = el('fieldset', 'media-how');
  box.id = 'media-backup';
  if (!asked) {
    box.hidden = true;
    return box;
  }
  // The question's words name a network share (setup asks it of a NAS only); for a folder
  // made on an Extra drive the form says that folder instead (box.said).
  const said = el('p', 'hint', text(asked.hint));
  box.said = made => {
    said.textContent = made ? madeFolderHint(asked) : text(asked.hint);
  };
  box.append(el('legend', '', text(asked.title)), said);
  for (const choice of list(asked.choices)) {
    box.append(
      mediaRadio('media-backup', String(choice.backup), text(choice.label), MEDIA.form.backup === choice.backup, () => {
        MEDIA.form.backup = choice.backup;
      })
    );
  }
  box.append(
    el(
      'p',
      'hint',
      'NekoServer asks this only for music on a NAS, or in a new folder on an Extra drive. It does not back up other folders on your server’s drives.'
    )
  );
  return box;
}
/* The top of the folder list: where it is, with "Use <folder>" and "Up" (or, at the top,
 * what the list shows). */
function browseTop(answer, here, box) {
  if (!here) {
    return [el('p', 'hint', 'Drives and shared folders connected to this server:')];
  }
  const top = el('div', 'update-actions');
  const use = button(filled('Use {path}', { path: technical(here) }), () => {
    MEDIA.form.path = here;
    MEDIA.path.value = here;
    box.replaceChildren();
    MEDIA.path.focus();
  });
  use.id = 'media-use';
  top.append(
    use,
    keyed(
      button(answer.parent ? 'Up' : 'Back to the drives', () => void mediaBrowse(text(answer.parent))),
      'media-browse-up'
    )
  );
  return [el('p', 'hint', filled('In {path}:', { path: technical(here) })), top];
}
/* The mark before a folder's name: a shared folder (⇄), a drive (▣), or none. */
function folderMark(f) {
  if (f.share) {
    return '⇄ ';
  }
  return f.mount ? '▣ ' : '';
}
/* The folders in the list, each a button that opens it; or why there is none. */
function browseFolders(answer, here) {
  const folders = list(answer.folders);
  if (!folders.length) {
    return hint(
      firstOf(
        [
          // Only part of a very big folder is read: its folders may be in the rest.
          [here && answer.more, 'No folders among the first names NekoServer looked at.'],
          [here, 'No folders in it.']
        ],
        'No drive or shared folder is connected under /mnt, /media or /srv.'
      )
    );
  }
  const listing = el('ul', 'media-list');
  for (const f of folders) {
    const item = el('li'),
      open = button(folderMark(f) + text(f.name), () => void mediaBrowse(text(f.path)));
    open.setAttribute('aria-label', filled('Open {path}', { path: technical(text(f.path)) }));
    item.append(open);
    listing.append(item);
  }
  return listing;
}
/* The folders to pick from: the server lists them (the page never reads the disk). */
async function mediaBrowse(path) {
  const asked = ++MEDIA.browsed;
  const answer = await postControl('media-browse', path ? { path } : {});
  if (asked !== MEDIA.browsed) {
    return; // another folder was opened meanwhile: that one is shown
  }
  if (!answer.ok) {
    toast(controlMessage(answer));
    return;
  }
  MEDIA.browse = answer;
  const box = MEDIA.box;
  if (!box?.isConnected) {
    return;
  }
  const here = text(answer.path);
  const nodes = [...browseTop(answer, here, box), browseFolders(answer, here)];
  if (answer.more) {
    nodes.push(hint('There are more folders than shown. Type the rest of the path in the box.'));
  }
  box.replaceChildren(...nodes);
  (box.querySelector('#media-use') || box.querySelector('button'))?.focus();
}

/* ---------- drives ---------- */
/* The Drives page (DASHBOARD.md, "Drives"): every disk and what it is, where each kind of
 * data is kept, and the changes to them: use a disk, stop using one, move a kind of data,
 * its old copy (move back, delete) and a mirror's replacement drive. The page only asks:
 * the control service checks each request and the server's own tool does it as root, with
 * a journal, so a power cut is finished or undone at the next start. Every change needs
 * the PIN; erasing a disk and deleting an old copy ask for it again, with the words the
 * server gives typed to confirm. */
const DRIVES = {
  answer: null, // storage-state's last answer: {looked_at, look, storage_job}
  asked: 0, // when storage-state was last asked (ms), 0: not since the page was opened
  looking: 0, // when a look was asked for (ms), 0: none at work
  lookedBefore: null, // look.json's time before that look
  lookTried: false, // the first look was asked for since the page was opened
  lookedFor: '', // the reason the page last asked for a look by itself (drivesLookStale)
  refused: null, // the server's refusal of the last look, or null
  timer: 0,
  states: 0 // storage-state asked for so far: only the newest answer is taken (drivesState)
};
const DRIVES_POLL = 2000; // how often the page looks while a change is at work
const DRIVES_AGAIN = 60000; // and otherwise, while the page is open
const DRIVES_PIN =
  'Changing your drives needs the server’s administrator rights, so NekoServer asks for your PIN on every device.';
// Photos and Nextcloud files have one place each (the plan's part C): moved, never split.
const ONE_PLACE = {
  photos:
    'Your photos are always stored together on one drive. To give them more room, use Move to… to put them all on a bigger drive.',
  cloud:
    'Your Nextcloud files are always stored together on one drive. To give them more room, use Move to… to put them all on a bigger drive.'
};
/* The words a person types to confirm, compared exactly as the server compares them
 * (storage_jobs.py same_words): a run of these spaces counts as one and none at the ends, and
 * only A to Z have a case (JavaScript's and Python's lower case differ for other letters). */
function confirmMatches(typed, wanted) {
  const flat = v =>
    String(v ?? '')
      .replace(/[ \t\n\r\f\v\u00a0]+/g, ' ')
      .replace(/^ | $/g, '')
      .replace(/[A-Z]/g, letter => letter.toLowerCase());
  return !!flat(wanted) && flat(typed) === flat(wanted);
}
function driveLook() {
  return object(object(DRIVES.answer).look);
}
/* The running job and the last one's end: storage-state's answer, else /api/status's. */
function storageJob() {
  return object(object(DRIVES.answer).storage_job || state.status?.storage_job);
}
function jobWorking() {
  const job = storageJob();
  return job.working === true || job.unfinished === true;
}
/* The words that name a power cut in a result written before the result said power_cut_said
 * (NekoServer 2.0.0-rc.13 and earlier). Frozen: only those results are read by them. */
const OLD_POWER_CUT_WORDS = 'The power went off';
/* Whether a job's result names the power cut in its own words: its power_cut_said, or an older
 * result's words. */
function powerCutSaid(r) {
  return typeof r.power_cut_said === 'boolean' ? r.power_cut_said : text(r.message).includes(OLD_POWER_CUT_WORDS);
}
/* What a result says when the job was cut off and its own words do not say so (power_cut_said):
 * the cause is not known, so never "the power went off". */
const DRIVE_CUT_OFF = ' It stopped half way, perhaps because your server restarted.';
/* Whether the server is finishing a change that stopped half way, by itself after a start: its
 * result then says so (storage_jobs.py FINISHING). Retry would only be refused meanwhile. */
function finishingChange(job) {
  const j = object(job),
    r = object(j.result);
  return j.unfinished === true && j.working !== true && r.state === 'working' && text(r.message) !== '';
}
/* What the last job's end says, as the page shows it: [badge state, title, words] or null. */
function driveOutcome(job) {
  const j = object(job),
    r = object(j.result);
  if (j.working) {
    return ['starting', 'Working on it…', text(j.step_words)];
  }
  if (finishingChange(j)) {
    return ['starting', 'Finishing now', text(r.message)];
  }
  if (j.unfinished && r.state === 'failed') {
    return ['fail', 'Stopped half way', text(r.message)];
  }
  if (j.unfinished) {
    return [
      'warning',
      'Stopped half way',
      text(
        r.message,
        'A change to your drives stopped half way. NekoServer finishes it, or undoes it, when your server next starts. You can also press Retry now.'
      )
    ];
  }
  // Said once: the job's own words say it was cut off for most ends, so it is added only
  // when they do not.
  const cut = r.power_cut === true && !powerCutSaid(r) ? DRIVE_CUT_OFF : '';
  return firstOf(
    [
      [!j.result, null],
      [r.state === 'done', ['pass', 'Done', text(r.message)]],
      [r.state === 'problem', ['warning', 'Done, with a problem', text(r.message)]],
      [r.state === 'resumed', ['pass', 'Finished after stopping half way', text(r.message) + cut]],
      [r.state === 'undone', ['warning', 'Undone', text(r.message) + cut]],
      [r.state === 'failed', ['fail', 'Failed', text(r.message)]],
      // Its result file is damaged or too big (storage.rs): the server's words say where it is.
      [r.state === 'unreadable', ['warning', 'Result unknown', text(r.message)]],
      // A run that ended without saying how: never "working" for ever, and nothing promised.
      [
        r.state === 'working',
        [
          'warning',
          'Result unknown',
          'The change ended without saying how. Press Scan for drives to see your drives as they are now.'
        ]
      ]
    ],
    null
  );
}
/* The Drives page's answer taken: a look that ended is over, and a first or a stale look is asked for. */
function drivesAnswered(answer) {
  DRIVES.answer = answer;
  DRIVES.refused = null;
  const working = object(answer.storage_job).working === true;
  // A look ends when look.json is newer than before it was asked (or after a minute).
  const lookEnded = answer.looked_at !== DRIVES.lookedBefore || Date.now() - DRIVES.looking > 60000;
  if (DRIVES.looking && !working && lookEnded) {
    DRIVES.looking = 0;
  }
  if (answer.looked_at === null && !DRIVES.looking && !DRIVES.lookTried && !working) {
    void drivesLookNow(); // never looked at: the page asks for the first look itself
  }
  const stale = working || DRIVES.looking ? '' : drivesLookStale(answer);
  if (stale && stale !== DRIVES.lookedFor) {
    DRIVES.lookedFor = stale; // once for each reason, so a look that changes nothing is not asked for again
    void drivesLookNow();
  }
}
async function drivesState() {
  DRIVES.asked = Date.now();
  const asked = ++DRIVES.states;
  const answer = await postControl('storage-state');
  if (asked !== DRIVES.states) {
    return answer; // a newer one was asked for meanwhile: its answer is the one shown
  }
  clearTimeout(DRIVES.timer);
  if (answer.ok) {
    drivesAnswered(answer);
  } else if (answer.error === 'E43') {
    DRIVES.answer = null;
  } else if (!DRIVES.answer) {
    DRIVES.refused = answer; // said on the page, never "Asking the server…" for ever
  }
  if (DRIVES.looking || jobWorking()) {
    DRIVES.timer = setTimeout(() => void drivesState(), DRIVES_POLL);
  }
  const draw = { drives: renderDrives, broken: renderBroken }[state.route];
  if (draw) {
    withFocus(draw);
  }
  return answer;
}
/* What on_it said of a blank disk in a look written before the look said `blank` (NekoServer
 * 2.0.0-rc.13 and earlier). Frozen: only those looks are read by it. */
const OLD_BLANK_WORDS = 'Nothing: the disk is blank.';
/* Whether the look's row shows its disk as blank: its `blank`, or an older look's words. */
function lookedBlank(row) {
  return typeof row.blank === 'boolean' ? row.blank : text(row.on_it) === OLD_BLANK_WORDS;
}
/* Why the last look can no longer be trusted, or ''. An old look can offer a drive as it
 * was then ("Use this drive", nothing erased) though it has changed since, and the server
 * would refuse the press. The page asks for a look itself when the disks it shows are not the
 * ones looked at (one plugged in, taken out, or of another size), and when the look was
 * made before the server last started. The words are the reason, asked for once each. */
function drivesLookStale(answer) {
  if (typeof answer.looked_at !== 'number') {
    return '';
  }
  // The disks in one line: the same disks give the same line, in whatever order.
  const disksLine = disks =>
    list(disks)
      .map(disk => [text(disk.by_id), text(disk.serial), Number(disk.size_bytes) || 0].join('|'))
      .sort((a, b) => a.localeCompare(b))
      .join(',');
  const connected = list(state.status?.disks);
  const connectedLine = disksLine(connected);
  if (connected.length && connectedLine !== disksLine(object(answer.look).disks)) {
    return 'disks:' + connectedLine;
  }
  // The same disk with other contents than the look found: emptied or formatted on another
  // PC and plugged back in. The page must not offer it as it was.
  const looked = list(object(answer.look).disks);
  const changed = connected.filter(disk => {
    const row = object(looked.find(found => found.by_id === disk.by_id));
    const blankNow = !text(disk.fstype),
      blankThen = lookedBlank(row);
    return (blankNow && !!row.fs) || (!blankNow && blankThen);
  });
  if (changed.length) {
    return 'contents:' + changed.map(disk => text(disk.by_id) + '=' + text(disk.fstype)).join(',');
  }
  const serverStarted = Number(state.status?.generated_at) - Number(object(state.status?.metrics).uptime_seconds);
  return answer.looked_at < serverStarted ? 'start:' + answer.looked_at : '';
}
async function drivesLookNow() {
  DRIVES.lookTried = true;
  DRIVES.lookedBefore = DRIVES.answer ? DRIVES.answer.looked_at : null;
  DRIVES.looking = Date.now();
  const answer = await postControl('storage-look');
  DRIVES.refused = answer.ok || answer.error === 'E47' ? null : answer; // busy: the page follows the job at work
  if (!answer.ok) {
    DRIVES.looking = 0;
  }
  await drivesState();
}
/* A change sent: refused at once with its words, else followed until it ends. */
async function drivesChange(op, body, starting) {
  const answer = await postControl(op, body);
  if (answer.ok) {
    toast(starting);
  } else if (answer.error === 'E43' && state.control?.access?.pin_set) {
    unlockDialog(() => void drivesChange(op, body, starting), 'DRIVES', DRIVES_PIN);
    return answer;
  } else {
    toast(controlMessage(answer));
  }
  await drivesState();
  return answer;
}
function drivesUnlock() {
  if (state.control?.access?.pin_set === false) {
    toast(
      'Changing your drives needs a PIN, and this server has none yet. To choose one, run setup again in a terminal on the server.'
    );
    return;
  }
  unlockDialog(() => void drivesState(), 'DRIVES', DRIVES_PIN);
}
const TRANSPORTS = { nvme: 'NVMe', sata: 'SATA', usb: 'USB', scsi: 'SCSI', iscsi: 'iSCSI' };
/* "WD Red · 4 TB · SATA HDD": what a disk is, in a line. */
function diskLine(d) {
  const how = firstOf(
    [
      [d.rotational === true, 'HDD'],
      [d.rotational === false, 'SSD']
    ],
    ''
  );
  const transport = text(TRANSPORTS[d.transport], text(d.transport).toUpperCase());
  return joined([text(d.model, 'Disk'), bytes(d.size_bytes), joined([transport, how]).replace(' · ', ' ')]);
}
/* The erase confirm, the same for a new drive (A) and a mirror's replacement (D): exactly
 * the model, serial, size, what is on it and its filesystem; the person types the words
 * the server gives, and the PIN again. `send(confirm, pin)` answers the server's answer. */
function eraseDialog(row, title, action, send, said = [], tick = null) {
  const facts = el('dl', 'drive-facts');
  const fs = object(row.fs);
  const fsWords = row.fs
    ? joined([
        text(fs.type),
        fs.label ? filled('“{label}”', { label: asGiven(fs.label) }) : '',
        numeric(fs.used_bytes) ? filled('{size} used', { size: bytes(fs.used_bytes) }) : ''
      ])
    : 'None that your server can read';
  for (const [term, value] of [
    ['Model', text(row.model) ? asGiven(row.model) : 'Not known'],
    ['Size', bytes(row.size_bytes)],
    ['Serial number', text(row.serial) ? technical(row.serial) : 'Not known'],
    ['What is on it now', text(row.on_it, 'Nothing')],
    ['Filesystem', fsWords]
  ]) {
    facts.append(el('dt', '', term), el('dd', '', value));
  }
  // The disk's model, size and serial number right above the confirmation, after any warning.
  typedDialog(
    'ERASE A DRIVE',
    title,
    [
      el('p', '', 'This permanently erases everything on this disk. You cannot undo it.'),
      ...said.map(line => el('p', '', line)),
      el('p', '', 'Check that this is the right disk:'),
      facts
    ],
    text(row.confirm_words),
    action,
    send,
    { tick }
  );
}
/* A dialog that needs words typed and the PIN again before its button works. */
/* With `wanted` null only the PIN is asked (Retry, Finish without that drive); with `tick` (its words,
 * or a list of them) the button also waits for each tick. `look` is the button's class, `unlock` the unlock dialog's
 * eyebrow and PIN kind. */
function typedDialog(
  eyebrow,
  title,
  intro,
  wanted,
  action,
  send,
  { look = 'button danger', tick = null, unlock = ['DRIVES', DRIVES_PIN] } = {}
) {
  const form = el('form', 'unlock drive-confirm');
  const typed = el('input'),
    pin = el('input');
  Object.assign(typed, { type: 'text', id: 'drive-confirm', autocomplete: 'off', spellcheck: false });
  Object.assign(pin, { type: 'password', id: 'drive-pin', inputMode: 'numeric', autocomplete: 'off', maxLength: 8 });
  pin.pattern = '[0-9]{4,8}';
  const typedField = el('label', 'field'),
    pinField = el('label', 'field', 'Your PIN');
  typedField.append(...filledNodes('Type {words} to confirm', { words: technical(wanted) }), typed);
  pinField.append(pin);
  const go = keyed(el('button', look, action), DIALOG_GO);
  go.type = 'submit';
  go.disabled = true;
  const asked = wanted !== null;
  const acks = [tick ?? []].flat().map(words => {
    const box = el('input'),
      field = el('label', 'field check', text(words));
    box.type = 'checkbox';
    field.prepend(box);
    return { box, field };
  });
  const fit = () => {
    go.disabled =
      (asked && !confirmMatches(typed.value, wanted)) ||
      !/^\d{4,8}$/.test(pin.value) ||
      acks.some(ack => !ack.box.checked);
  };
  typed.addEventListener('input', fit);
  pin.addEventListener('input', fit);
  acks.forEach(ack => ack.box.addEventListener('change', fit));
  const said = el('p', 'dialog-error');
  said.setAttribute('role', 'alert');
  said.hidden = true;
  form.addEventListener('submit', async e => {
    e.preventDefault();
    go.disabled = true;
    said.hidden = true;
    const answer = await send(typed.value.trim(), pin.value);
    if (answer.ok) {
      $('dialog').close();
      return;
    }
    // This device's unlock ran out (12 hours, or the control service restarted): the PIN
    // typed here is only the second check, so the unlock comes first, then this dialog again.
    if (answer.error === 'E43' && state.control?.access?.pin_set) {
      unlockDialog(() => typedDialog(eyebrow, title, intro, wanted, action, send, { look, tick, unlock }), ...unlock);
      return;
    }
    said.textContent = ['E44', 'E45'].includes(answer.error) ? pinRefusal(answer) : controlMessage(answer);
    said.hidden = false;
    fit();
  });
  const cancel = button('Cancel', () => $('dialog').close(), 'button secondary');
  const actions = el('div', 'dialog-actions');
  actions.append(go, cancel);
  form.append(...acks.map(ack => ack.field), ...(asked ? [typedField] : []), pinField, actions);
  openDialog(eyebrow, title, [...intro, form, said]);
  // Now, not a frame later: showModal has put the focus on the close button, and a confirm
  // read (or typed into) before the next frame would find it there.
  (asked ? typed : pin).focus();
}
/* Sent from a dialog: its own refusal is said inside it, so only an accepted one is followed. */
async function drivesSent(op, body, starting) {
  const answer = await postControl(op, body);
  if (answer.ok) {
    toast(starting);
    await drivesState();
  }
  return answer;
}
/* The tick to erase a drive that was replaced on the page about a lost drive (storage_jobs.py
 * replaced_drive_ticked). */
const REPLACED_MAY_GO = 'This is a drive I replaced. I do not need the files that may still be on it.';
function useDisk(row) {
  const body = { disk: row.by_id, serial: row.serial, size_bytes: row.size_bytes };
  if (row.offer === 'take_over') {
    confirmDialog(
      'DRIVES',
      text(row.model) ? filled('Use {model}?', { model: asGiven(row.model) }) : 'Use this disk?',
      'NekoServer adds this disk as an Extra drive and connects it each time your server starts. Nothing on it is erased, and its files stay as they are.',
      'Use this drive',
      () => void drivesChange('drive-use', { ...body, how: 'take_over' }, 'Connecting the drive…')
    );
    return;
  }
  // A mirror that lost a drive could take this disk as its replacement (the look's
  // mirror_offers): erased for an Extra drive, it would leave the mirror on one drive, so
  // the server goes on only with the tick (storage_jobs.py use, extra_ok).
  const forMirror = Object.values(object(driveLook().mirror_offers)).some(offers =>
    list(offers).some(o => o.ok && o.by_id === row.by_id)
  );
  eraseDialog(
    row,
    text(row.model)
      ? filled('Permanently erase {model}?', { model: asGiven(row.model) })
      : 'Permanently erase this disk?',
    'Erase and prepare',
    (confirm, pin) =>
      drivesSent(
        'drive-use',
        {
          ...body,
          how: 'erase',
          confirm,
          pin,
          ...(forMirror ? { extra_ok: true } : {}),
          ...(row.replaced ? { replaced_ok: true } : {})
        },
        'Erasing and preparing the drive…'
      ),
    forMirror
      ? [
          'One of your mirrors has lost a drive, and this disk could replace it. To rebuild the mirror instead, press Erase and use as the replacement beside this disk, under Add the replacement drive on the mirror’s card.'
        ]
      : [],
    [
      ...(forMirror ? ['I want this disk as an Extra drive, not for the mirror.'] : []),
      ...(row.replaced ? [REPLACED_MAY_GO] : [])
    ]
  );
}
/* "Use for films, shows or music" on an Extra drive: the Media folders page, with "A new
 * folder on an Extra drive" chosen for this drive (part C). */
function useDriveForMedia(drive) {
  Object.assign(MEDIA.form, { how: 'made', drive, asked: drive });
  MEDIA.formKey = '';
  // A look of its own: the drive may have been made since the folders were last looked at.
  MEDIA.askedAt = MEDIA.looks;
  MEDIA.asked = false;
  location.hash = '#media';
}
function releaseDisk(d) {
  const question = text(d.drive_words)
      ? filled('Stop using {drive}?', { drive: d.drive_words })
      : 'Stop using this drive?',
    said =
      'NekoServer disconnects it and no longer connects it when your server starts. Nothing on the drive is erased.',
    send = ticked => void drivesChange('drive-release', { drive: d.drive, ...ticked }, 'Disconnecting the drive…');
  // An old copy on a drive that is away (the look's old_copy_words): the server goes on
  // only with the tick that it then forgets that old copy (storage_jobs.py release).
  if (d.old_copy_words) {
    tickDialog(
      'DRIVES',
      question,
      [text(d.old_copy_words), said],
      'I understand that NekoServer will forget the old copy on this drive.',
      'Stop using this drive',
      () => send({ old_copy_ok: true })
    );
    return;
  }
  confirmDialog('DRIVES', question, said, 'Stop using this drive', () => send({}));
}
/* An Extra drive's own actions: a folder for films, shows or music on it (part C), and
 * "Stop using this drive" or why not. */
function extraDriveActions(d, row, busy, actions, nodes) {
  if (d.drive) {
    const media = button('Use for films, shows or music', () => useDriveForMedia(d.drive), 'button small secondary');
    media.setAttribute(
      'aria-label',
      filled('Use {drive} for films, shows or music', { drive: text(d.drive_words, d.drive) })
    );
    media.disabled = busy; // as every other change of the drives, while one is at work
    actions.append(media);
  }
  if (row.can_release) {
    const stop = keyed(
      button('Stop using this drive', () => releaseDisk(d)),
      'release:' + d.drive
    );
    stop.disabled = busy;
    actions.append(stop);
  } else if (row.why_not) {
    nodes.push(hint(text(row.why_not)));
  }
}
/* An Extra drive of the settings that is not connected (the last look found no disk that is
 * it): said, with the way to plug it back in or to stop using it, so a drive that died can
 * still be taken out of the settings. */
function awayDriveCard(row, busy) {
  const card = el('article', 'card drive-disk'),
    name = text(row.drive_words, 'Extra drive');
  card.append(cardHeading(name, badge('warning', 'Not connected')));
  card.append(
    el(
      'p',
      '',
      'This drive is not connected. Plug it in and press Scan for drives, and NekoServer uses it as before. If you no longer have it, press Stop using this drive: NekoServer then stops using it and changes nothing on the drive.'
    )
  );
  if (row.can_release) {
    const stop = keyed(
      button('Stop using this drive', () =>
        releaseDisk({ drive: row.drive, drive_words: name, old_copy_words: row.old_copy_words })
      ),
      'release:' + row.drive
    );
    stop.setAttribute('aria-label', filled('Stop using {drive}', { drive: name }));
    stop.disabled = busy;
    const actions = el('div', 'update-actions');
    actions.append(stop);
    card.append(actions);
  } else if (row.why_not && !lostDrive(row.drive)) {
    card.append(hint(text(row.why_not))); // a drive that is gone has its page instead
  }
  card.append(...lostDriveLink(row.drive));
  return card;
}
/* The apps drive and the media drive, when one is not mounted as it should be, by the
 * collector's reading (never a disk of the list below: a new disk is not that drive). */
function mainDrivesAway(s) {
  return list(s.storage).filter(d => ['data_ssd', 'media_hdd'].includes(d.id) && d.status !== 'mounted');
}
const MAIN_DRIVE_AWAY = filled(
  'Connect this drive, and NekoServer uses it as before. If it is broken or you no longer have it, connect a new drive and choose it in setup. To do that, run {command} on the server. A new drive doesn’t hold the files of the old one. The recovery menu restores what was backed up.',
  { command: technical(SETUP_COMMAND) }
);
/* What the page says of it, and what the person can do: [badge level, badge words, words]. */
function mainDriveAwayWords(drive) {
  const other = drive.status === 'missing' ? null : DRIVE_AWAY_ALERTS[drive.status];
  return [...driveState(drive), other ? other[1] : MAIN_DRIVE_AWAY];
}
function mainDriveAwayCard(drive) {
  const card = el('article', 'card drive-disk'),
    [level, state, said] = mainDriveAwayWords(drive);
  card.append(cardHeading(text(drive.name, 'Drive'), badge(level, state)), el('p', '', said));
  card.append(...lostDriveLink(drive.id));
  return card;
}
/* A drive that was gone and has another in its place now: the way to its files. */
function replacedDriveCard(row) {
  const card = el('article', 'card drive-disk'),
    actions = el('div', 'update-actions');
  actions.append(
    keyed(
      button('Get your files back', () => showPlace(['broken', 'broken-replaced-' + row.id])),
      'broken:replaced-' + row.id
    )
  );
  card.append(cardHeading(text(row.name), badge(...LOST_BADGES.replaced)), hint(lostSince(row)), actions);
  return card;
}
/* The button for what NekoServer offers to do with a disk: use it as it is, or erase it. */
function diskOfferButton(d, row, busy) {
  const erase = row.offer === 'erase';
  const go = button(
    erase ? 'Erase and prepare' : 'Use this drive',
    () => useDisk(row),
    erase ? 'button small danger' : 'button small'
  );
  go.setAttribute(
    'aria-label',
    filled(erase ? 'Erase and prepare: {disk}' : 'Use this drive: {disk}', { disk: diskLine(d) })
  );
  go.disabled = busy;
  return go;
}
/* What erasing a disk would delete. A blank disk is said as blank (its `blank`), never by
   what is on it. */
function eraseWords(row) {
  if (lookedBlank(row)) {
    return 'This disk is blank. Erase and prepare makes it ready for NekoServer.';
  }
  return filled(
    'NekoServer can use this disk only after erasing it, which permanently deletes what is on it: {on_it}.',
    { on_it: text(row.on_it, 'nothing NekoServer can read') }
  );
}
/* What can be done with a disk, from the root tool's last look (never worked out here). */
function diskActions(d, row, busy) {
  const nodes = [],
    actions = el('div', 'update-actions');
  if (!row) {
    nodes.push(hint('NekoServer has not scanned this disk yet. Press Scan for drives to see how you can use it.'));
    return nodes;
  }
  if (row.replaced) {
    nodes.push(
      el(
        'p',
        '',
        filled('This is the drive you replaced on {date}. It may still hold older files.', {
          date: madeOn(object(row.replaced).at)
        })
      )
    );
  }
  if (row.offer === 'take_over' || row.offer === 'erase') {
    actions.append(diskOfferButton(d, row, busy));
    if (row.offer === 'erase') {
      nodes.push(hint(eraseWords(row)));
    }
  } else if (row.refused && d.role === 'none') {
    nodes.push(hint(text(object(row.refused).words, 'You cannot use this disk right now.')));
  }
  if (d.role === 'extra') {
    extraDriveActions(d, row, busy, actions, nodes);
  }
  if (actions.children.length) {
    nodes.push(actions);
  }
  return nodes;
}
function driveDiskCard(d, look, busy, signed) {
  const card = el('article', 'card drive-disk'),
    free = text(d.role, 'none') === 'none';
  // A disk in use is named by what it is to NekoServer; one not in use by its model.
  card.append(
    cardHeading(
      free ? text(d.model, 'Disk') : text(d.drive_words, text(d.role_words, 'Disk')),
      badge(free ? 'unknown' : 'pass', free ? 'Not in use' : 'In use')
    )
  );
  card.append(el('p', '', diskLine(d)));
  if (d.serial) {
    const serial = el('p', 'drive-serial');
    serial.append(...filledNodes('Serial number {serial}', { serial: technical(d.serial) }));
    card.append(serial);
  }
  if (numeric(d.used_bytes) && numeric(d.free_bytes) && d.used_bytes + d.free_bytes > 0) {
    const total = d.used_bytes + d.free_bytes;
    card.append(
      meter((d.used_bytes / total) * 100),
      el('p', '', filled('{free} free of {total}', { free: bytes(d.free_bytes), total: bytes(total) }))
    );
  }
  const array = list(state.status?.arrays).find(a => a.id === d.array);
  if (array) {
    card.append(el('p', '', filled('One of the drives in {array}', { array: arrayShown(array) })));
  }
  if (signed && look) {
    card.append(
      ...diskActions(
        d,
        list(look.disks).find(r => r.by_id === d.by_id),
        busy
      )
    );
  }
  return card;
}
/* A kind as its card names it ("Photos", "Films and shows"): sentences say it as a name, so no
 * sentence changes its grammar for it. */
function kindName(k) {
  return text(object(k).words, text(object(k).kind, 'Files'));
}
/* A drive named as the person sees it on this page: its name, and the model and size of the one
 * disk that is it (with the end of its serial number when another disk has the same model and
 * size). `place`: "ssd", "media" or an Extra drive's name; `name`: its name as the server says it. */
const PLACE_DRIVES = { ssd: 'data_ssd', media: 'media_hdd' };
function driveSeen(place, name) {
  const disks = list(state.status?.disks),
    mine = disks.filter(d => d.drive === (PLACE_DRIVES[place] || place));
  if (mine.length !== 1 || !text(mine[0].model)) {
    return name;
  }
  const d = mine[0],
    named = { name, model: asGiven(d.model), size: bytes(d.size_bytes) };
  const twin = disks.some(o => o !== d && text(o.model) === text(d.model) && o.size_bytes === d.size_bytes);
  return twin && text(d.serial)
    ? filled('{name} ({model}, {size}, serial number ending {serial})', {
        ...named,
        serial: technical(text(d.serial).slice(-4))
      })
    : filled('{name} ({model}, {size})', named);
}
/* What a move or a switch back does to the apps, said before it starts: all of them stop for its
 * last step (the last copy, the compare and the switch; storage_jobs.py), with how long that took
 * the last time when the last job's result says (paused_seconds). */
function pauseWords(result) {
  const n = object(result).paused_seconds;
  const said =
    'All your apps stop for the last copy and the switch, then start again by themselves. Nobody can use them during that pause, which can take a long time for a large folder.';
  return Number.isInteger(n) && n >= 0
    ? said +
        ' ' +
        counted(n, {
          one: 'Last time, the pause took {count} second.',
          other: 'Last time, the pause took {count} seconds.'
        })
    : said;
}
/* What a move does to the apps, as the Media folders page's "Replace the old drive" says it
 * (mediaReplace, that page's own): kept as it was for that page, whose words are rewritten
 * with it. The Drives page says pauseWords. */
function moveWords(words, result) {
  const n = object(result).paused_seconds;
  const said =
    'NekoServer copies your ' +
    words +
    ' while your apps keep running. For the last step, all apps pause and then start again by themselves.';
  return Number.isInteger(n) && n >= 0
    ? said +
        ' ' +
        counted(n, {
          one: 'Last time, that pause took {count} second.',
          other: 'Last time, that pause took {count} seconds.'
        })
    : said;
}
// What a move says of a failure, before it starts (storage_jobs.py: undone before the switch, finished after).
const MOVE_FAILS =
  'If the move stops before the switch, your apps keep using the files where they are now. If it stops after the switch, NekoServer finishes it the next time your server starts.';
function moveDialog(k, busy) {
  const targets = list(k.targets),
    kind = kindName(k),
    from = driveSeen(k.place, text(k.place_words, 'its drive'));
  const nodes = [
    el(
      'p',
      '',
      filled(
        'NekoServer copies everything in {kind} from {from} to the drive you choose below, while your apps keep running.',
        { kind, from }
      )
    ),
    el('p', '', pauseWords(storageJob().result)),
    el(
      'p',
      '',
      filled(
        'Nothing is deleted: the old copy stays on {from} until you delete it on this page. After the move, new files are saved only on the new drive.',
        { from: text(k.place_words, 'its drive') }
      )
    ),
    el('p', '', MOVE_FAILS)
  ];
  const choices = el('div', 'row-list');
  for (const t of targets) {
    const row = el('div', 'row');
    const info = el('div');
    info.append(el('h3', '', driveSeen(t.to, text(t.words, t.to))));
    if (!t.ok) {
      info.append(el('p', 'reason', text(t.why_not, 'This drive cannot take them.')));
    }
    if (t.mirror_words) {
      info.append(hint(text(t.mirror_words))); // a mirror that lost a drive: its rebuild is slower
    }
    row.append(info);
    if (t.ok) {
      const label = filled('Move to {drive}', { drive: text(t.words, t.to) });
      const go = button(
        label,
        () => {
          if (besideTick(t)) {
            besideDialog(k, t);
            return;
          }
          $('dialog').close();
          void drivesChange('data-move', { kind: k.kind, to: t.to }, filled('Moving {kind}…', { kind }));
        },
        'button small'
      );
      go.setAttribute('aria-label', label);
      go.disabled = busy;
      row.append(keyed(go, 'move-to:' + t.to));
    }
    choices.append(row);
  }
  if (!targets.length) {
    nodes.push(hint('No other drive is connected. Add one above first.'));
  }
  openDialog('DRIVES', filled('Move {kind} to another drive', { kind }), [...nodes, choices]);
}
/* What a switch back does, said before it is pressed. With the drive the kind is on now away,
 * it can not copy over what changed since: the older copy is used as it is, and what was added
 * after the move stays on that drive (storage_jobs.py back, from the last look). */
function moveBackWords(k, copy) {
  const kind = kindName(k),
    now = text(object(k).place_words, 'the drive it is on now'),
    old = driveSeen(object(copy).place, text(object(copy).place_words, 'the old drive')),
    away = text(object(copy).here_away);
  if (away) {
    return [
      away,
      filled(
        'NekoServer switches {kind} back to the older copy on {old}, as it is. Files added to {kind} or changed since the move are not in that copy: they stay on {now}, in case it is connected again.',
        { kind, old, now }
      ),
      'All your apps stop for the switch, then start again by themselves. Nothing is deleted.'
    ];
  }
  return [
    filled(
      'NekoServer copies what changed in {kind} since the move, from {now} into the old copy on {old}, while your apps keep running. Then your apps use that copy again.',
      { kind, now, old }
    ),
    pauseWords(storageJob().result),
    filled(
      'Nothing is deleted. Files in the old copy that this replaces or removes are set aside, and the copy on {now} stays there until you delete it on this page.',
      { now }
    ),
    'If the switch stops before it is finished, your apps keep using the files where they are now. If it stops after, NekoServer finishes it the next time your server starts.'
  ];
}
function moveBack(k, copy) {
  const kind = kindName(k),
    old = text(copy.place_words, 'the old drive');
  const question = text(copy.here_away)
    ? filled('Use the older copy on {old}?', { old })
    : filled('Switch {kind} back to {old}?', { kind, old });
  const go = ticked =>
    void drivesChange(
      'data-move-back',
      { kind: k.kind, copy: copy.copy, ...ticked },
      filled('Switching {kind} back…', { kind })
    );
  // What the old copy holds that may be nowhere else (storage_jobs.py newer_words): said
  // before it is pressed.
  const said = [...moveBackWords(k, copy), text(copy.newer_words)].filter(Boolean);
  // Back onto the drive of its own backup: the same warning and tick as a move there.
  if (besideTick(copy)) {
    besideTickDialog('DRIVES', question, [...said, text(copy.beside_words)], moveBackLabel(k, copy), () =>
      go({ beside_ok: true })
    );
    return;
  }
  confirmDialog('DRIVES', question, said, moveBackLabel(k, copy), () => go({}));
}
/* "Switch Photos back to Extra drive d3": the button says what goes where; with the drive the
 * files are on now not connected, "Use the older copy on Extra drive d3". */
function moveBackLabel(k, copy) {
  const old = text(copy.place_words, 'the old drive');
  return text(copy.here_away)
    ? filled('Use the older copy on {old}', { old })
    : filled('Switch {kind} back to {old}', { kind: kindName(k), old });
}
/* An old copy a switch back may not go into (it may hold files that are in no other place,
 * storage_jobs.py unproven): the ordinary move to its drive instead, which copies into a new
 * folder of its own there. `t`: that drive among the kind's targets. */
function moveInstead(k, t) {
  if (besideTick(t)) {
    besideDialog(k, t);
    return;
  }
  const kind = kindName(k),
    drive = text(t.words, t.to);
  confirmDialog(
    'DRIVES',
    filled('Move {kind} to {drive}?', { kind, drive }),
    [
      filled(
        'NekoServer copies everything in {kind} into a new folder on {drive}, while your apps keep running. The old copy already on {drive} stays as it is.',
        { kind, drive: driveSeen(t.to, drive) }
      ),
      pauseWords(storageJob().result),
      filled('Nothing is deleted: the copy on {now} stays there until you delete it on this page.', {
        now: text(k.place_words, 'its drive')
      }),
      MOVE_FAILS
    ],
    insteadLabel(k, t),
    () => void drivesChange('data-move', { kind: k.kind, to: t.to }, filled('Moving {kind}…', { kind }))
  );
}
function insteadLabel(k, t) {
  return filled('Move {kind} to {drive}', { kind: kindName(k), drive: text(t.words, t.to) });
}
function deleteOld(k, copy) {
  const kind = kindName(k),
    old = text(copy.place_words, 'its drive');
  typedDialog(
    'DELETE OLD COPY',
    filled('Permanently delete the old copy of {kind} on {old}?', { kind, old }),
    [
      el(
        'p',
        '',
        filled('This permanently deletes {size} from {old}. You cannot undo it.', {
          size: bytes(copy.bytes),
          old: driveSeen(copy.place, old)
        })
      ),
      el(
        'p',
        '',
        filled('The files your apps use now, on {now}, do not change.', { now: text(k.place_words, 'their drive') })
      ),
      // Files that may be nowhere else (storage_jobs.py NEWER_WORDS): said, and a tick first.
      ...(copy.newer_words ? [el('p', 'reason', text(copy.newer_words))] : [])
    ],
    text(copy.delete_words),
    'Delete old copy',
    (confirm, pin) =>
      drivesSent(
        'data-delete-old',
        // Named by the id that changes with what it holds, with the tick the server checks too.
        { kind: k.kind, copy: copy.id, confirm, pin, ...(copy.newer_words ? { saved_ok: true } : {}) },
        'Deleting the old copy…'
      ),
    { tick: copy.newer_words ? 'I have saved what I need from this old copy.' : null }
  );
}
/* Why the old copy may not be deleted now (the drive with the files now is away, or they
 * cannot be read: the old copy may be the only one within reach), from the last look; the
 * job refuses it too (storage_jobs.py delete_problem). null when it may. */
function oldCopyWhyNot(copy) {
  return text(object(copy).delete_why_not) || null;
}
function oldCopyRow(k, copy, busy, signed) {
  const row = el('div', 'drive-old'),
    whyNot = oldCopyWhyNot(copy),
    // Why a switch back would be refused (on the drive the files are on now, or on a drive
    // that is away): not offered then (storage_jobs.py back_problem, copy_away).
    backWhyNot = text(copy.back_why_not) || null,
    named = { drive: text(copy.place_words, 'its drive'), size: bytes(copy.bytes), when: ago(copy.at) };
  row.append(
    el(
      'p',
      '',
      copy.drive_away === true
        ? filled('Old copy on {drive}, which is not connected now: {size}, last changed {when}.', named)
        : filled('Old copy on {drive}: {size}, last changed {when}.', named)
    )
  );
  row.append(hint(oldCopyWhere(kindName(k), backWhyNot)));
  // Files in it that may be in no other place (storage_jobs.py newer_words), said before
  // either button is pressed.
  if (copy.newer_words) {
    row.append(el('p', 'reason', text(copy.newer_words)));
  }
  if (signed) {
    oldCopyActions(row, k, copy, busy, whyNot, backWhyNot);
  }
  return row;
}
/* Where the old copy came from, and that it can be switched back to unless that is refused. */
function oldCopyWhere(kind, backWhyNot) {
  return backWhyNot
    ? filled('This is the copy of {kind} from before the last move. NekoServer keeps it until you delete it.', { kind })
    : filled(
        'This is the copy of {kind} from before the last move. NekoServer keeps it until you delete it, so you can switch back to it.',
        { kind }
      );
}
/* The old copy's buttons (Switch back, the ordinary move instead, Delete), each with why it can
 * not be pressed now. */
function oldCopyActions(row, k, copy, busy, whyNot, backWhyNot) {
  const actions = el('div', 'update-actions');
  if (!backWhyNot) {
    const back = button(moveBackLabel(k, copy), () => moveBack(k, copy));
    back.disabled = busy;
    actions.append(back);
  }
  // A switch back may not go into this old copy: the ordinary move to its drive is the way.
  const t = copy.instead ? list(k.targets).find(t => object(t).to === copy.instead) : null;
  if (t) {
    const instead = button(insteadLabel(k, t), () => moveInstead(k, t), 'button small');
    instead.disabled = busy || t.ok !== true;
    actions.append(instead);
  }
  const gone = keyed(
    button('Delete old copy', () => deleteOld(k, copy), 'button small danger'),
    'delete-old:' + text(copy.id)
  );
  gone.disabled = busy || !!whyNot;
  actions.append(gone);
  row.append(actions);
  // Each reason once: a drive that is away is the reason for both.
  for (const why of new Set([backWhyNot, whyNot, t && t.ok !== true ? text(t.why_not) : null].filter(Boolean))) {
    row.append(hint(why));
  }
}
/* What a job kept aside (storage_jobs.py kept_rows): older versions a copy replaced, or a copy
 * an undo could not delete. Said with where it is; deleted only after its words, a tick that it
 * was looked at, and the PIN, and only while it is what the page showed (its id). */
function keptCard(row, busy) {
  const card = el('article', 'card drive-kept');
  card.append(
    cardHeading(
      filled('Set aside on {drive}', { drive: text(row.place_words, 'a drive') }),
      badge('warning', 'Set aside')
    ),
    el('p', '', text(row.words)),
    el('p', '', bytes(row.bytes))
  );
  if (words(row.names).length) {
    card.append(el('p', '', filled('What is in it: {names}', { names: listed(words(row.names), 'plain') })));
  }
  card.append(hint(text(row.where_words)));
  const gone = keyed(
    button(KEPT_DELETE, () => deleteKept(row), 'button small danger'),
    'delete-kept:' + row.id
  );
  gone.disabled = busy || !!text(row.delete_why_not);
  const actions = el('div', 'update-actions');
  actions.append(gone);
  card.append(actions);
  if (text(row.delete_why_not)) {
    card.append(hint(text(row.delete_why_not)));
  }
  return card;
}
const KEPT_DELETE = 'Delete set-aside files';
/* Files found on a drive that NekoServer does not use: what they are and where, never a button. */
function foundCard(row) {
  const card = el('article', 'card drive-kept');
  card.append(
    cardHeading(filled('On {drive}', { drive: text(row.place_words, 'a drive') }), badge('neutral', 'Not used')),
    el('p', '', text(row.words))
  );
  if (words(row.names).length) {
    card.append(
      el('p', '', filled('What is in it: {names}', { names: listed(words(row.names).slice(0, 10), 'plain') }))
    );
  }
  return card;
}
function deleteKept(row) {
  typedDialog(
    'DELETE SET-ASIDE FILES',
    filled('Permanently delete the set-aside files on {drive}?', { drive: text(row.place_words, 'this drive') }),
    [
      el('p', '', text(row.words)),
      el('p', '', text(row.where_words)),
      el(
        'p',
        '',
        filled('This permanently deletes {size} from {drive}. You cannot undo it.', {
          size: bytes(row.bytes),
          drive: driveSeen(row.place, text(row.place_words, 'this drive'))
        })
      )
    ],
    text(row.delete_words),
    KEPT_DELETE,
    (confirm, pin) =>
      drivesSent(
        'data-delete-old',
        // Without the tick (a move's kept copy only) the server first checks its contents.
        { kind: row.kind, copy: row.id, confirm, pin, ...(row.needs_tick === false ? {} : { saved_ok: true }) },
        'Deleting the set-aside files…'
      ),
    { tick: row.needs_tick === false ? null : 'I have looked at them and saved what I need.' }
  );
}
/* Where a kind is, as its card says it: [state, label, words or null]. A kind backed up on
 * the drive it is on says so, in the backups page's words (storage_jobs.py beside_now); the
 * badge names the drive only, so it fits a phone (a badge does not wrap). */
const SAME_DRIVE_WORDS =
  'Its backup is on this same drive. That backup protects you from a mistake, but not from losing the drive.';
// The weekly USB copy holds the photos, not the music (backup_plan.offline_row).
const SAME_DRIVE_LAST = {
  photos: ' Only the weekly USB copy is on a different drive.',
  music: ' Music is not in the weekly USB copy.'
};
function kindPlace(k) {
  const where = text(k.place_words, 'Not known');
  return k.same_drive === true
    ? ['warning', where, SAME_DRIVE_WORDS + (SAME_DRIVE_LAST[k.kind] || '')]
    : ['pass', where, null];
}
/* A move that backs a kind up on its own drive needs its own tick (storage_jobs.py). */
function besideTick(t) {
  return words(object(t).beside).length > 0;
}
function besideDialog(k, t) {
  const kind = kindName(k),
    drive = text(t.words, t.to);
  besideTickDialog(
    'DRIVES',
    filled('Move {kind} to {drive}?', { kind, drive }),
    [text(t.beside_words)],
    filled('Move {kind} to {drive}', { kind, drive }),
    () =>
      void drivesChange('data-move', { kind: k.kind, to: t.to, beside_ok: true }, filled('Moving {kind}…', { kind }))
  );
}
/* A window whose button works only once the tick under its words says the backup on the
 * same drive is understood. */
function besideTickDialog(title, heading, said, label, go) {
  tickDialog(title, heading, said, 'I understand that the backup will be on the same drive.', label, go);
}
/* A window whose button (`label`, then `go`) works only once the tick (`tickWords`) under
 * its words (`said`, one paragraph each) is ticked. */
function tickDialog(title, heading, said, tickWords, label, go) {
  const tick = el('input');
  tick.type = 'checkbox';
  tick.id = 'drive-ack';
  const ack = el('label', 'field check', tickWords);
  ack.prepend(tick);
  const press = button(
    label,
    () => {
      $('dialog').close();
      go();
    },
    'button small'
  );
  press.disabled = true;
  tick.addEventListener('change', () => {
    press.disabled = !tick.checked;
  });
  openDialog(title, heading, [...said.map(line => el('p', '', line)), ack, keyed(press, DIALOG_GO)]);
}
function kindCard(k, busy, signed, outcome) {
  const card = el('article', 'card drive-kind');
  const [placeState, placeLabel, placeWords] = kindPlace(k);
  card.append(cardHeading(kindName(k), badge(placeState, placeLabel)));
  if (placeWords) {
    card.append(hint(placeWords));
  }
  card.append(
    el(
      'p',
      '',
      numeric(k.bytes)
        ? filled('{size}, measured {when}', { size: bytes(k.bytes), when: ago(k.measured_at) })
        : 'Size not measured yet. NekoServer measures it at the next scan.'
    )
  );
  if (ONE_PLACE[k.kind]) {
    card.append(hint(ONE_PLACE[k.kind]));
  }
  if (outcome) {
    card.append(
      el('p', outcome[0] === 'fail' ? 'reason' : 'drive-last', filled('Last change: {result}', { result: outcome[1] }))
    );
  }
  // Every old copy of the kind, the newest first (storage.rs data_kinds), each with its own buttons.
  for (const copy of list(k.old_copies)) {
    card.append(oldCopyRow(k, object(copy), busy, signed));
  }
  if (signed) {
    const move = button('Move to…', () => moveDialog(k, busy), 'button small');
    move.setAttribute('aria-label', filled('Move {kind} to another drive', { kind: kindName(k) }));
    move.disabled = busy || !list(k.targets).some(t => t.ok);
    const actions = el('div', 'update-actions');
    actions.append(move);
    card.append(actions);
    if (move.disabled && !busy) {
      card.append(
        hint(
          list(k.targets).length
            ? filled('No other drive has room for {kind} now.', { kind: kindName(k) })
            : 'There is no other drive to move these files to.'
        )
      );
    }
  }
  return card;
}
/* A drive of a mirror as the server names it: "WDC WD40EFRX, 4.0 TB, serial number …", or
 * by where it is connected when its serial number does not tell it apart. */
function namedDrive(d) {
  const named = {
    model: asGiven(text(d.model, 'Drive')),
    size: bytes(d.size_bytes),
    serial: technical(text(d.serial)),
    port: technical(text(d.port))
  };
  return firstOf(
    [
      [d.port, filled('{model}, {size}, connected at {port}', named)],
      [d.serial, filled('{model}, {size}, serial number {serial}', named)]
    ],
    filled('{model}, {size}', named)
  );
}
/* Why the server names no failed drive (known_drives.rs Unsure). */
const NOT_NAMED = {
  no_note: 'NekoServer did not note this mirror’s drives before one failed, so it cannot name the failed one.',
  changed: 'This mirror’s drives changed after NekoServer noted them, so it cannot name the failed one.',
  serials: 'NekoServer cannot tell these drives apart by their serial numbers.',
  not_running: 'The mirror is not running, so you cannot reach the files on it.'
};
/* What the list of the drives that still work is for then. */
const STILL_WORK = {
  one: 'This drive still works, so leave it in. The failed drive is another one.',
  other: 'These drives still work, so leave them in. The failed drive is the one that is not in this list.'
};
const STILL_WORK_BY_PORT = {
  one: 'This one still works, by where it is connected:',
  other: 'These still work, by where they are connected:'
};
const LEAVE_IN = {
  one: 'Leave this one in. It holds your files.',
  other: 'Leave these in. They hold your files.'
};
const TAKE_OUT = { one: 'The drive to take out', other: 'The drives to take out' };
const HAS_FAILED = { one: 'The drive that failed', other: 'The drives that failed' };
const ALSO_FAILING = {
  one: 'The other drive also shows signs of failing. Copy what you cannot lose to another drive first.',
  other: 'Another drive in the mirror also shows signs of failing. Copy what you cannot lose to another drive first.'
};
const CASE_SERIAL = 'The serial number NekoServer sees may belong to the USB case, not to the drive inside it.';
const STILL_SEEN =
  'Your server still sees this drive, but the mirror stopped using it after errors. A loose cable can cause that too.';
const BEFORE_TAKING_OUT =
  'Before you take a drive out: shut your server down, then compare the serial number on the drive’s label with the one above. Taking out the wrong drive can make your files unreachable.';
/* Which drive of a mirror failed and which to leave in, or why that is not known. */
function mirrorDrives(a) {
  const failed = list(a.failed),
    working = list(a.working),
    why = NOT_NAMED[a.unsure],
    // While a new drive is filled every drive stays connected, and files kept without a
    // second copy need the drive back: nothing is taken out then.
    takeOut = a.status !== 'rebuilding' && a.no_copies !== true,
    nodes = [];
  if (!failed.length && !why) {
    return [];
  }
  if (failed.length) {
    nodes.push(el('h4', '', counted(failed.length, takeOut ? TAKE_OUT : HAS_FAILED)), ...failed.flatMap(failedDrive));
  } else {
    nodes.push(el('p', 'reason', why));
  }
  if (a.no_copies === true) {
    nodes.push(el('p', 'reason', text(a.reason)));
    return nodes;
  }
  const unnamed = a.unsure === 'serials' ? STILL_WORK_BY_PORT : STILL_WORK;
  if (working.length) {
    nodes.push(el('h4', '', counted(working.length, failed.length ? LEAVE_IN : unnamed)));
    nodes.push(...working.map(d => el('p', '', namedDrive(d))));
  }
  if ([...failed, ...working].some(d => d.case === true)) {
    nodes.push(hint(CASE_SERIAL));
  }
  if (working.some(d => d.failing === true)) {
    nodes.push(el('p', 'reason', counted(working.length, ALSO_FAILING)));
  }
  if (failed.length && takeOut) {
    nodes.push(hint(BEFORE_TAKING_OUT));
  }
  return nodes;
}
function failedDrive(d) {
  const serial = el('p', 'drive-failed-serial');
  serial.append(
    ...(d.serial ? filledNodes('Serial number {serial}', { serial: technical(d.serial) }) : ['No serial number'])
  );
  const named = { model: asGiven(text(d.model, 'Drive')), size: bytes(d.size_bytes) };
  return [el('p', '', filled('{model}, {size}', named)), serial, ...(d.answers === true ? [hint(STILL_SEEN)] : [])];
}
/* The light of the failed drive's bay (bays.rs): there only while the server is sure of the
 * bay. What the last press did (on, seen, off or unseen) counts until the readings are newer. */
const BLINK = { array: '', now: '', at: 0 };
function blinkNow(a) {
  const blink = object(a.blink);
  if (BLINK.array === a.id && BLINK.at > count(state.status?.generated_at)) {
    return BLINK.now;
  }
  if (blink.on !== true) {
    return 'off';
  }
  return blink.ask === true ? 'on' : 'seen';
}
function blinkButton(label, op, a, then, more = {}) {
  return keyed(
    button(label, () => void blinkSent(op, a.id, then, more)),
    [op, then].join('-')
  );
}
function mirrorBlink(a) {
  const now = blinkNow(a),
    number = object(a.blink).number,
    nodes = numeric(number) ? [el('p', '', filled('Bay {number}', { number }))] : [];
  if (!a.blink || now === 'unseen') {
    return [];
  }
  if (now === 'off') {
    nodes.push(blinkButton('Blink this drive’s bay', 'drive-blink', a, blinkAsks(a)));
    return nodes;
  }
  nodes.push(
    el(
      'p',
      '',
      numeric(number)
        ? filled('The light of bay {number} is blinking. It stops by itself after 30 minutes.', { number })
        : 'The light of this drive’s bay is blinking. It stops by itself after 30 minutes.'
    )
  );
  if (now === 'on') {
    const answers = el('div', 'update-actions');
    answers.append(
      el('span', '', 'Do you see it blinking?'),
      blinkButton('Yes', 'drive-blink-seen', a, 'seen', { seen: true }),
      blinkButton('No', 'drive-blink-seen', a, 'unseen', { seen: false })
    );
    nodes.push(answers);
  }
  nodes.push(blinkButton('Stop blinking', 'drive-blink-stop', a, 'off'));
  return nodes;
}
/* What a light that is switched on is shown as: only the first use asks whether it is seen. */
function blinkAsks(a) {
  return a.blink.ask === true ? 'on' : 'seen';
}
async function blinkSent(op, array, now, more) {
  const answer = await postControl(op, { array, ...more });
  if (answer.ok) {
    Object.assign(BLINK, { array, now, at: nowSeconds() });
  }
  toast(answer.ok ? text(answer.message) : controlMessage(answer));
  withFocus(renderDrives);
}
/* A mirror with all its drives: which they are, so a person can write them down. */
function wholeMirrorCard(a) {
  const card = el('article', 'card drive-mirror'),
    [kind, label] = ARRAY_BADGES[a.status] || ARRAY_BADGES.unknown;
  card.append(cardHeading(arrayShown(a), badge(kind, label)), ...list(a.working).map(d => el('p', '', namedDrive(d))));
  if (a.status === 'failing') {
    card.append(el('p', 'reason', text(a.reason)));
  }
  if (list(a.working).some(d => d.case === true)) {
    card.append(hint(CASE_SERIAL));
  }
  return card;
}
/* A mirror that lost a drive: the disks the root tool would take as its replacement. */
function mirrorCard(a, look, busy) {
  const card = el('article', 'card drive-mirror'),
    [kind, label] = ARRAY_BADGES[a.status] || ARRAY_BADGES.unknown;
  card.append(cardHeading(arrayShown(a), badge(kind, label)), ...mirrorDrives(a));
  if (a.status === 'rebuilding') {
    card.append(
      numeric(a.progress) ? meter(a.progress) : el('span'),
      hint(
        numeric(a.progress)
          ? filled('Rebuilding: {percent} % done. Keep your server on and every drive connected until it finishes.', {
              percent: a.progress
            })
          : 'Rebuilding. Keep your server on and every drive connected until it finishes.'
      )
    );
    return card;
  }
  if (a.no_copies === true) {
    // Its files are gone with the drive: what can come back is on the page about it.
    card.append(
      ...lostDrives()
        .filter(row => row.array === a.id && row.state !== 'replaced')
        .map(lostDriveButton)
    );
  }
  if (a.no_copies === true || !drivesReach(signedIn(), state.controlError, busy).draw) {
    return card; // which drive it is needs no PIN; a change does
  }
  card.append(...mirrorBlink(a));
  card.append(el('h4', '', 'Add the replacement drive'));
  const offers = list(object(look.mirror_offers)[a.id]);
  const usable = offers.filter(o => o.ok);
  for (const o of offers) {
    // What the disk is (/api/status) with what the root tool read of it (look.json).
    const row = {
      ...list(state.status?.disks).find(d => d.by_id === o.by_id),
      ...list(look.disks).find(r => r.by_id === o.by_id),
      by_id: o.by_id
    };
    const line = el('div', 'row');
    const info = el('div');
    info.append(el('h3', '', diskLine(row)));
    const itself = list(a.failed).some(d => d.by_id && d.by_id === o.by_id);
    if (itself) {
      info.append(el('p', 'reason', 'This is the drive that failed.'));
    } else if (!o.ok) {
      info.append(el('p', 'reason', text(o.words, 'This disk cannot replace the lost drive.')));
    }
    line.append(info);
    if (o.ok && !itself) {
      const go = button(
        'Erase and use as the replacement',
        () =>
          eraseDialog(
            row,
            text(row.model)
              ? filled('Permanently erase {model} and add it to the mirror?', { model: asGiven(row.model) })
              : 'Permanently erase this disk and add it to the mirror?',
            'Erase and add to mirror',
            (confirm, pin) =>
              drivesSent(
                'mirror-add',
                {
                  array: a.id,
                  disk: row.by_id,
                  serial: row.serial,
                  size_bytes: row.size_bytes,
                  confirm,
                  pin,
                  ...(row.replaced ? { replaced_ok: true } : {})
                },
                'Adding the drive to the mirror…'
              ),
            [],
            row.replaced ? REPLACED_MAY_GO : null
          ),
        'button small danger'
      );
      go.setAttribute('aria-label', filled('Erase and use {disk} as the replacement', { disk: diskLine(row) }));
      go.disabled = busy;
      line.append(go);
    }
    card.append(line);
  }
  if (!usable.length) {
    card.append(hint('Plug in a drive at least as big as the lost one, then press Scan for drives.'));
  }
  return card;
}
/* A change that could not be finished: "Retry" and "Finish without that drive". */
function stuckActions(job) {
  const j = object(job);
  return j.unfinished === true && j.working !== true && !finishingChange(j);
}
function drivesOutcomeBox(job) {
  const said = driveOutcome(job);
  if (!said) {
    return [];
  }
  const [level, title, message] = said,
    r = object(object(job).result),
    box = el('div', 'callout media-outcome');
  box.setAttribute('role', 'status');
  box.append(cardHeading(job.working ? title : 'Last change', badge(level, job.working ? 'Working' : title)));
  if (message) {
    box.append(longText('', message));
  }
  if (job.working) {
    box.append(...drivesProgress(object(job.progress)));
    box.append(hint('You can close this page. The change carries on, and this page shows how it ended.'));
  } else if (r.advice && level !== 'pass') {
    box.append(el('h4', '', 'What to do'), longText('', text(r.advice)));
  }
  if (stuckActions(job)) {
    box.append(...stuckBox(job));
  }
  if (!job.working && numeric(r.finished_at) && r.finished_at > 0) {
    box.append(hint('Ended ' + ago(r.finished_at) + '.'));
  }
  return [box];
}
/* A job a journal waits with: the drives it needs, "Retry" once they are all
 * there, and "Finish without that drive" when one is away (storage.rs `stuck`). */
const AWAY_SAID = {
  missing: '{drive}: not connected',
  other: '{drive}: a different drive is connected in its place',
  restart: '{drive}: connected again, but your server can’t use it until you restart it',
  here: '{drive}: connected'
};
function stuckNeeds(stuck) {
  const needs = list(object(stuck).needs);
  return {
    lines: needs.map(n =>
      filled(AWAY_SAID[n.away ? text(n.away, 'missing') : 'here'] || AWAY_SAID.missing, {
        drive: text(n.words, n.place)
      })
    ),
    away: needs.filter(n => n.away && n.away !== 'restart').map(n => text(n.words, n.place)),
    restart: needs.filter(n => n.away === 'restart').map(n => text(n.words, n.place)),
    named: needs.length > 0
  };
}
function stuckBox(job) {
  const needs = stuckNeeds(job.stuck),
    nodes = [];
  if (needs.lines.length) {
    const drives = el('ul', 'drive-needs');
    drives.append(...needs.lines.map(line => el('li', '', line)));
    nodes.push(el('h4', '', 'Drives this change needs'), drives);
  }
  const actions = el('div', 'update-actions');
  const again = keyed(
    button(FINISH['data-retry'][2], () => finishStuck('data-retry'), 'button small'),
    'data-retry'
  );
  again.disabled = needs.away.length + needs.restart.length > 0;
  actions.append(again);
  // Cancel this change also once a Retry could not finish it with every drive there
  // (storage_jobs.py give_up, stuck_advice).
  const tried = object(job.stuck).tried_again === true;
  if (needs.away.length || !needs.named || tried) {
    const away = needs.away.length > 0;
    const label = away ? FINISH['data-give-up'][2] : LET_GO_LABEL;
    // Keyed by what it is for: a lost drive, or a change let go with every drive here.
    actions.append(
      keyed(
        button(label, () => finishStuck('data-give-up', away), 'button small danger'),
        away ? 'data-give-up' : 'data-let-go'
      )
    );
  }
  nodes.push(actions);
  if (needs.away.length) {
    nodes.push(
      hint(
        counted(
          needs.away.length,
          {
            one: 'Plug {drives} back in (the same drive), then press Retry. Press Finish without that drive only if you have lost that drive for good. What is done so far stays done, and NekoServer then says what is left.',
            other:
              'Plug {drives} back in (the same drives), then press Retry. Press Finish without that drive only if you have lost one of them for good. What is done so far stays done, and NekoServer then says what is left.'
          },
          { drives: listed(needs.away) }
        )
      )
    );
  }
  if (needs.restart.length) {
    nodes.push(
      hint(
        filled(
          'Restart your server, so it can use {drives} again. As it starts, NekoServer finishes the change or undoes it.',
          { drives: listed(needs.restart) }
        )
      )
    );
  }
  return nodes;
}
const FINISH = {
  'data-retry': [
    'Retry the change?',
    'NekoServer finishes the change now, the same way it does when your server starts. All your apps stop while it runs, then start again by themselves.',
    'Retry',
    'button',
    'Retrying the change…'
  ],
  'data-give-up': [
    'Finish without that drive?',
    'Do this only if you have lost that drive for good. NekoServer ends the change without the missing drive. If the change stopped before its last step, NekoServer undoes it. If it got past that step, your settings stay as the change left them, and whatever needs the missing drive happens when it is connected again.',
    'Finish without that drive',
    'button danger',
    'Finishing without that drive…'
  ]
};
/* The same request for a job that names no drive (a mirror added, a drive used or let go):
 * nothing is away, so neither the button nor the words are about a lost drive. */
const LET_GO =
  'NekoServer stops trying to finish this change. If it stopped before its last step, NekoServer undoes it. If it got further, NekoServer tidies up what it can. Either way, this page then says what happened and what is left to do.';
const LET_GO_LABEL = 'Cancel this change';
function stuckWords(op, named) {
  return op === 'data-give-up' && !named ? LET_GO : FINISH[op][1];
}
function finishStuck(op, named = true) {
  const unnamed = op === 'data-give-up' && !named;
  const [title, , action, look, starting] = unnamed
      ? ['Cancel this change?', '', LET_GO_LABEL, 'button danger', 'Cancelling the change…']
      : FINISH[op],
    words = stuckWords(op, named);
  typedDialog('DRIVES', title, [el('p', '', words)], null, action, (_, pin) => drivesSent(op, { pin }, starting), {
    look
  });
}
function drivesProgress(p) {
  if (numeric(p.bytes_total) && p.bytes_total > 0 && numeric(p.bytes_done)) {
    const bar = el('progress', 'media-progress');
    bar.max = p.bytes_total;
    bar.value = Math.min(p.bytes_done, p.bytes_total);
    bar.setAttribute('aria-label', 'Done so far');
    const sizes = { done: bytes(p.bytes_done), total: bytes(p.bytes_total) };
    const said =
      numeric(p.files_total) && p.files_total > 0
        ? counted(
            p.files_total,
            {
              one: '{files} of {count} file, {done} of {total}',
              other: '{files} of {count} files, {done} of {total}'
            },
            { ...sizes, files: p.files_done }
          )
        : filled('{done} of {total}', sizes);
    return [bar, el('p', 'media-progress-said', said)];
  }
  if (numeric(p.percent)) {
    return [
      meter(p.percent),
      el('p', 'media-progress-said', filled('{percent} % done', { percent: Math.round(p.percent) }))
    ];
  }
  return [];
}
function drivesLocked() {
  if (state.controlError) {
    return [hint(codeLine(state.controlError))];
  }
  const pin = state.control?.access?.pin_set;
  return [
    hint(
      pin === false
        ? 'Changing your drives needs a PIN, and this server has none yet. To choose one, run setup again in a terminal on the server.'
        : 'Your drives are listed below. To change them, unlock with your PIN. NekoServer asks for it on every device, the server too.'
    ),
    pin === false ? el('span') : button('Unlock drives', drivesUnlock, 'button small')
  ];
}
function drivesSection(title, nodes) {
  const section = el('section', 'drive-section');
  section.append(el('h2', 'drive-section-title', title), ...nodes);
  return section;
}
/* Signed in: storage-state asked for when the page opens and every minute it stays open;
 * signed out: nothing of the last answer is kept. */
function drivesFollow(reach) {
  if (!reach.keep) {
    DRIVES.answer = null;
    DRIVES.asked = 0;
    DRIVES.lookTried = false;
    DRIVES.refused = null;
  } else if (reach.ask && (!DRIVES.asked || Date.now() - DRIVES.asked > DRIVES_AGAIN)) {
    void drivesState();
  }
}
/* The control service out of reach (E21): setup restarts it for a second or two in every
 * run, a Drives job's too. Signed out, nothing is kept; signed in, the last
 * answer is kept for when it is back, and while a job is at work the page still shows it
 * (its own looks go on through the gap); a new look waits until the service answers. */
function drivesReach(signed, controlError, working) {
  return { keep: signed, draw: signed && (!controlError || working), ask: signed && !controlError };
}
/* What is at the top of the page: the job, or why the disks are not shown yet. */
function drivesTop(signed, look, job) {
  if (!signed) {
    return drivesLocked();
  }
  const nodes = drivesOutcomeBox(job);
  if (DRIVES.refused) {
    nodes.push(
      longText(
        'reason',
        filled('NekoServer cannot scan your disks right now. {why}', { why: controlMessage(DRIVES.refused) })
      )
    );
  } else if (!look || DRIVES.looking) {
    nodes.push(hint(DRIVES.answer ? 'Scanning your disks…' : 'Asking your server…'));
  }
  return nodes;
}
function drivesGrid(rows, draw, title, none) {
  const grid = el('div', 'card-grid auto');
  grid.append(...rows.map(draw));
  return drivesSection(title, rows.length ? [grid] : [empty(none)]);
}
function renderDrives() {
  const s = state.status || {},
    reach = drivesReach(signedIn(), state.controlError, !!DRIVES.answer && jobWorking()),
    signed = reach.draw;
  drivesFollow(reach);
  const look = signed && DRIVES.answer?.look ? driveLook() : null;
  const job = storageJob(),
    busy = jobWorking();
  const nodes = drivesTop(signed, look, job),
    missing = mainDrivesAway(s);
  if (missing.length) {
    nodes.push(drivesGrid(missing, mainDriveAwayCard, 'Drives your server needs', ''));
  }
  const replaced = lostDrives().filter(row => row.state === 'replaced');
  if (replaced.length) {
    nodes.push(drivesGrid(replaced, replacedDriveCard, 'Replaced drives', ''));
  }
  const mirrors = list(s.arrays).filter(a => ['degraded', 'rebuilding'].includes(a.status));
  if (mirrors.length) {
    nodes.push(drivesGrid(mirrors, a => mirrorCard(a, look || {}, busy), 'A mirror lost a drive', ''));
  }
  const whole = list(s.arrays).filter(a => !mirrors.includes(a) && list(a.working).length > 1);
  if (whole.length) {
    nodes.push(drivesGrid(whole, wholeMirrorCard, 'Mirrors', ''));
  }
  nodes.push(drivesGrid(list(s.disks), d => driveDiskCard(d, look, busy, signed), 'Disks', 'No disks found yet.'));
  const away = list(look?.away).filter(row => typeof object(row).drive === 'string');
  if (away.length) {
    nodes.push(drivesGrid(away, row => awayDriveCard(row, busy), 'Not connected', ''));
  }
  // The last job's end is said on its kind's card too.
  const outcome = job.working ? null : driveOutcome(job),
    lastKind = text(object(job.result).kind);
  nodes.push(
    drivesGrid(
      list(s.data_kinds),
      k => kindCard(k, busy, signed, k.kind === lastKind ? outcome : null),
      'Where your files are stored',
      'Nothing found yet.'
    )
  );
  const kept = list(look?.kept).filter(row => typeof object(row).id === 'string');
  if (kept.length) {
    nodes.push(
      marked(
        drivesGrid(kept, row => keptCard(row, busy), 'Set-aside files', ''),
        'drives-kept'
      )
    );
  }
  // Found and not recorded by NekoServer (storage_jobs.py found_rows): information only, no button.
  const found = list(look?.found).filter(row => typeof object(row).words === 'string');
  if (found.length) {
    nodes.push(drivesGrid(found, foundCard, 'Files NekoServer does not use', ''));
  }
  if (signed) {
    const again = keyed(
      button('Scan for drives', () => void drivesLookNow(), 'button small secondary'),
      'drives-scan'
    );
    again.disabled = busy || !!DRIVES.looking;
    nodes.push(again);
  }
  put('drives-page', nodes);
}

/* ---------- a broken or missing drive ---------- */
/* The page about a drive that is gone (broken_drive.rs gives `lost_drives`): what to check
 * first, what was on it and which copies are known, and the way to a new drive and back to the
 * files. For the media drive and the Extra drives it asks for the work itself (lost_drive.py,
 * lost_files.py), with the PIN and the words typed; for the others it leads on to setup, the
 * Restore page, the recovery menu and Family Nest. Read without the PIN, as the alert is. */
const LOST_DRIVE_BUTTON = 'This drive is broken or lost…';
/* No new drive is put in from here: a network storage box, and a drive replaced already. */
const NO_NEW_DRIVE = ['nas', 'replaced'];
const LOST_BADGES = {
  array: ['fail', 'One of its drives stopped working'],
  replaced: ['neutral', 'Not in use any more']
};
const NOT_GONE =
  'This does not mean that your files are gone. A loose cable, or a drive that is switched off, looks the same.';
const FIRST_STEPS = [
  'Shut your server down. Check the drive’s cable and power, then start your server.',
  'If the drive is still not connected, try another cable or another port.'
];
const NOISES =
  'Does the drive make clicking noises, or does it hold something you have no other copy of? Then stop trying and keep the drive. A repair company may still be able to read it.';
const SEEN_NOT_OPENED = filled(
  'Your server sees this drive, but cannot open the files on it. If a restart does not help, run {command} and choose “{menu}”, then “{choice}”. The check changes nothing on the drive.',
  { command: technical(RECOVER_COMMAND), menu: MENU_DRIVES, choice: MENU_CHECK_DRIVE }
);
const NO_KNOWN_COPY = 'NekoServer knows of no copy of these files.';
const ASK_A_REPAIR_COMPANY = 'Before you give this drive up, ask a repair company whether the files on it can be read.';
const RECORDS_AWAY =
  'NekoServer cannot tell whether the USB backup drive or a Family Nest has a copy, because its records are on the Apps drive.';
/* What may still have what was added after the newest copy. */
const ADDED_SINCE = {
  photos: 'Photos added after the newest date are not in these copies. Phones may still have them.',
  cloud:
    'Files added or changed after the newest date are not in these copies. Computers that sync with Nextcloud may still have them.',
  other: 'Anything added after the newest date is not in these copies.'
};
const SERVER_COPY = {
  photos: 'The weekly photo copy on {drive} was last updated on {date}.',
  music: 'The newest nightly music backup on {drive} is from {date}.',
  apps: 'The newest nightly backup of the app settings on {drive} is from {date}.'
};
const MADE_MUSIC = 'The nightly music backup holds this folder only if you chose to back it up.';
const LOST_BACKUPS =
  'NekoServer cannot reach the backups on this drive. New backups start by themselves once a new drive is set up.';
const OWN_FILES =
  'NekoServer does not know what they were, and does not back them up by itself. If you chose their folder for a Family Nest, look there.';
const PAUSE_THE_SYNC =
  'On each computer that syncs with Nextcloud, pause the sync in the Nextcloud app’s menu, and copy its Nextcloud folder to another place. Start the sync again when setup is done.';
const NEW_DRIVE_STEPS = [
  'Connect a new drive. One at least as big as the old one is always big enough.',
  'Open a terminal on your server, go to the NekoServer folder you downloaded, and run the command below. Setup says that the old drive is not connected, and asks which drive to use instead.',
  'Setup never erases a drive. If the new drive is not ready for Linux yet, setup shows the command that prepares it. That command erases the drive you name in it, so compare the drive’s size first.'
];
const ONLY_MADE_STEPS = [
  'Open Media folders, and press Disconnect folder for each folder on this drive.',
  'Open Drives, and press Stop using this drive on its card.',
  'Connect a new drive, and press Scan for drives on the Drives page. The page says how your server can use it. It erases nothing before you type the words it shows and your PIN.'
];
const KEEP_OLD_DRIVE =
  'Only do this when the old drive is broken or lost for good. Keep the old drive as it is until you have your files back: do not erase or format it.';
const IN_THE_BOX =
  'This drive is in your network storage box, so NekoServer cannot replace it from here. Check that the box is on and connected to your network, and that it shows no fault of its own.';
const SPREAD =
  'Your server spreads the files of this drive over several drives without a second copy. It needs every one of them to open the files.';
const LOST_GUIDE = GUIDE_PAGES + 'RECOVERY.md#the-apps-drive-or-the-media-drive-broke';

function lostDrives() {
  return list(state.status?.lost_drives);
}
/* The drive of the settings that is gone now, by its id ("media_hdd", "d3"). */
function lostDrive(id) {
  return lostDrives().find(row => row.id === id && row.state !== 'replaced');
}
function openLostDrive(id) {
  showPlace(['broken', 'broken-' + id]);
}
/* The way to the page from the drive's own card. */
function lostDriveButton(row) {
  const open = keyed(
    button(LOST_DRIVE_BUTTON, () => openLostDrive(row.id)),
    'broken:' + row.id
  );
  open.setAttribute('aria-label', filled('{drive} is broken or lost…', { drive: text(row.name) }));
  const actions = el('div', 'update-actions');
  actions.append(open);
  return actions;
}
function lostDriveLink(id) {
  const row = lostDrive(id);
  return row ? [lostDriveButton(row)] : [];
}
function numbered(steps) {
  const rows = el('ol', 'media-next');
  rows.append(...steps.map(step => el('li', '', step)));
  return rows;
}
function goTo(label, route, key) {
  return keyed(
    button(label, () => (location.hash = '#' + route)),
    'broken-' + key
  );
}

/* ---- which drive it is ---- */
function lostDisks(row) {
  const disks = list(row.disks),
    nodes = disks.map(d => el('p', '', namedDrive(d)));
  if (!disks.length) {
    return [hint('NekoServer did not note the make and serial number of this drive, so it cannot name it.')];
  }
  if (disks.some(d => d.serial)) {
    nodes.push(hint('The serial number is printed on the drive’s label.'));
  }
  if (disks.some(d => d.case === true)) {
    nodes.push(hint(CASE_SERIAL));
  }
  return nodes;
}
function lostSince(row) {
  return row.state === 'replaced'
    ? filled('NekoServer stopped using this drive on {date}. If you still have it, keep it as it is.', {
        date: madeOn(row.replaced_at)
      })
    : filled('NekoServer noticed this {when}.', { when: ago(row.since) });
}
/* The harmless steps, before anything is said of a new drive. */
function lostFirst(row) {
  const nodes = [el('h4', '', 'First, check that it is really broken'), el('p', '', NOT_GONE), numbered(FIRST_STEPS)];
  if (list(row.disks).length && list(row.disks).every(d => d.answers === true)) {
    nodes.push(el('p', '', SEEN_NOT_OPENED));
  }
  nodes.push(
    el(
      'p',
      '',
      ['data_ssd', 'media_hdd'].includes(row.id)
        ? 'When the drive is connected again, your apps start by themselves, and you do not have to restore anything.'
        : 'When the drive is connected again, NekoServer uses it as before, and you do not have to restore anything.'
    ),
    hint(NOISES)
  );
  return nodes;
}

/* ---- what was on it ---- */
/* What the Restore page's own look found of a kind, once it was asked for here or there: the
 * only words about a backup that say it was looked at. */
function lookedAt(kind) {
  const found = restoreFound();
  if (!signedIn() || found.state !== 'done' || !Array.isArray(found.kinds)) {
    return null;
  }
  const places = list(list(found.kinds).find(k => k.kind === kind)?.places);
  return { at: found.at, usb: found.usb === true, places };
}
function lookedWords(kind) {
  const looked = lookedAt(kind);
  if (!looked) {
    return [];
  }
  const when = ago(looked.at),
    said = looked.places.map(p =>
      filled(
        p.place === 'usb'
          ? 'Checked {when}: the newest backup on the USB backup drive is from {date}.'
          : 'Checked {when}: the newest backup on the media drive is from {date}.',
        { when, date: text(p.date, 'a date NekoServer does not know') }
      )
    );
  if (looked.usb && !looked.places.some(p => p.place === 'usb')) {
    said.push(filled('Checked {when}: the USB backup drive holds no backup of these files.', { when }));
  }
  return said;
}
/* One copy as it is known from the backups' records: never said as looked at. */
function copyWords(kind, copy) {
  const named = {
    drive: text(copy.drive),
    date: numeric(copy.at) ? madeOn(copy.at) : 'a date NekoServer does not know',
    from: asGiven(text(copy.from))
  };
  const said = {
    server: SERVER_COPY[kind],
    usb:
      copy.here === true
        ? 'The weekly copy to the USB backup drive last finished on {date}. NekoServer has not looked on it yet.'
        : 'The weekly copy to the USB backup drive last finished on {date}. Connect that drive, so NekoServer can look on it.',
    nest: copy.from
      ? 'The Family Nest of {from} has a backup of this folder from {date}. It comes back over the internet, so it can take a day or more.'
      : 'A Family Nest has a backup of this folder from {date}. It comes back over the internet, so it can take a day or more.',
    cards: 'Your backup cards were last written on {date}. NekoServer cannot tell which of these files are on them.',
    old: 'An older copy, left by a move, is on {drive}. It was last changed on {date}.'
  }[copy.on];
  return filled(said, named);
}
function copiesList(kind, copies, reports) {
  const looked = lookedWords(kind),
    // Once the USB backup drive was looked at, its record says nothing more.
    known = copies.filter(c => c.on !== 'usb' || !lookedAt(kind)?.usb),
    said = [...looked, ...known.map(c => copyWords(kind, c))],
    nodes = [];
  if (said.length) {
    const rows = el('ul', 'media-next');
    rows.append(...said.map(words => el('li', '', words)));
    nodes.push(rows, hint(ADDED_SINCE[kind] || ADDED_SINCE.other));
  }
  if (!reports) {
    nodes.push(el('p', '', RECORDS_AWAY));
  } else if (!said.length) {
    nodes.push(
      el('p', '', ['photos', 'cloud'].includes(kind) ? sentences(NO_KNOWN_COPY, ASK_A_REPAIR_COMPANY) : NO_KNOWN_COPY)
    );
  }
  return nodes;
}
function lostPart(title, ...nodes) {
  const part = el('div', 'drive-old');
  part.append(el('h5', '', title), ...nodes);
  return part;
}
function lostKind(k, row) {
  const size = numeric(k.bytes)
    ? filled('{size}, measured {when}.', { size: bytes(k.bytes), when: ago(k.measured_at) })
    : 'NekoServer did not measure how big these files were.';
  const title = k.made
    ? filled('{kind} in {folder}', { kind: text(k.words), folder: technical(k.folder) })
    : text(k.words);
  return lostPart(
    title,
    ...(k.made ? [] : [hint(size)]),
    ...(k.kind === 'backups' ? [el('p', '', LOST_BACKUPS)] : copiesList(k.kind, list(k.copies), row.reports)),
    ...(k.made && k.kind === 'music' ? [hint(MADE_MUSIC)] : [])
  );
}
const APPS_NEED_IT = 'Your apps cannot run without this drive.';
const NAMES_ONLY =
  'NekoServer knows these dates from the names of the backups. It has not looked into them: the programs that do that are on the Apps drive.';
/* What comes back of each app when the apps drive is gone (broken_drive.rs apps_back). */
function appsBackTable(row) {
  const rows = el('ul', 'media-next');
  rows.append(
    ...list(row.apps_back).map(a =>
      el(
        'li',
        '',
        filled(
          numeric(a.at)
            ? '{app}: settings, logins and database from {date}, in the backup on {drive}.'
            : '{app}: NekoServer finds no backup of it on {drive}.',
          { app: text(a.app), date: madeOn(a.at), drive: text(a.drive) }
        )
      )
    )
  );
  return lostPart(
    'App settings and logins',
    rows,
    hint(ADDED_SINCE.other),
    hint(NAMES_ONLY),
    el('p', '', RECORDS_AWAY)
  );
}
function lostContents(row) {
  const nodes = [el('h4', '', 'What was on it, and what can come back')],
    names = words(row.apps),
    safe = list(row.safe).map(k => filled('{kind} ({drive})', { kind: text(k.words), drive: text(k.drive) }));
  nodes.push(...list(row.kinds).map(k => lostKind(k, row)));
  if (row.id === 'data_ssd') {
    nodes.push(el('p', '', APPS_NEED_IT), appsBackTable(row));
  } else if (names.length) {
    nodes.push(
      lostPart(
        'App settings and logins',
        hint(filled('Of {apps}.', { apps: listed(names) })),
        ...copiesList('apps', list(row.app_copies), row.reports)
      )
    );
  }
  nodes.push(lostPart('Files you put there yourself', el('p', '', OWN_FILES)));
  if (safe.length) {
    nodes.push(
      el('p', '', filled('These are not on this drive, so they are still there: {kinds}.', { kinds: listed(safe) }))
    );
  }
  return [...nodes, ...lookAtBackups(row)];
}
/* The Restore page's look, asked for from here: it reads the backups and changes nothing. That
 * page's program is on the apps drive. */
function lookAtBackups(row) {
  const kinds = list(row.kinds).map(k => k.kind);
  if (!row.reports || state.controlError || !(words(row.apps).length || kinds.some(k => RESTORE_WITH_FILES.has(k)))) {
    return [];
  }
  const look = keyed(
    button('Check these backups', () => void restoreAsk('look')),
    'broken-look:' + row.id
  );
  look.disabled = restoreWorking();
  const said = el('p', RESTORE.refused ? 'reason' : 'hint');
  said.setAttribute('role', 'status');
  said.textContent =
    RESTORE.refused || (restoreWorking() ? RESTORE_WORKING.look : 'NekoServer looks which backups it can read now.');
  const actions = el('div', 'update-actions');
  actions.append(look);
  return [said, actions];
}

/* ---- a new drive ---- */
/* Whether setup has to ask where the files or apps of this drive go now. A drive with only
 * folders the Media folders page made is given up on the dashboard. */
function setupReplaces(row) {
  return ['data_ssd', 'media_hdd'].includes(row.id) || words(row.apps).length > 0 || list(row.kinds).some(k => !k.made);
}
function olderCopy(row) {
  return list(row.kinds).some(k => list(k.copies).some(c => c.on === 'old'));
}
/* An Extra drive's files may still be on another drive, from before a move. */
function quickerWay(row) {
  if (['data_ssd', 'media_hdd'].includes(row.id) || !olderCopy(row)) {
    return [];
  }
  return [
    el(
      'p',
      '',
      'There may be a quicker way: your server still has an older copy, left by a move. On the Drives page, the card of these files offers to use it again.'
    ),
    goTo('Open Drives', 'drives', 'drives')
  ];
}
/* Whether the new drive is put in from this page (lost_drive.py): never for the apps drive, which
 * holds that program, nor for a drive with apps' settings on it. */
function replacedHere(row) {
  return row.id !== 'data_ssd' && !NO_NEW_DRIVE.includes(row.state) && !words(row.apps).length && setupReplaces(row);
}
function lostNewDrive(row) {
  const nodes = [el('h4', '', 'Put in a new drive'), el('p', '', KEEP_OLD_DRIVE)];
  if (!setupReplaces(row)) {
    const actions = el('div', 'update-actions');
    actions.append(goTo('Open Media folders', 'media', 'media'), goTo('Open Drives', 'drives', 'drives'));
    return [...nodes, numbered(ONLY_MADE_STEPS), actions];
  }
  if (replacedHere(row)) {
    return [...nodes, ...quickerWay(row), ...newDriveHere(row)];
  }
  const names = words(row.apps),
    [connect, run, prepare] = NEW_DRIVE_STEPS,
    synced = names.includes('Nextcloud') || list(row.kinds).some(k => k.kind === 'cloud');
  nodes.push(...quickerWay(row));
  nodes.push(
    numbered([
      connect,
      ...(synced ? [PAUSE_THE_SYNC] : []),
      ...(names.includes('Immich') ? ['You use Immich, so read the guide below before you run setup.'] : []),
      run,
      prepare
    ]),
    commandBox(SETUP_COMMAND)
  );
  return nodes;
}

/* ---- a new drive, put in from here ---- */
/* What is chosen for each kind of files: the key of a backup (copyKey), or '' to bring them back
 * later. A kind not in it takes the newest backup. */
const LOST = { chosen: {} };
const LATER = '';
/* The kinds that come back by themselves: the backups start anew, and a folder of the Media
 * folders page is only made again. */
function lostFileKinds(row) {
  return list(row.kinds).filter(k => !k.made && k.kind !== 'backups');
}
function copyKey(copy) {
  return joined([copy.on, copy.id, copy.nest, copy.snapshot]);
}
/* The backups files of a kind can come back from now: those the last look read, the nightly music
 * backup, and what a Family Nest lists. The newest first: [{copy, at, words}]. */
function copyOptions(k) {
  const looked = list(lookedAt(k.kind)?.places).flatMap(p =>
    list(p.backups).map((b, i) => ({
      copy: { on: 'backup', id: text(b.id) },
      // The look gives dates as words, and only the newest of a place has one here.
      at: i ? 0 : Date.parse(text(p.date).slice(0, 16).replace(' ', 'T')) / 1000 || 0,
      words: filled(p.place === 'usb' ? 'USB backup drive: {backup}' : 'Media drive: {backup}', {
        backup: text(b.words)
      })
    }))
  );
  const known = list(k.copies).flatMap(c => {
    if (c.on === 'nest' && c.snapshot) {
      const from = c.from ? filled('Family Nest of {from}', { from: asGiven(text(c.from)) }) : 'Family Nest';
      return [
        {
          copy: { on: 'nest', nest: text(c.nest), snapshot: text(c.snapshot) },
          at: Number(c.at) || 0,
          words: filled('{nest}: backup from {date}', { nest: from, date: madeOn(c.at) })
        }
      ];
    }
    if (c.on === 'server' && k.kind === 'music') {
      return [
        {
          copy: { on: 'backup', id: 'hdd:newest' },
          at: Number(c.at) || 0,
          words: filled('Nightly music backup from {date}', { date: madeOn(c.at) })
        }
      ];
    }
    return [];
  });
  return [...looked, ...known].sort((a, b) => b.at - a.at);
}
function chosenCopy(k) {
  const options = copyOptions(k),
    wanted = LOST.chosen[k.kind];
  return wanted === LATER ? null : options.find(o => copyKey(o.copy) === wanted) || options[0] || null;
}
/* "Choose another backup" for one kind of files. `changed`: what to do once another one is chosen. */
function copyChoice(k, changed) {
  const options = copyOptions(k),
    pick = keyed(el('select'), 'broken-copy:' + k.kind),
    field = el('label', 'field', filled('{kind} come back from', { kind: text(k.words) }));
  for (const [value, words] of [
    ...options.map(o => [copyKey(o.copy), o.words]),
    [LATER, 'No backup now. I will bring them back later.']
  ]) {
    const option = el('option', '', words);
    option.value = value;
    pick.append(option);
  }
  const now = chosenCopy(k);
  pick.value = now ? copyKey(now.copy) : LATER;
  pick.addEventListener('change', () => {
    LOST.chosen[k.kind] = pick.value;
    changed();
  });
  field.append(pick);
  return field;
}
/* Which backup each kind comes back from, before the drive is erased. */
function backupChoices(row) {
  return lostFileKinds(row).flatMap(k => {
    if (copyOptions(k).length) {
      return [copyChoice(k, () => withFocus(renderBroken))];
    }
    const usb = list(k.copies).find(c => c.on === 'usb');
    return usb && !lookedAt(k.kind)?.usb
      ? [
          el(
            'p',
            '',
            filled(
              '{kind}: the weekly copy to the USB backup drive last finished on {date}. Connect that drive and press Check these backups, so NekoServer can see what is on it. You can also bring these files back later: this page stays.',
              { kind: text(k.words), date: madeOn(usb.at) }
            )
          )
        ]
      : [];
  });
}
/* The size the new drive needs: what may come back, 5 GB or 5% of the drive that stays free, and
 * what a filesystem takes for itself; or what setup asks of a media drive (lost_drive.py works it
 * out again from the backups themselves, disk_for and smallest). */
const KEPT_FREE = 5.4e9;
const KEPT_SHARE = 0.05;
const FILESYSTEM_TAKES = 1.07;
const LEAST_MEDIA_DRIVE = 58e9;
function roomNeeded(row) {
  const back = lostFileKinds(row)
    .filter(k => list(k.copies).length || copyOptions(k).length)
    .reduce((sum, k) => sum + (Number(k.bytes) || 0), 0);
  const disk = back ? Math.max(back + KEPT_FREE, back / (1 - KEPT_SHARE)) * FILESYSTEM_TAKES : 0;
  return Math.max(disk, row.id === 'media_hdd' ? LEAST_MEDIA_DRIVE : 0);
}
function newDriveHere(row) {
  const room = roomNeeded(row),
    signed = signedIn() && !state.controlError,
    nodes = [
      el(
        'p',
        '',
        room
          ? filled('Connect a new drive with at least {size} of room, then press Scan for drives.', {
              size: bytes(room)
            })
          : 'Connect a new drive, then press Scan for drives.'
      )
    ];
  if (!signed) {
    return [...nodes, ...drivesLocked()];
  }
  const busy = jobWorking() || !!DRIVES.looking,
    scan = keyed(
      button('Scan for drives', () => void drivesLookNow(), 'button small secondary'),
      'broken-scan:' + row.id
    ),
    free = list(state.status?.disks).filter(d => text(d.role, 'none') === 'none'),
    looked = list(driveLook().disks);
  scan.disabled = busy;
  nodes.push(scan, ...backupChoices(row));
  for (const d of free) {
    nodes.push(
      newDiskCard(
        row,
        d,
        looked.find(l => l.by_id === d.by_id),
        busy
      )
    );
  }
  if (!free.length) {
    nodes.push(hint('Your server sees no disk that is not in use.'));
  }
  return nodes;
}
/* One disk that is not in use: what is on it, and the button that makes it the new drive. */
function newDiskCard(row, d, looked, busy) {
  const card = el('div', 'drive-old');
  card.append(el('h5', '', diskLine(d)));
  if (d.serial) {
    const serial = el('p', 'drive-serial');
    serial.append(...filledNodes('Serial number {serial}', { serial: technical(d.serial) }));
    card.append(serial);
  }
  if (!looked) {
    card.append(hint('NekoServer has not scanned this disk yet. Press Scan for drives to see how you can use it.'));
    return card;
  }
  if (looked.refused) {
    card.append(hint(text(object(looked.refused).words, 'You cannot use this disk right now.')));
    return card;
  }
  card.append(
    hint(
      lookedBlank(looked)
        ? 'This disk is blank.'
        : filled('What is on it now: {on_it}.', { on_it: text(looked.on_it, 'nothing NekoServer can read') })
    )
  );
  const back = lostFileKinds(row).filter(chosenCopy),
    label = back.length ? 'Erase it and restore my files' : 'Erase it and use it without restoring yet',
    go = keyed(
      button(label, () => replaceLost(row, looked), 'button small danger'),
      'broken-replace:' + d.by_id
    );
  go.setAttribute('aria-label', joined([label, diskLine(d)]));
  go.disabled = busy;
  const actions = el('div', 'update-actions');
  actions.append(go);
  card.append(actions);
  return card;
}
const LOST_FOR_GOOD = 'The old drive is broken or lost for good.';
const OLD_ONE_LEFT_ALONE =
  'The old drive is not used any more, even if you connect it again. NekoServer changes nothing on it.';
const NOT_ENCRYPTED = 'I understand that the new drive will not be encrypted.';
/* The confirmation: what is erased, what comes back, and what becomes of the old drive. */
function replaceLost(row, disk) {
  const back = lostFileKinds(row).filter(chosenCopy),
    copies = Object.fromEntries(back.map(k => [k.kind, chosenCopy(k).copy])),
    from = [...new Set(back.map(k => chosenCopy(k).copy))],
    said = [];
  if (back.length) {
    said.push(filled('Then NekoServer brings back {kinds}.', { kinds: listed(back.map(k => text(k.words))) }));
  }
  if (from.some(copy => text(copy.id).startsWith('usb:'))) {
    said.push('Keep the USB backup drive connected until your files are back.');
  }
  if (from.some(copy => copy.on === 'nest')) {
    said.push('Files from a Family Nest come over the internet, so that can take a day or more.');
  }
  said.push(OLD_ONE_LEFT_ALONE);
  if (list(row.disks).length > 1) {
    said.push('The new drive is one drive, not a mirror. You can add a second drive to it later.');
  }
  const body = {
    place: row.id === 'media_hdd' ? 'media' : row.id,
    uuid: row.uuid,
    disk: disk.by_id,
    serial: disk.serial,
    size_bytes: disk.size_bytes,
    copies,
    gone_ok: true,
    ...(row.encrypted ? { plain_ok: true } : {}),
    ...(disk.replaced ? { replaced_ok: true } : {})
  };
  eraseDialog(
    disk,
    filled('Permanently erase {disk}, {size}, and use it as the new {drive}?', {
      disk: text(disk.model) ? asGiven(disk.model) : 'this disk',
      size: bytes(disk.size_bytes),
      drive: text(row.name)
    }),
    back.length ? 'Erase and restore' : 'Erase and use it',
    (confirm, pin) => drivesSent('drive-replace-lost', { ...body, confirm, pin }, 'Erasing and preparing the drive…'),
    said,
    [LOST_FOR_GOOD, ...(row.encrypted ? [NOT_ENCRYPTED] : []), ...(disk.replaced ? [REPLACED_MAY_GO] : [])]
  );
}

/* ---- the files coming back ---- */
/* The list of what comes back after a drive was replaced (restoring_list.py): the newer of
 * storage-state's answer and /api/status's. */
function restoringList() {
  const answer = object(DRIVES.answer);
  return object('restoring' in answer ? answer.restoring : state.status?.restoring);
}
const FILES_WAIT = {
  photos: 'Immich cannot start before its photos are back. That is expected.',
  cloud:
    'Nextcloud stays closed until its files are back, so your family’s computers do not take the empty server for deleted files.'
};
const START_WITHOUT = 'Start Nextcloud without these files';
/* How far one line is: [badge state, badge words]. */
function restoringState(line, working) {
  return {
    waiting: line.copy ? ['neutral', working ? 'Next' : 'Waiting'] : ['warning', 'No backup chosen yet'],
    copying: working ? ['starting', 'Restoring'] : ['neutral', 'Waiting'],
    placed: working ? ['starting', 'Telling the app'] : ['warning', 'Setup not finished'],
    done: ['pass', 'Back'],
    failed: ['fail', 'Not back yet']
  }[line.state];
}
function restoringLine(line, job) {
  const working = job.working === true,
    part = el('div', 'drive-old'),
    back = line.state === 'done',
    lost = lostDrives()
      .flatMap(row => list(row.kinds))
      .find(k => k.kind === line.kind && !k.made) || { kind: line.kind, words: line.words, copies: [] };
  part.append(cardHeading(text(line.words), badge(...(restoringState(line, working) || []))));
  if (line.state === 'copying' && working) {
    part.append(...drivesProgress(object(job.progress)));
  }
  if (!back && FILES_WAIT[line.kind]) {
    part.append(hint(FILES_WAIT[line.kind]));
  }
  if (line.message) {
    part.append(longText('', text(line.message)));
  }
  if (line.advice) {
    part.append(longText('hint', text(line.advice)));
  }
  part.append(...namesLeftOut(line));
  if (!back && !working && signedIn()) {
    part.append(...restoringActions(line, lost, job.unfinished === true));
  }
  return part;
}
/* The files that did not come back, by name: only the server's answer behind the PIN has them. */
function namesLeftOut(line) {
  const names = words(object(object(DRIVES.answer).not_restored)[line.kind]);
  if (!names.length) {
    return line.left_out ? [hint('Unlock with your PIN to see which files are missing.')] : [];
  }
  const box = el('details'),
    rows = el('ul', 'media-next');
  rows.append(...names.map(name => el('li', '', asGiven(name))));
  box.append(el('summary', '', 'Show the files that are missing'), rows);
  return [box];
}
function restoringActions(line, lost, busy) {
  const actions = el('div', 'update-actions'),
    nodes = [],
    placed = line.state === 'placed',
    options = placed ? [] : copyOptions(lost);
  if (options.length) {
    nodes.push(copyChoice(lost, () => withFocus(renderBroken)));
  }
  const chosen = options.length ? chosenCopy(lost) : null;
  if (chosen || line.copy || placed) {
    const go = keyed(
      button(
        line.state === 'failed' || placed ? 'Retry' : 'Restore these files',
        () =>
          void drivesChange(
            'lost-files-restore',
            { kind: line.kind, ...(chosen ? { copy: chosen.copy } : {}) },
            'Restoring your files…'
          )
      ),
      'broken-again:' + line.kind
    );
    go.disabled = busy;
    actions.append(go);
  } else {
    nodes.push(hint('Connect the drive with the backup, then press Check these backups.'));
  }
  if (line.kind === 'cloud' && !placed) {
    const without = keyed(button(START_WITHOUT, startCloudWithout, 'button small danger'), 'broken-without');
    without.disabled = busy;
    actions.append(without);
  }
  return [...nodes, actions];
}
function startCloudWithout() {
  typedDialog(
    'NEXTCLOUD',
    'Start Nextcloud without its files?',
    [
      'Nextcloud then opens with no files. NekoServer does not bring back the files that were on the lost drive any more.',
      'A computer that syncs with Nextcloud may delete its own copies when it sees that the server has none. NekoServer tells those computers to keep their files, but a computer’s copy may be the newest one you have.',
      'So first pause the sync on each computer, in the Nextcloud app’s menu, and copy its Nextcloud folder to another place.'
    ].map(line => el('p', '', line)),
    null,
    START_WITHOUT,
    (_, pin) => drivesSent('cloud-without-files', { pin }, 'Starting Nextcloud…')
  );
}
/* What comes back, line by line, after a drive was replaced from this page. */
function restoringCard() {
  const saved = restoringList(),
    lines = list(saved.lines);
  if (saved.unreadable === true) {
    return [restoringUnreadable()];
  }
  if (!lines.length) {
    return [];
  }
  const card = el('article', 'card drive-mirror'),
    job = storageJob(),
    all = lines.every(line => line.state === 'done');
  card.id = 'broken-restoring';
  card.append(
    cardHeading(
      all ? 'Your new drive is ready' : 'Your files are coming back',
      badge(...(all ? ['pass', 'Done'] : [job.working ? 'starting' : 'warning', job.working ? 'Working' : 'Waiting']))
    ),
    ...lines.map(line => restoringLine(line, job))
  );
  if (!job.working) {
    const kinds = lines.filter(line => ['waiting', 'failed'].includes(line.state));
    card.append(...lookAtBackups({ id: 'restoring', reports: true, apps: [], kinds }));
  }
  if (all) {
    card.append(
      hint('There is no backup on the new drive yet. New backups start by themselves at their next scheduled time.'),
      goTo('Open Backups', 'backups', 'backups')
    );
  } else {
    card.append(
      hint('You can close this page. The restore carries on, also after a restart, and this page shows how far it is.')
    );
  }
  return [card];
}
/* The list is damaged: Nextcloud stays closed, and only this opens it again. */
function restoringUnreadable() {
  const card = el('article', 'card drive-mirror'),
    actions = el('div', 'update-actions');
  card.id = 'broken-restoring';
  actions.append(keyed(button(START_WITHOUT, startCloudWithout, 'button small danger'), 'broken-without'));
  card.append(
    cardHeading('NekoServer cannot tell which files are back', badge('warning', 'Not known')),
    el(
      'p',
      '',
      'Its list of the files that come back after a lost drive is damaged. Nextcloud stays closed to be safe. If its files are back, or you do not need them, you can start it.'
    ),
    ...(signedIn() ? [actions] : drivesLocked())
  );
  return card;
}

/* ---- the files back ---- */
/* The Restore page with this kind chosen. */
function openRestore(what) {
  Object.assign(RESTORE.form, newRestoreForm(), { what });
  location.hash = '#restore';
}
function restoreStep(label, what) {
  return keyed(
    button(label, () => openRestore(what)),
    'broken-restore:' + what
  );
}
const RECOVERY_STEPS = {
  photos:
    'Photos: run the command below. Choose “Restore something from a backup”, then “Photos and videos (Immich)”. When the photos are copied, the menu shows the command that puts them into Immich’s library. Run it, then run setup again. Immich may not start before its photos are back.',
  music:
    'Music: run the command below. Choose “Restore something from a backup”, then “Music files, from the nightly music backup”. The menu then shows the command that puts the music back into your library.',
  cards: filled('Backup cards: run the command below. Choose “Restore something from a backup”, then “{choice}”.', {
    choice: 'From backup cards'
  })
};
/* With the apps drive gone, two apps come back in a way of their own. */
const OWN_WAY_BACK = {
  Immich: 'Immich: your photos show again once its database copy is loaded. The guide below has the steps.',
  Nextcloud: 'Nextcloud: when setup finds its backup, it asks whether to bring Nextcloud back. Answer yes.'
};
/* Backup cards are named here and restored by the recovery menu. */
function cardsRestore(row) {
  return list(row.kinds).some(k => list(k.copies).some(c => c.on === 'cards'))
    ? [numbered([RECOVERY_STEPS.cards]), commandBox(installer(true) || RECOVER_COMMAND)]
    : [];
}
function lostRestore(row) {
  const kinds = list(row.kinds),
    has = kind => kinds.some(k => k.kind === kind && (list(k.copies).length || lookedAt(kind)?.places.length)),
    from = on => kinds.some(k => list(k.copies).some(c => c.on === on)),
    // Without the apps drive no record says whether there is a backup of them.
    apps = words(row.apps).length > 0 && (!row.reports || list(row.app_copies).length > 0),
    menu = [has('photos') && 'photos', has('music') && 'music', from('cards') && 'cards'].filter(Boolean),
    actions = el('div', 'update-actions'),
    nodes = [el('h4', '', 'Get your files back')];
  if (row.state !== 'replaced') {
    nodes.push(
      el(
        'p',
        '',
        row.state === 'nas'
          ? 'Do this only when the drive in the box cannot be used again.'
          : 'Do this once the new drive is set up. This page keeps these steps for 30 days after that.'
      )
    );
  }
  if (menu.length) {
    nodes.push(numbered(menu.map(step => RECOVERY_STEPS[step])), commandBox(installer(true) || RECOVER_COMMAND));
  }
  if (has('cloud')) {
    nodes.push(
      el(
        'p',
        '',
        'Nextcloud files: let your computers finish syncing first. Then open Restore. It copies the files into a new folder and says how to put them back.'
      )
    );
    actions.append(restoreStep('Restore Nextcloud files', 'cloud'));
  }
  if (apps) {
    nodes.push(
      el('p', '', 'App settings and logins: Restore copies them into a new folder and says how to put them back.')
    );
    actions.append(restoreStep('Restore app settings', 'apps'));
  }
  if (row.id === 'data_ssd') {
    nodes.push(...words(row.apps).flatMap(app => (OWN_WAY_BACK[app] ? [el('p', '', OWN_WAY_BACK[app])] : [])));
    actions.append(restoreStep('Restore app passwords', 'passwords'));
  }
  if (from('nest')) {
    nodes.push(el('p', '', 'From a Family Nest: open the Family Nest page, and use its Restore files card.'));
    actions.append(goTo('Open Family Nest', 'nest', 'nest'));
  }
  nodes.push(...(actions.children.length ? [actions] : []));
  if (!menu.length && !actions.children.length) {
    nodes.push(el('p', '', 'NekoServer knows of no backup to restore here.'));
  }
  nodes.push(
    hint('A restore never replaces a file you have now. New backups start by themselves at their next scheduled time.')
  );
  return nodes;
}

/* ---- the page ---- */
function lostDriveCard(row) {
  const card = el('article', 'card drive-mirror'),
    replaced = row.state === 'replaced',
    title = replaced
      ? filled('Bring back what was on the old drive ({drive})', { drive: text(row.name) })
      : filled(row.state === 'array' ? '{drive} cannot be read' : '{drive} is not connected', {
          drive: text(row.name)
        });
  // Two rows can have one name: the drive replaced, and the new one gone too.
  card.id = 'broken-' + (replaced ? 'replaced-' : '') + row.id;
  card.append(
    cardHeading(title, badge(...(LOST_BADGES[row.state] || DRIVE_AWAY.missing))),
    ...lostDisks(row),
    hint(lostSince(row))
  );
  if (row.state === 'array') {
    card.append(el('p', '', SPREAD));
  }
  if (row.state === 'nas') {
    card.append(el('p', '', IN_THE_BOX));
  } else if (!replaced) {
    card.append(...lostFirst(row));
  }
  card.append(
    ...lostContents(row),
    ...(NO_NEW_DRIVE.includes(row.state) ? [] : lostNewDrive(row)),
    ...(replacedHere(row) ? cardsRestore(row) : lostRestore(row))
  );
  card.append(outsideLink(READ_GUIDE, LOST_GUIDE));
  return card;
}
/* What else a person may come here with: a mirror's drive, a drive that still works, the USB
 * backup drive. */
function otherBrokenDrives(s) {
  const cards = [],
    said = (title, words, action) => {
      const card = el('article', 'card drive-mirror');
      card.append(el('h3', '', title), el('p', '', words), action);
      cards.push(card);
    };
  for (const a of list(s.arrays).filter(a => a.status === 'degraded' && a.no_copies !== true)) {
    said(
      arrayShown(a),
      'One drive of this mirror stopped working. Your files are still there, on the drives that work. The Drives page says which drive to replace.',
      goTo('Open Drives', 'drives', 'drives')
    );
  }
  for (const d of list(s.storage).filter(d => d.status === 'mounted' && object(d.smart).status === 'fail')) {
    said(
      filled('{drive} is failing', { drive: text(d.name) }),
      'This drive still works, but it is failing. Copy your files off it now.',
      keyed(
        button('View guide', () => showGuide('health')),
        'broken-guide:' + d.id
      )
    );
  }
  if (list(s.backups).some(job => job.id === 'external' && job.status !== 'disabled')) {
    said(
      'Did your USB backup drive break?',
      'Your files on the server are not affected. Only the copies on that drive are gone. The guide says how to use another USB drive, under “Another USB drive”.',
      outsideLink(READ_GUIDE, GUIDE_PAGES + 'STORAGE.md')
    );
  }
  return cards;
}
function renderBroken() {
  if (!state.status) {
    put('broken-page', [empty('Waiting for your server’s status.')]);
    return;
  }
  drivesFollow(drivesReach(signedIn(), state.controlError, !!DRIVES.answer && jobWorking()));
  const restoring = restoringCard(),
    // Once its files come back from here, the steps to do it by hand are not said beside them.
    rows = lostDrives().filter(row => row.state !== 'replaced' || !restoring.length),
    gone = rows.filter(row => row.state !== 'replaced');
  const nodes = rows.map(lostDriveCard);
  if (gone.length > 1) {
    nodes.unshift(
      hint('More than one drive is not connected. Check their cables first. Then begin with the first one below.')
    );
  }
  if (!rows.length && !restoring.length) {
    nodes.push(empty('Every drive that holds your files is connected. There is nothing to do here.'));
  }
  const job = signedIn() ? drivesOutcomeBox(storageJob()) : [];
  put('broken-page', [
    ...(rows.length || restoring.length ? job : []),
    ...restoring,
    ...nodes,
    ...otherBrokenDrives(state.status)
  ]);
}

/* ---------- add apps ---------- */
/* The Add apps page: setup's first page as the server lists it (collect.rs add_apps),
 * each part with whether it is here, and the add at work or the last one. The ticks
 * chosen before Add are kept here until the page is reloaded (a Try again then starts
 * with the tick its last add had); `asked` is the reading an
 * add was started on, so its buttons stay off until a reading shows it at work. */
const ADD = { choices: {}, asked: null };
const ADD_BADGES = {
  installed: ['pass', 'Installed'],
  needs_you: ['needs_setup', 'Action required'],
  unfinished: ['needs_setup', 'Stopped half way'],
  remove_unfinished: ['needs_setup', 'Stopped half way'],
  addable: ['neutral', 'Not added'],
  card: ['neutral', 'Not added'],
  terminal: ['neutral', 'Add it in setup'],
  needs_first: ['neutral', 'Not yet available'],
  not_here: ['neutral', 'Not on this server']
};
/* Tailscale's own word for a server signed in and connected (its BackendState, passed on
 * unchanged by the collector): Tailscale's format, not NekoServer's words. */
const TAILSCALE_RUNNING = 'Running';
const TAILSCALE_SIGN_IN = filled(
  'Your server is not signed in to Tailscale. To sign it in, run  {command}  on the server and open the link it prints.',
  { command: technical(TAILSCALE_UP_COMMAND) }
);
/* Said on a part's Add while the reading has the "Your server is low on memory" alert (collect.rs
 * memory-pressure): an add on a server already short of memory can stall it for long. */
const SHORT_OF_MEMORY =
  'Your server is low on memory right now (the alert "Your server is low on memory"). Adding an app now can freeze your server for a long time, and the add can fail. Free some memory first, or restart your server. The Processes page shows what uses the memory.';
/* What one part's card says and offers: its badge, the lines under it and its button (Add,
 * Try again, or the card on Your apps that adds it), or none. `s`: the reading (the
 * download VPN's own switch, and Tailscale's sign-in); `busy`: an add is at work. */
function addCard(item, s = {}, busy = false) {
  let state = text(item.state, 'unknown');
  if (item.id === 'download_vpn' && s.download_vpn?.on === true) {
    state = 'installed';
  }
  const [badgeState, label] = ADD_BADGES[state] || ['neutral', 'Unknown'];
  const lines = [text(item.explanation)];
  if (text(item.small)) lines.push(text(item.small));
  if (text(item.requires) && state !== 'installed') lines.push(filled('Needs: {what}', { what: text(item.requires) }));
  const links = [];
  const offer = addOffer(item, state, busy);
  const action = offer.action;
  lines.push(...offer.lines);
  if (action?.kind === 'add' && list(s.alerts).some(a => text(a?.id) === 'memory-pressure')) {
    lines.push(SHORT_OF_MEMORY);
  }
  if (
    item.id === 'family_nest' &&
    state !== 'installed' &&
    s.tailscale &&
    text(s.tailscale.state) !== TAILSCALE_RUNNING
  ) {
    lines.push(TAILSCALE_SIGN_IN);
    links.push({ label: 'Tailscale machines', url: TAILSCALE_MACHINES });
  }
  lines.push(...keptLines(item));
  const choice = addChoice(item, action, s.add_apps?.job);
  const remove = removeOffer(item, state, busy);
  return { state, badge: badgeState, label, lines: lines.filter(Boolean), action, remove, choice, links };
}
/* Of an app that was removed (collect.rs "kept"): its data is still here, and where. */
function keptLines(item) {
  if (item.kept !== true) return [];
  return [
    'Its data is still on your server. If you add it again, it finds its settings and files.',
    ...folderLines(item)
  ];
}
/* The folders of an app that stay when it is removed, one line each. */
function folderLines(item) {
  return list(object(item.removal).folders).map(f =>
    filled('{what}: {folder}', { what: text(f?.what), folder: technical(text(f?.path)) })
  );
}
/* The states of a part that has something to remove. */
const REMOVABLE = ['installed', 'needs_you', 'unfinished'];
/* The button that removes an app and keeps its data, for the parts that are apps (the server
 * sends their `removal`, remove_apps.py); null for every other part. After a removal that
 * did not finish, it is the card's Retry. */
function removeOffer(item, state, busy) {
  if (!item.removal || typeof item.removal !== 'object') return null;
  if (state === 'remove_unfinished') return { label: 'Retry', spoken: 'Retry removing {app}', disabled: busy };
  return REMOVABLE.includes(state) ? { label: 'Remove', spoken: 'Remove {app}', disabled: busy } : null;
}
/* What a part whose setup stopped half way says, and the button that finishes it: `retry`,
   or its own way when this page does not add it (`retry` is null). */
function unfinishedOffer(item, retry, yourApps) {
  const lines = [
    text(item.reason)
      ? filled('It is switched on, but its setup stopped half way: {why}', { why: text(item.reason) })
      : 'It is switched on, but its setup stopped half way.'
  ];
  if (retry) {
    return { lines, action: retry };
  }
  if (text(item.way) === 'card') {
    lines.push(
      text(item.title)
        ? filled('To finish it, use the {app} card on Apps.', { app: asGiven(text(item.title)) })
        : 'To finish it, use its card on Apps.'
    );
    return { lines, action: yourApps };
  }
  lines.push(
    filled('To finish it, run setup again in a terminal on the server: {command}', {
      command: technical(SETUP_COMMAND)
    })
  );
  return { lines, action: null };
}
/* What a part in this state says about itself and which button it offers, if any. */
function addOffer(item, state, busy) {
  const lines = [];
  let action = null;
  // Only the parts the control service adds come with way "add" (shared.json
  // add_apps.items; the collector gives every other part its own way): only they get an
  // Add or Try again button.
  const added = text(item.way) === 'add';
  const add = again =>
    added ? { kind: 'add', again, label: again ? 'Retry' : 'Add', disabled: busy, words: '' } : null;
  const yourApps = { kind: 'open', label: 'Open Apps', href: '#apps', disabled: false };
  if (state === 'needs_you') {
    lines.push(filled('Still to do: {what}.', { what: withoutStop(text(item.reason, 'something only you can do')) }));
    // Once that is done, Retry finishes it from here.
    action = add(true);
  } else if (state === 'unfinished') {
    return unfinishedOffer(item, add(true), yourApps);
  } else if (state === 'remove_unfinished') {
    lines.push(
      text(item.reason)
        ? filled('Removing it stopped half way: {why}', { why: text(item.reason) })
        : 'Removing it stopped half way.'
    );
  } else if (state === 'not_here') {
    lines.push(
      filled('You can’t add it on this server: {why}.', {
        why: withoutStop(text(item.reason, 'your server can’t run it'))
      })
    );
  } else if (state === 'terminal') {
    lines.push(
      text(item.why, 'Setup needs something only you can give, so you add it in a terminal.'),
      filled('To add it, run  {command}  on the server and switch it on on the first page.', {
        command: technical(SETUP_COMMAND)
      })
    );
  } else if (state === 'card') {
    lines.push(text(item.why));
    action = yourApps;
  } else if (state === 'needs_first') {
    lines.push(filled('You can add it once this is on: {what}.', { what: text(item.reason) }));
  } else if (state === 'addable') {
    action = add(false);
  }
  return { lines, action };
}
/* What the page of a part that is switched off shows: where to add it. That is the Add apps
 * page while it has a button for the part (`onAddApps`), and otherwise setup (`inSetup`). */
function switchedOff(id, onAddApps, inSetup) {
  const item = list(object(state.status?.add_apps).items).find(i => i.id === id);
  if (!item || addOffer(item, text(item.state), false).action?.kind !== 'add') {
    return [empty(inSetup)];
  }
  const open = el('a', 'button small secondary', 'Open Add apps');
  open.href = '#add';
  return [empty(onAddApps), open];
}
/* The tick an Add or Try again comes with, for a part that has one; null otherwise. A Try
 * again starts with the tick the last add of it was started with (the server's record,
 * `job`), so a reload never puts back a tick the person took off. */
function addChoice(item, action, job) {
  if (action?.kind !== 'add' || !item.choice || typeof item.choice !== 'object') return null;
  const again = action.again === true && text(job?.item) === text(item.id) && typeof job?.choice === 'boolean';
  return { ...item.choice, start: again ? job.choice : item.choice.default !== false };
}
/* What the add at work, or the last one, shows: a heading, the step setup is on with a
 * share for the bar while it runs, what it said at the end, and the last lines of its log.
 * Null with nothing to show. */
function addProgress(job) {
  if (!job || typeof job !== 'object') return null;
  const removing = text(job.action) === 'remove';
  const headings = removing ? REMOVE_HEADINGS : ADD_HEADINGS;
  const title = text(job.title, 'the app');
  const status = text(job.status);
  const said = words(job.said);
  const shown = {
    status,
    heading: '',
    step: null,
    percent: null,
    lines: said,
    log: words(job.log),
    links: list(job.links).filter(l => text(l?.url).startsWith('https://')),
    guide: text(job.guide),
    bar: removing ? 'Removal progress' : 'Add progress'
  };
  if (status === 'running') {
    const step = object(job.step);
    shown.heading = filled(headings.running, { app: asGiven(title) });
    if (numeric(step.index) && numeric(step.count) && step.count > 0) {
      const at = Math.min(step.index, step.count);
      shown.step = filled('Step {at} of {count}: {step}', {
        at,
        count: step.count,
        step: text(step.title, 'setting up')
      });
      shown.percent = Math.floor((100 * (at - 1)) / step.count);
    } else {
      shown.step = 'Getting setup ready';
      shown.percent = 0;
    }
  } else if (Object.hasOwn(headings, status)) {
    shown.heading = filled(headings[status], { app: asGiven(title) });
  } else {
    return null;
  }
  if (status === 'stopped') {
    shown.lines = [removing ? REMOVE_STOPPED : ADD_STOPPED];
  }
  return shown;
}
/* The heading of the add at work, or of the last one, by its status. */
const ADD_HEADINGS = {
  running: 'Adding {app}',
  pass: '{app} is added',
  needs_you: 'Finish setting up {app}',
  fail: 'Couldn’t add {app}',
  refused: '{app} was not added',
  stopped: 'Adding {app} stopped half way'
};
const ADD_STOPPED =
  'Setup stopped before it finished, perhaps because your server restarted. Select Retry on its card, and setup continues where it stopped.';
/* The same of a removal, which has no "needs you": it waits for nothing a person does. */
const REMOVE_HEADINGS = {
  running: 'Removing {app}',
  pass: '{app} is removed',
  fail: 'Couldn’t finish removing {app}',
  refused: '{app} was not removed',
  stopped: 'Removing {app} stopped half way'
};
const REMOVE_STOPPED =
  'Setup stopped before it finished, perhaps because your server restarted. Its data is still on your server. After a restart, NekoServer finishes the removal by itself. To finish it now, select Retry or Remove on its card.';
function addProgressBox(job) {
  const p = addProgress(job);
  if (!p) return null;
  const box = el('div', 'card add-progress');
  box.append(el('strong', '', p.heading));
  if (p.step) {
    const bar = meter(p.percent);
    bar.setAttribute('role', 'progressbar');
    bar.setAttribute('aria-valuemin', '0');
    bar.setAttribute('aria-valuemax', '100');
    bar.setAttribute('aria-valuenow', String(p.percent));
    bar.setAttribute('aria-label', p.bar);
    box.append(
      el('p', '', p.step),
      bar,
      el(
        'p',
        'section-note',
        'It continues if you close this page. This page updates its progress about once a minute.'
      )
    );
  }
  for (const line of p.lines) box.append(el('p', '', line));
  for (const l of p.links) box.append(outsideLink(text(l.label, l.url), l.url));
  if (p.guide) box.append(outsideLink(READ_GUIDE, p.guide));
  if (p.log.length) {
    const log = el('pre', 'add-log');
    log.textContent = p.log.join('\n');
    box.append(el('p', 'section-note', 'The last lines setup wrote:'), log);
  }
  return box;
}
const READ_GUIDE = 'Read the guide';
function confirmAdd(item, option) {
  const named = { app: asGiven(text(item.title, '?')) };
  withPin(() =>
    confirmDialog(
      '',
      filled('Add {app}?', named),
      'Setup installs it with your saved settings and connects it to your other apps, the same way it set up the others. It takes from a few minutes to half an hour, and your apps may restart while it runs. You can close this page in the meantime.',
      filled('Add {app}', named),
      () =>
        appAction('app-add', { item: item.id, option: !!option }, filled('Adding {app}…', named), () => {
          ADD.asked = state.status?.generated_at ?? null;
          render();
        })
    )
  );
}
/* What removing an app does, for the question before it: what goes, which other apps go with
 * it, what stays and where, and what becomes of its backups. */
const REMOVAL_GOES = {
  one: '{apps} stops. It goes from the dashboard, with its addresses and its connections to your other apps.',
  other: '{apps} stop. They go from the dashboard, with their addresses and their connections to your other apps.'
};
const REMOVAL_NEEDED = {
  one: '{others} needs {app}, so it is removed too.',
  other: '{others} need {app}, so they are removed too.'
};
function removalLines(item) {
  const removal = object(item.removal);
  const apps = words(removal.apps);
  const others = words(removal.needed_by);
  const lines = [];
  if (apps.length) lines.push(counted(apps.length, REMOVAL_GOES, { apps: listed(apps.map(asGiven)) }));
  if (others.length) {
    lines.push(
      counted(others.length, REMOVAL_NEEDED, {
        others: listed(others.map(asGiven)),
        app: asGiven(text(removal.name))
      })
    );
  }
  for (const extra of words(removal.stops)) lines.push(filled('{extra} stops too.', { extra: asGiven(extra) }));
  return [
    ...lines,
    'All its data stays on your server, where it is now:',
    ...folderLines(item),
    'No backup is deleted by this. New backups no longer include it.',
    'It takes from a few minutes to half an hour, and your apps may restart while it runs. You can add it again later: it then finds its settings and files.'
  ];
}
function confirmRemove(item) {
  const removal = object(item.removal);
  const together = words(removal.needed_by).length > 0;
  const named = { app: asGiven(text(removal.name, text(item.title, '?'))) };
  withPin(() =>
    confirmDialog(
      '',
      filled(together ? 'Remove {app} and the apps that need it?' : 'Remove {app}?', named),
      removalLines(item),
      together ? 'Remove them all' : filled('Remove {app}', named),
      () =>
        appAction('app-remove', { item: item.id, option: together }, filled('Removing {app}…', named), () => {
          ADD.asked = state.status?.generated_at ?? null;
          render();
        }),
      true
    )
  );
}
function removeButton(item, offer) {
  const b = button(offer.label, () => confirmRemove(item), 'button small secondary');
  b.setAttribute('aria-label', filled(offer.spoken, { app: asGiven(text(object(item.removal).name)) }));
  b.disabled = offer.disabled;
  return keyed(b, 'remove:' + text(item.id));
}
function addActionNode(item, card) {
  const nodes = [];
  if (card.choice) {
    const id = text(item.id);
    if (!Object.hasOwn(ADD.choices, id)) ADD.choices[id] = card.choice.start;
    const tick = inputOf('checkbox', '');
    tick.checked = ADD.choices[id];
    tick.addEventListener('change', () => {
      ADD.choices[id] = tick.checked;
    });
    const label = el('label', 'choice', text(card.choice.label));
    label.prepend(keyed(tick, 'add-choice:' + id));
    nodes.push(label);
    if (text(card.choice.hint)) nodes.push(el('p', 'section-note', text(card.choice.hint)));
  }
  if (card.action?.kind === 'add') {
    const b = button(
      card.action.label,
      () => confirmAdd(item, card.choice ? ADD.choices[text(item.id)] : false),
      'button small'
    );
    b.disabled = card.action.disabled;
    nodes.push(keyed(b, 'add:' + text(item.id)));
  } else if (card.action?.kind === 'open') {
    const a = el('a', 'button small secondary', card.action.label);
    a.href = card.action.href;
    nodes.push(a);
  }
  if (card.remove) nodes.push(removeButton(item, card.remove));
  for (const l of card.links) nodes.push(outsideLink(text(l.label), l.url));
  if (text(item.guide)) nodes.push(outsideLink(READ_GUIDE, item.guide));
  return nodes;
}
function addCardNode(item, items, s, busy) {
  const card = addCard(item, s, busy);
  const node = el('div', 'card');
  node.append(cardHeading(text(item.title), badge(card.badge, card.label)));
  for (const line of card.lines) node.append(el('p', '', line));
  const actions = el('div', 'update-actions');
  actions.append(...addActionNode(item, card));
  node.append(actions);
  // A part inside this card (finding and downloading): offered once the card's app is on.
  if (['installed', 'needs_you', 'unfinished'].includes(card.state)) {
    for (const inner of items.filter(i => i.under === item.id)) {
      const sub = addCard(inner, s, busy);
      const row = el('div', 'add-inner');
      row.append(cardHeading(text(inner.title), badge(sub.badge, sub.label)));
      for (const line of sub.lines) row.append(el('p', '', line));
      const more = el('div', 'update-actions');
      more.append(...addActionNode(inner, sub));
      row.append(more);
      node.append(row);
    }
  }
  return node;
}
function renderAddApps() {
  const s = state.status;
  if (!s) return;
  if (!s.add_apps) {
    put('add-apps', [
      empty(
        filled(
          'NekoServer cannot show the list right now. Either the apps drive is not connected, or setup has not run since this update. Run setup once on the server: {command}',
          { command: technical(SETUP_COMMAND) }
        )
      )
    ]);
    return;
  }
  const items = list(s.add_apps.items);
  const job = s.add_apps.job && typeof s.add_apps.job === 'object' ? s.add_apps.job : null;
  const busy = job?.status === 'running' || (ADD.asked !== null && ADD.asked === s.generated_at);
  const nodes = [];
  const progress = addProgressBox(job);
  if (progress) nodes.push(progress);
  for (const [part, heading] of [
    ['apps', 'Apps'],
    ['extras', 'Extras']
  ]) {
    const grid = el('div', 'card-grid two');
    grid.append(...items.filter(i => i.part === part && !i.under).map(i => addCardNode(i, items, s, busy)));
    nodes.push(el('h2', 'add-heading', heading), grid);
  }
  nodes.push(el('p', 'section-note', text(s.add_apps.remove, 'To switch off an extra, run setup again.')));
  put('add-apps', nodes);
}

/* ---------- routing & rendering ---------- */
function markActive() {
  for (const a of document.querySelectorAll('[data-route]')) {
    const active = a.dataset.route === state.route;
    a.classList.toggle('active', active);
    if (active) {
      a.setAttribute('aria-current', 'page');
    } else {
      a.removeAttribute('aria-current');
    }
  }
  for (const n of document.querySelectorAll('[data-page]')) {
    n.hidden = !n.dataset.page.split(' ').includes(state.route);
  }
  for (const n of document.querySelectorAll('[data-only]')) {
    n.hidden = n.dataset.only !== state.route;
  }
}
function route() {
  const hash = location.hash.slice(1);
  if (hash === 'main') {
    return;
  }
  const errors = hash === 'help-errors';
  const before = state.route;
  state.route = errors ? 'help' : hash;
  if (!Object.hasOwn(ROUTES, state.route)) {
    state.route = 'home';
  }
  if (state.route === 'nest' && before !== 'nest') {
    NEST.asked = false; // looked at again each time the page is come to
    NEST.drawn = '';
  }
  if (state.route === 'media' && before !== 'media') {
    // Looked at again each time the page is come to, so data moved on the Drives page is
    // not shown in its old place here.
    MEDIA.asked = false;
  }
  if (state.route === 'restore' && before !== 'restore') {
    RESTORE.asked = false; // the backups are looked for again: a drive may be connected now
  }
  keepTargetOf(state.route);
  state.routed = true; // the other pages are hidden from here on: only this page's cats load
  $('page-title').textContent = ROUTES[state.route];
  document.title = filled('NekoServer · {page}', { page: ROUTES[state.route] });
  markActive();
  if (errors) {
    requestAnimationFrame(() => $('help-errors').scrollIntoView());
  } else {
    window.scrollTo({ top: 0, behavior: 'instant' });
  }
  render();
  poll(true);
}
const PAGES = {
  home: () => {
    renderHome();
    renderAttention();
    renderApps();
  },
  ask: renderAsk,
  apps: renderApps,
  add: renderAddApps,
  attention: renderAttention,
  backups: renderBackups,
  restore: renderRestore,
  hardware: renderHardware,
  sensors: renderSensors,
  cooling: renderCooling,
  processes: renderProcesses,
  health: renderHealth,
  updates: renderUpdates,
  media: renderMedia,
  drives: renderDrives,
  broken: renderBroken,
  cards: renderCards,
  nest: renderNest,
  themes: renderThemes,
  help: renderHelp
};
function render() {
  if (state.status) {
    state.issues = collectIssues(state.status);
  }
  noteFinished(state.status);
  withFocus(() => {
    renderChrome();
    PAGES[state.route]();
    renderCats();
  });
  notify();
  requestAnimationFrame(scrollToTarget);
}

/* ---------- polling ---------- */
const timers = {};
function every(kind, ms, wanted) {
  clearInterval(timers[kind]);
  if (!wanted) {
    return;
  }
  void load(kind);
  timers[kind] = setInterval(() => {
    if (!document.hidden) {
      void load(kind, false);
    }
  }, ms);
}
function poll(routeChanged = false) {
  if (!routeChanged && timers.status) {
    return;
  }
  every('status', 15000, true);
  every('live', 4000, LIVE_ROUTES.has(state.route));
  every('processes', 5000, state.route === 'processes');
  every('control', 3000, CONTROL_ROUTES.has(state.route));
}
function refreshNow() {
  void load('status');
  if (LIVE_ROUTES.has(state.route)) {
    void load('live');
  }
  if (state.route === 'processes') {
    void load('processes');
  }
  if (CONTROL_ROUTES.has(state.route)) {
    void load('control');
  }
}

/* ---------- start ---------- */
function chooseFilter(chosen) {
  state.appFilter = chosen.dataset.filter;
  for (const n of document.querySelectorAll('[data-filter]')) {
    n.setAttribute('aria-pressed', String(n === chosen));
  }
  withFocus(renderApps);
}
function turnProcessPage(change) {
  state.processPage = change(state.processPage);
  renderProcesses();
}
window.addEventListener('hashchange', route);
$('app-search').addEventListener('input', () =>
  withFocus(() => {
    renderApps();
    renderCats();
  })
);
for (const b of document.querySelectorAll('[data-filter]')) {
  b.addEventListener('click', () => chooseFilter(b));
}
for (const b of document.querySelectorAll('[data-guide]')) {
  b.addEventListener('click', () => showGuide(b.dataset.guide));
}
$('refresh').addEventListener('click', refreshNow);
$('preferences').addEventListener('click', preferences);
$('theme-toggle').addEventListener('click', toggleTheme);
$('more').addEventListener('click', moreMenu);
$('ask-form').addEventListener('submit', e => {
  e.preventDefault();
  sendQuestion();
});
$('ask-input').addEventListener('input', askNote);
$('report-make').addEventListener('click', makeReport);
$('close-dialog').addEventListener('click', () => $('dialog').close());
$('dialog').addEventListener('close', () => {
  document.body.append($('toast'));
});
$('dialog').addEventListener('click', e => {
  if (e.target === $('dialog')) {
    $('dialog').close();
  }
});
$('process-search').addEventListener('input', () => turnProcessPage(() => 0));
$('process-sort').addEventListener('change', () => turnProcessPage(() => 0));
$('process-prev').addEventListener('click', () => turnProcessPage(p => p - 1));
$('process-next').addEventListener('click', () => turnProcessPage(p => p + 1));
$('problem-link').addEventListener('click', e => {
  e.preventDefault();
  location.hash = 'help-errors';
});
matchMedia('(prefers-color-scheme: dark)').addEventListener('change', applyPreferences);
matchMedia('(prefers-reduced-motion: reduce)').addEventListener('change', renderCats);
document.addEventListener('visibilitychange', () => {
  if (!document.hidden) {
    refreshNow();
  }
});
window.addEventListener('beforeinstallprompt', e => {
  e.preventDefault();
  state.installPrompt = e;
  if (state.route === 'help') {
    renderHelp();
  }
});
async function registerWorker() {
  try {
    await navigator.serviceWorker.register('sw.js');
  } catch {
    /* the page works without it */
  }
}
if ('serviceWorker' in navigator && window.isSecureContext) {
  window.addEventListener('load', () => void registerWorker());
}
setInterval(() => {
  if (!document.hidden) {
    renderChrome();
  } // "x min ago" and staleness move on their own
}, 30000);

/* The page's start: the theme this browser knows at once, this person's own from the
   server when it answers, then the page the address names. */
function start() {
  showLanguage(document.documentElement);
  applyPreferences();
  PREFS.asking = true;
  void loadPreferences(); // this person's own theme, when the server keeps one for them
  route();
}
start();
// Back online: the animations that could not be fetched are asked for again.
window.addEventListener('online', () => {
  for (const img of document.querySelectorAll('.cat-box img')) {
    delete img.dataset.catRequest;
  }
  renderCats();
});
