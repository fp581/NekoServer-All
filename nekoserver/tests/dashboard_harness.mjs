/* Runs functions of dashboard/app.js against a stand-in page. app.js is a plain page
   script, so a copy of it with one export line added is imported as a module (from a
   private temporary folder, removed afterwards). argv[2] is a JSON list of calls,
   [name, argument]; the answers are printed as a JSON list in the same order. argv[3],
   when given, is a JSON object {text: other text}: each of the page's own quoted texts
   named there is put in the other's place first where the page shows it, as a rewording
   or a translation would, so a test can show the page still behaves the same. */
import { mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { pathToFileURL } from 'node:url';

const CALLS = new Set([
  'lightState',
  'collectIssues',
  'filesIntact',
  'appState',
  'validStatus',
  'fixedFloor',
  'raiseFixed',
  'backupSummary',
  'recentCopies',
  'controlMessage',
  'homeSays', // renderHome and renderAttention, on a page kept for it
  'monitorCard',
  'integrityResult',
  'nextRun',
  'shortText',
  'pinRefusal',
  'guideFor',
  'appsSummary',
  'shownApps',
  'releaseNotes',
  'arrayShown',
  'words',
  'waitingWhen',
  'companionMood',
  'panelMoods',
  'newlyFinished',
  'catFile',
  'appSpec',
  'panelAlerts',
  'jobLine',
  'lastUpdate',
  'updateCard',
  'gettingStarted',
  'companionWords',
  'upgradeAtWork',
  'upgradeStage',
  // The Add apps page: a part's card, and the add at work or the last one.
  'addCard',
  'addProgress',
  'assistantSetUp',
  'askItem',
  'shownAnswer',
  'bugReport',
  'copied',
  'askIntro',
  'ago',
  'outputsBadge',
  'sensorBadge',
  'temperatureName',
  'blockedNext',
  'lastCompleted',
  'mediaOutcome',
  'appMenu',
  'cardsOn',
  'cardsSummary',
  'cardLine',
  'driveOffer',
  'cardsTaskLine',
  'monitorBadge',
  'backupHolds',
  'driveOutcome',
  'mainDrivesAway',
  'mainDriveAwayWords',
  'diskLine',
  'confirmMatches',
  'mediaAskedDrive',
  'drivesLookStale',
  'takePreferences',
  'themesRemembered',
  'mediaWays',
  'moveWords',
  'pauseWords',
  'kindPlace',
  'besideTick',
  'oldCopyWhyNot',
  'bringBackRequest',
  'moveBackWords',
  'stuckActions',
  'stuckNeeds',
  'stuckWords',
  'drivesReach',
  // Fans & lights: curve points, several temperatures, groups, Copy to…, names.
  'insertPoint',
  'withoutPoint',
  'curveTemperature',
  'draftFrom',
  'settingFrom',
  'saveRequest',
  'copyTargets',
  'copyRequests',
  'fanTargets',
  'groupState',
  'fanRows',
  'noOutputsSaid',
  'fansOnlyRead',
  'nothingToDetect',
  'groupableOutputs',
  'cardRange',
  'speedText',
  // Family Nest: the folder a file brought back goes into, and a restore folder's number.
  'restoreNumber',
  'newSpaceSize', // the size offered for a new space
  'withoutTrailingSlashes',
  // The Updates page's System tab: which system updates NekoServer installs by itself.
  'systemUpdatesNote',
  // The page and card an alert is about (its Open button).
  'issuePlace',
  // The Sensors page and Home: temperatures by their group.
  'processorTemperature',
  'temperatureGroups',
  'sensorRowLabel',
  // A program opened on the desktop: the close at work for its row, and its menu's title.
  'desktopAction',
  'desktopMenu',
  // The Processes page's search: whether a row is found by what was typed.
  'processMatches',
  // What two screens say of one state, said by one function (test_screens_agree.py).
  'driveState',
  'freeSpace',
  'storageTile',
  'backupsVerdict',
  'alertsCount',
  'chromeWords',
  'processWords',
  'codeLine',
  'problem',
  'overall',
  'heroStatus',
  'processCount',
  'noProcessesMessage'
]);
/* Calls answered from another function's result, with more of it; the ask* and media*
   ones run a piece of the page on a page that keeps what is put on it (ASK_PAGE below). */
const DETAILED = new Set([
  'issueDetails',
  'themesKept',
  'askFlow',
  'ownersFlow',
  'reloadsAfter',
  'approveFlow',
  'bugBoxCopy',
  'cutOffEntry',
  'askSignedOut',
  'askTyped',
  'mediaFlow',
  'restoreFlow',
  'mediaHiccup',
  'mediaSignedOut',
  'askInTurn',
  'wordsIn',
  'nekoserverWords',
  'nestReach',
  'nestShare',
  'nestLast',
  'nestSlot',
  'nestVisible',
  'nestMachine',
  'nestBrowse',
  'nestBusy',
  'nestPair',
  'nestRestore',
  'libraryMachine',
  'libraryMember',
  'libraryAdd',
  'libraryAdded',
  'libraryPick',
  'vpnCard',
  'addRetry',
  'removeApp',
  'streamingKeyCard',
  'lightsInTurn',
  'nestTwoAsks',
  'nestRestorePick',
  'nestRestoreAfterPick',
  'nestTypedSave',
  'libraryMarkMany',
  'unlockRanOut',
  // Someone who changes their mind, a list that changes under them, answers out of order,
  // a button pressed twice (nestRestoreFlow ... drivesFlow below).
  'nestRestoreFlow',
  'cardsTakeBack',
  'lateAnswers',
  'loadAgain',
  'nestSlotSaves',
  'drivesFlow',
  // The page about a broken or missing drive.
  'brokenFlow',
  'appsTabWords',
  // The window about Immich's next major version.
  'immichUpgrade',
  // The rc.13 controls: old backups, a nest's held backups and its kit, the nest's slots.
  'backupsFlow',
  'nestFlow',
  'nestPage',
  'cardsPageOff',
  'guideShown',
  // A drive array member's row: its badge.
  'memberBadge',
  // A row of the Processes table: its cells.
  'processCells',
  // A fan curve's preset buttons.
  'fanPresets',
  // A Mac's fan: its card, and letting NekoServer control it.
  'fanCard',
  'takeFanOver',
  // The report for a helper, from the button to what is saved.
  'reportFlow',
  // The Media folders page's backup question: what it says for a share, then a new folder.
  'mediaBackupSaid',
  // Another call's keys and parts, in place of its words.
  'marksOf'
]);
/* What those need of the page script besides the functions above. */
const ASK_PAGE = [
  'ASK',
  'nekoserverTab',
  'state',
  'askNeko',
  'approveRepair',
  'askProgress',
  'askEntry',
  'bugBox',
  'sendQuestion',
  'askNote',
  // The Media folders page (mediaFlow, mediaSignedOut below).
  'MEDIA',
  'renderMedia',
  'mediaState',
  // The Restore page (restoreFlow below).
  'RESTORE',
  'renderRestore',
  'restoreState',
  // Family Nest's Tailscale help (nestReach, nestShare below), and each nest's cards.
  'nestReachHelp',
  'nestShareHelp',
  'nestLastBackup',
  'nestSlotCard',
  'nestBusy',
  'nestPairCard',
  'nestVisibleHelp',
  'nestMachineCard',
  'nestBrowseBox',
  // The family library (libraryMachine ... below).
  'NEST',
  'libraryMachineCard',
  'libraryMemberCard',
  'libraryAddCard',
  'libraryAddedCard',
  'libraryShares',
  'fileTarget',
  // The Downloads through a VPN card (vpnCard below).
  'vpnCard',
  // An Add apps card, opened afresh (addRetry below).
  'ADD',
  'addCardNode',
  // The card that takes the TMDB key (streamingKeyCard below).
  'streamingKeyCard',
  // All the lights at once (lightsInTurn below).
  'cooling',
  'allOff',
  // Back up now on two nests, and Save for two family members (nestTwoAsks below).
  'askFor',
  'nestAsk',
  // Many titles shared at once (libraryMarkMany below).
  'libraryMark',
  // A nest's Restore card (nestRestorePick below).
  'nestRestoreCard',
  // The Family Nest page drawn while someone types (nestTypedSave below).
  'renderNest',
  // A dialog whose unlock ran out while it was open (unlockRanOut below).
  'enrolDialog',
  'renameDialog',
  'loading',
  'loadingNext',
  // The flows below (nestRestoreFlow ... drivesFlow).
  'renderCards',
  'lookAtNest',
  'drivesState',
  'DRIVES',
  'renderDrives',
  // The page about a broken or missing drive (brokenFlow below).
  'renderBroken',
  'mediaBrowse',
  'load',
  'appsTab',
  'confirmImmichUpgrade',
  'renderBackups',
  'OLD_BACKUPS',
  'nestBackupCard',
  'nestKitCard',
  'nestSettingsCard',
  'nestHostCard',
  'nestNewSlotCard',
  'nestForgetCard',
  'showGuide',
  'memberRow',
  // Home drawn (homeSays below).
  'renderHome',
  'renderAttention',
  'processRow',
  'mediaBackupField',
  'presetRow',
  // A Mac's fan beside another program (fanCard and takeFanOver below).
  'speedWords',
  'updateOutputCard',
  'updateOtherProgram',
  'takeOverDialog',
  // The report for a helper (reportFlow below).
  'makeReport',
  'lockAgain',
  // Who can see this dashboard (ownersFlow below).
  'showOwners'
];
const calls = JSON.parse(process.argv[2]);

/* Anything the page touches: every property is another stand-in, every call returns one. */
function stub() {
  const f = function () {
    return stub();
  };
  return new Proxy(f, {
    get(_, key) {
      if (key === Symbol.toPrimitive) return () => '';
      if (key === 'then') return undefined;
      if (['matches', 'hidden', 'open', 'isSecureContext'].includes(key)) return false;
      if (['hash', 'hostname', 'value', 'userAgent', 'textContent'].includes(key)) return '';
      if (key === 'length') return 0;
      if (key === Symbol.iterator)
        return function* nothing() {
          /* no elements */
        };
      return stub();
    },
    set() {
      return true;
    },
    apply() {
      return stub();
    },
    construct() {
      return stub();
    }
  });
}
/* What this browser keeps: nothing, except a theme a call chooses (wordsIn). */
const kept = {};
const storage = {
  getItem: key => kept[key] ?? null,
  setItem() {
    /* not kept */
  },
  removeItem() {
    /* not kept */
  }
};
Object.assign(globalThis, {
  document: stub(),
  window: stub(),
  localStorage: storage,
  sessionStorage: storage,
  location: { hostname: '127.0.0.1', hash: '' },
  matchMedia: () => ({
    matches: false,
    addEventListener() {
      /* no changes here */
    }
  }),
  setInterval: () => 0,
  clearInterval() {
    /* nothing runs */
  },
  requestAnimationFrame() {
    /* nothing is drawn */
  },
  fetch: async () => {
    throw new Error('offline');
  }
});
Object.defineProperty(globalThis, 'navigator', { value: stub(), configurable: true });

/* The page's source with the texts argv[3] names reworded where they are shown. Where the
   page compares something with the text (=== 'text', .startsWith('text'), case 'text':),
   the text is left as it is, as a translation of what is shown would leave it. A text the
   page does not show is a mistake in the test, so it stops here. */
const COMPARED = String.raw`(?<!(?:===|!==|case|startsWith\(|endsWith\(|includes\(|indexOf\()\s*)`;
function reworded(source, changes) {
  return Object.entries(changes).reduce((changed, [was, now]) => {
    const shown = new RegExp(COMPARED + "'" + was.replace(/[.*+?^${}()|[\]\\]/g, String.raw`\$&`) + "'", 'g');
    if (!shown.test(changed)) throw new Error('The page shows no text ' + was + ' to reword');
    return changed.replace(shown, () => JSON.stringify(now));
  }, source);
}
const source = reworded(
  readFileSync(new URL('../dashboard/app.js', import.meta.url), 'utf8'),
  JSON.parse(process.argv[3] ?? '{}')
);
const folder = mkdtempSync(join(tmpdir(), 'neko-app-'));
let app;
try {
  const copy = join(folder, 'app.mjs');
  // Only what the page has: a call to a function an older page lacks then fails by itself,
  // not every call of the run.
  const offered = [...CALLS, ...ASK_PAGE].filter(name =>
    new RegExp(String.raw`^(?:async )?(?:function|const|let) ${name}\b`, 'm').test(source)
  );
  writeFileSync(copy, source + '\nexport { ' + offered.join(', ') + ' };\n', { mode: 0o600 });
  app = await import(pathToFileURL(copy).href);
} finally {
  rmSync(folder, { recursive: true, force: true });
}
/* Let the page's pending promises go on: `n` turns of the microtask queue, one after
   the other (each turn may queue the next step of the page). */
async function ticks(n) {
  if (n > 0) {
    await Promise.resolve();
    await ticks(n - 1);
  }
}
/* `step` for each item, one after another (never two at once); the answers in order. */
function inTurn(items, step) {
  return items.reduce(async (earlier, item) => [...(await earlier), await step(item)], Promise.resolve([]));
}
/* Calls that take more than the plain argument, by name; every other offered function is
   called with the argument as it is. */
const summary = issue => ({ id: issue.id, level: issue.level, title: issue.title });
const SPECIAL = {
  collectIssues: argument => app.collectIssues(app.validStatus(argument)).map(summary),
  stuckWords: ([op, named]) => app.stuckWords(op, named),
  bringBackRequest: ([chosen, seen, folder, entry]) => app.bringBackRequest(chosen, seen, folder, entry),
  moveBackWords: ([k, copy]) => app.moveBackWords(k, copy),
  // The same list with what each item says and which guide it opens.
  issueDetails: argument =>
    app.collectIssues(app.validStatus(argument)).map(i => ({ ...summary(i), detail: i.detail, guide: i.guide })),
  backupSummary: argument => app.backupSummary(app.validStatus(argument)),
  jobLine: ([label, job]) => app.jobLine(label, job),
  restoreNumber: ([path, name]) => app.restoreNumber(path, name),
  confirmMatches: ([typed, wanted]) => app.confirmMatches(typed, wanted),
  mediaWays: ([kind]) => app.mediaWays(kind),
  // The media form opened from a drive's own button: [what is said, the form as it is left].
  mediaAskedDrive: ([kinds, form, fresh = true]) => {
    const said = app.mediaAskedDrive(kinds, form, fresh);
    return [said, form];
  },
  moveWords: ([words, result]) => app.moveWords(words, result),
  pauseWords: ([result]) => app.pauseWords(result),
  // The Themes page: what the server keeps for this person is taken, and who it is
  // remembered for is said. [whether anything changed, the sentence].
  themesKept: ([answer]) => [app.takePreferences(answer), app.themesRemembered()],
  // Why the Drives page takes a look by itself: the status it shows, and storage-state's answer.
  drivesLookStale: ([status, answer]) => {
    app.state.status = status;
    return app.drivesLookStale(answer);
  },
  drivesReach: ([signed, controlError, working]) => app.drivesReach(signed, controlError, working),
  insertPoint: ([points, point]) => app.insertPoint(points, point),
  withoutPoint: ([points, i]) => app.withoutPoint(points, i),
  curveTemperature: ([sensors, temps]) => app.curveTemperature(sensors, temps),
  draftFrom: ([setting, temps]) => app.draftFrom(setting, temps),
  saveRequest: ([target, fans, draft]) => app.saveRequest(target, fans, draft),
  copyTargets: ([fans, from]) => app.copyTargets(fans, from),
  copyRequests: ([fans, setting, chosen]) => app.copyRequests(fans, setting, chosen),
  groupableOutputs: ([fans, group]) => app.groupableOutputs(fans, group).map(o => o.id),
  upgradeAtWork: ([release, s, asked]) => app.upgradeAtWork(release, s, asked),
  addCard: ([item, s, busy]) => app.addCard(item, s, busy),
  // The processor's temperature from fresh live readings, or the collector's (40 here).
  processorTemperature: live => {
    Object.assign(app.state, { live: { ...live, generated_at: Date.now() / 1000 }, liveError: null });
    return app.processorTemperature({ metrics: { temperature: 40 } });
  },
  desktopAction: ({ actions, row }) => {
    app.state.control = { apps: { actions } };
    return app.desktopAction(row)?.key ?? null;
  },
  desktopMenu: ([r, name]) => app.desktopMenu(r, name).title,
  // With the apps as the server names them (their shown names may be translated).
  processMatches: ([r, query, applications]) => {
    app.state.status = { applications };
    return app.processMatches(r, query);
  },
  // The Sensors page's temperature cards: each one's group, name and row labels.
  temperatureGroups: temps =>
    app
      .temperatureGroups(temps)
      .map(g => ({ id: g.id, name: g.name, labels: g.rows.map(t => app.sensorRowLabel(t, g.id)) })),
  gettingStarted: argument => app.gettingStarted(app.validStatus(argument)),
  companionWords: ([mood, s, issues]) => app.companionWords(mood, app.validStatus(s), issues),
  // The hero's words in a theme (DASHBOARD.md, "Themes"), kept as Settings keeps it.
  wordsIn: ([look, mood, s, issues]) => {
    kept['neko-look'] = JSON.stringify(look);
    try {
      return app.companionWords(mood, s === null ? null : app.validStatus(s), issues);
    } finally {
      delete kept['neko-look'];
    }
  },
  appsSummary: argument => app.appsSummary(app.validStatus(argument)),
  // Home's Storage tile: [its label, what it says].
  storageTile: argument => app.storageTile(app.validStatus(argument)),
  // The menu's state, Home's badge and the banner's code for a status, its alerts, the page
  // open and the feeds that failed ({live, control, processes, status}: their codes).
  chromeWords: ([s, issues, route, failed = {}]) => {
    Object.assign(app.state, {
      status: s && app.validStatus(s),
      issues,
      route,
      statusError: failed.status ?? null,
      liveError: failed.live ?? null,
      processError: failed.processes ?? null,
      controlError: failed.control ?? null
    });
    const code = app.problem();
    return { code, overall: app.overall(code, app.state.status), hero: app.heroStatus() };
  },
  // The Processes page for a list (or null before the first), its error and the search:
  // [the badge, the empty table's words].
  processWords: ([processes, error, query = '']) => {
    Object.assign(app.state, { processes, processError: error });
    const rows = processes?.rows ?? [];
    const found = rows.filter(r => app.processMatches(r, query));
    return [app.processCount(processes ?? {}, rows, query, found), app.noProcessesMessage(query)];
  },
  assistantSetUp: argument => app.assistantSetUp(app.validStatus(argument)),
  askIntro: argument => app.askIntro(argument.status && app.validStatus(argument.status), argument.control),
  // The cat: a reading in, its moods out (with the issues the page would list for it).
  companionMood: argument => {
    const s = argument.status && app.validStatus(argument.status);
    return app.companionMood(s, s ? app.collectIssues(s) : [], argument.stale, argument.done);
  },
  panelMoods: argument => {
    const s = app.validStatus(argument.status);
    return app.panelMoods(s, app.collectIssues(s), argument.now);
  },
  panelAlerts: argument => {
    const s = app.validStatus(argument);
    return app.panelAlerts(s, app.collectIssues(s));
  },
  newlyFinished: argument => argument.map(s => app.newlyFinished(app.validStatus(s))?.id ?? null),
  catFile: argument => app.catFile(argument.mood, argument.small),
  appSpec: argument => app.appSpec(argument.id, argument.app),
  // What an app's menu says it is (the label its card shows too).
  appMenu: argument => app.appMenu(argument).subtitle,
  pinRefusal: argument => app.pinRefusal(argument.answer, argument.now),
  // The Fans page's count, with its readings answered (this stand-in page reached none).
  outputsBadge: argument => {
    app.state.controlError = null;
    return app.outputsBadge(argument);
  },
  waitingWhen: argument => argument.waiting.map(w => app.waitingWhen(w, argument.waiting, argument.now)),
  releaseNotes: argument => app.releaseNotes(argument.app, argument.version),
  // The apps Home offers (this stand-in page is the server's own, 127.0.0.1).
  shownApps: argument => app.shownApps(app.validStatus(argument), true).map(a => a.id),
  // A speed as a fan's card says it, for a fan with this range in RPM.
  speedText: argument => app.speedWords(argument.range)(argument.percent),
  raiseFixed: argument => {
    // A stand-in Speed slider: what raiseFixed leaves in it and in the draft.
    const input = { min: 20, value: argument.fixed },
      shown = { textContent: '' };
    const field = { querySelector: which => (which === 'input' ? input : shown) };
    app.raiseFixed(field, argument);
    return { min: Number(input.min), value: Number(input.value), fixed: argument.fixed };
  }
};
// "copied" in a browser whose Clipboard API "works", "refuses", or is not there at all.
SPECIAL.copied = argument => {
  const clipboards = {
    works: { writeText: async () => undefined },
    refuses: {
      writeText: async () => {
        throw new Error('not allowed');
      }
    }
  };
  const clipboard = clipboards[argument];
  Object.defineProperty(globalThis, 'navigator', { value: clipboard ? { clipboard } : {}, configurable: true });
  return app.copied('text');
};

/* ---- Ask Neko on a page that keeps what is put on it ----
   The four calls below run the page's own code from the press of a button to what the
   person then sees: the elements are plain objects that remember their text, their
   children and their click, the server is a function that answers each request, and
   the page's one-second wait between two looks at an answer does not wait. */
function keptPage() {
  const byId = new Map();
  const element = tag => {
    const node = {
      tag,
      className: '',
      textContent: '',
      value: '',
      hidden: false,
      selected: false,
      parentElement: null,
      children: [],
      clicked: null,
      dataset: {}, // keyed() names a control here
      style: {}, // a meter's width
      prepend(given) {
        given.parentElement = node;
        node.children.unshift(given);
      },
      append(...added) {
        for (const given of added) {
          // A string is a text node (longText puts one between its parts).
          const child = typeof given === 'string' ? { textContent: given, children: [] } : given;
          child.parentElement = node;
          node.children.push(child);
        }
      },
      replaceChildren(...added) {
        node.children = [];
        node.append(...added);
      },
      replaceWith(other) {
        const parent = node.parentElement;
        if (parent) {
          parent.children[parent.children.indexOf(node)] = other;
          other.parentElement = parent;
          node.parentElement = null;
        }
      },
      addEventListener(_, listener) {
        node.clicked = listener;
      },
      select() {
        node.selected = true;
      },
      showModal() {
        node.open = true; // the PIN dialog
      },
      close() {
        node.open = false;
      },
      setAttribute(name, value) {
        node[name] = value;
      },
      focus() {
        /* nothing to move */
      },
      // By tag name ('input') or id ('#media-use'), which is all the page asks of it.
      querySelectorAll(selector) {
        const found = [];
        const wanted = child => (selector.startsWith('#') ? child.id === selector.slice(1) : child.tag === selector);
        const walk = n =>
          n.children.forEach(child => {
            if (wanted(child)) found.push(child);
            walk(child);
          });
        walk(node);
        return found;
      },
      querySelector(selector) {
        return node.querySelectorAll(selector)[0] ?? null;
      }
    };
    return node;
  };
  const byIdOf = id => {
    if (!byId.has(id)) byId.set(id, element('#' + id));
    return byId.get(id);
  };
  globalThis.document = { createElement: element, getElementById: byIdOf, body: element('body') };
  globalThis.setTimeout = (run, wait) => {
    if (wait <= 1000) void Promise.resolve().then(run); // the wait between two looks at an answer
    return 0; // the longer ones (a request's time limit, a message fading) never come
  };
  globalThis.clearTimeout = () => undefined;
  app.ASK.log.length = 0;
  app.ASK.busy = false;
  app.state.control = { access: { signed_in: true, pin_set: true } };
  return byIdOf;
}
/* Every word under an element, in the order the page shows it. */
const wordsUnder = node => [node.textContent, node.value, ...node.children.map(wordsUnder)].filter(Boolean).join('\n');
/* The keys and parts of each element a call has shown so far, as they were when shown
   (marksOf below). */
let seen = [];
function shown(node) {
  seen.push({ keys: keysIn(node), parts: partsIn(node) });
  return wordsUnder(node);
}
function find(node, wanted) {
  if (wanted(node)) return node;
  for (const child of node.children) {
    const found = find(child, wanted);
    if (found) return found;
  }
  return null;
}
const buttonNamed = (node, label) => find(node, n => n.tag === 'button' && n.textContent === label);
/* A control by its key (keyed() on the page), or one whose key starts so; tests find
   controls by key wherever the page gives one, so a change of words does not lose them. */
const keyedIn = (node, key) => find(node, n => n.dataset?.focus === key);
const keyedFrom = (node, start) => find(node, n => String(n.dataset?.focus ?? '').startsWith(start));
/* A control by its key, or else a button by its words (`press` given by a test). */
const control = (node, name) => keyedIn(node, name) ?? buttonNamed(node, name);
/* The keys of the controls in a node, in order. */
const keysIn = node => [node.dataset?.focus, ...node.children.flatMap(keysIn)].filter(Boolean);
/* The fixed names of the parts in a node (marked() on the page), in order. */
const partsIn = node => [node.dataset?.part, ...node.children.flatMap(partsIn)].filter(Boolean);
/* A call as it is, then the keys and parts of each element it showed, in order: what a
   test checks instead of the words, so a change of words keeps the check. */
SPECIAL.marksOf = async call => {
  seen = [];
  await called(call);
  return seen;
};
/* A press as a browser makes it: a button that is off does nothing. */
const press = (node, ...given) => (node.disabled === true ? undefined : node.clicked(...given));
/* The server: `answer(op or path, body)` gives each reply; every request is noted. */
function server(answer) {
  const sent = [];
  globalThis.fetch = async (path, options = {}) => {
    const body = options.body ? JSON.parse(options.body) : null;
    sent.push([path, body]);
    const reply = answer(path, body);
    return {
      ok: true,
      status: 200,
      headers: { get: () => null },
      json: async () => reply,
      text: async () => JSON.stringify(reply)
    };
  };
  return sent;
}
// A question from the press of Ask to the answer: what was sent, and what the page then
// keeps and shows of the question. argument: {typed, kept, answer}.
SPECIAL.askFlow = async argument => {
  const byId = keptPage();
  const sent = server(path => {
    if (path === '/api/control/ask') return { ok: true, id: 'abc', question: argument.kept, excerpt: '' };
    return { text: argument.answer, done: true, failed: null, repair: null };
  });
  await app.askNeko(argument.typed);
  const entry = app.ASK.log[0];
  return { sent, question: entry.question, shown: shown(byId('ask-log')), report: app.bugReport(entry) };
};
// Questions one after the other, each answered as `answers` says ({text} or {failed}):
// what each one sent to /api/control/ask. argument: {questions, answers}.
SPECIAL.askInTurn = async argument => {
  keptPage();
  let n = -1;
  const sent = server((path, body) => {
    if (path === '/api/control/ask') {
      n += 1;
      return { ok: true, id: 'a' + n, question: body.question, excerpt: '' };
    }
    const said = argument.answers[n];
    return { text: said.text ?? '', done: !said.failed, failed: said.failed ?? null, repair: null };
  });
  await inTurn(argument.questions, question => app.askNeko(question));
  return sent.filter(([path]) => path === '/api/control/ask').map(([, body]) => body);
};
// Approve on an update's card while `waiting` is the version that waits on the server:
// what each press sends, and the card after it. argument: {shown, waiting}.
SPECIAL.approveFlow = async argument => {
  const byId = keptPage();
  const sent = server((path, body) => {
    if (path === '/api/control/assist-check') {
      return { ok: true, id: body.action, does: 'Updates Jellyfin to 10.9.2 now.', warning: '', sig: argument.waiting };
    }
    if (body.sig === argument.waiting) return { ok: true, message: 'Jellyfin: updating now.' };
    return {
      ok: false,
      error: 'E42',
      message: 'A newer version arrived in the meantime, so nothing was installed',
      changed: true
    };
  });
  const entry = {
    question: 'Is there an update?',
    answer: 'Yes.',
    repair: {
      id: 'update_app:jellyfin',
      does: 'Updates Jellyfin to 10.9.1 now.',
      warning: '',
      sig: argument.shown,
      state: 'offered'
    }
  };
  app.ASK.log.push(entry);
  await app.approveRepair(entry);
  const first = {
    sent: sent.splice(0),
    card: shown(byId('ask-log')),
    state: entry.repair.state,
    sig: entry.repair.sig
  };
  // The card as it is now: its Approve button, pressed (when it still has one).
  const again = keyedIn(byId('ask-log'), 'ask-run-fix');
  if (again) await again.clicked();
  return { first, second: { sent, card: shown(byId('ask-log')), state: entry.repair.state } };
};
// Copy on a bug report in a browser whose Clipboard API "works", "refuses" or is "missing".
SPECIAL.bugBoxCopy = async argument => {
  const byId = keptPage();
  const clipboards = {
    works: { writeText: async () => undefined },
    refuses: {
      writeText: async () => {
        throw new Error('not allowed');
      }
    }
  };
  const clipboard = clipboards[argument];
  Object.defineProperty(globalThis, 'navigator', { value: clipboard ? { clipboard } : {}, configurable: true });
  const box = app.bugBox('NekoServer x\nQuestion: why?');
  const area = find(box, n => n.tag === 'textarea');
  await keyedIn(box, 'ask-copy-report').clicked();
  return { lines: shown(box), selected: area.selected, said: byId('toast').textContent };
};
// An answer that failed part-way, as the page gets it and shows it. argument: what
// /api/ask/<id> returned.
SPECIAL.cutOffEntry = async argument => {
  keptPage();
  const sent = server(() => ({ ok: true, does: 'Restarts Jellyfin.', warning: '', sig: '' }));
  const entry = { question: 'Why is it down?', answer: '' };
  app.ASK.log.push(entry);
  app.askProgress(entry, argument);
  await Promise.resolve();
  return { sent, repair: entry.repair ?? null, shown: shown(app.askEntry(entry)), report: app.bugReport(entry) };
};

// A question typed and sent (Ask pressed) on a device not signed in: what is left in the
// question box, whether the PIN dialog opened, and what was sent. argument: the question.
SPECIAL.askSignedOut = async argument => {
  const byId = keptPage();
  app.state.control = { access: { signed_in: false, pin_set: true } };
  const sent = server(() => ({ ok: false, error: 'E45', message: 'Too many wrong PINs' }));
  byId('ask-input').value = argument;
  app.sendQuestion();
  await Promise.resolve();
  return { box: byId('ask-input').value, dialog: byId('dialog').open === true, sent };
};

// A question typed (each key runs the box's input listener, askNote) and Ask pressed,
// signed in, on a server whose Neko reads `limit` characters: what the note under the
// box said while typing, what was sent, and the history.
// argument: {typed, limit}.
SPECIAL.askTyped = async argument => {
  const byId = keptPage();
  app.state.status = { assistant: { set_up: true, model: 'small', question_chars: argument.limit } };
  const sent = server(path => {
    if (path === '/api/control/ask') return { ok: true, id: 'abc', question: argument.typed.trim(), excerpt: '' };
    return { text: 'Because.', done: true, failed: null, repair: null };
  });
  byId('ask-input').value = argument.typed;
  app.askNote();
  const typing = byId('ask-note').textContent;
  app.sendQuestion();
  await ticks(20);
  return { typing, note: byId('ask-note').textContent, sent, shown: shown(byId('ask-log')) };
};

/* ---- the Media folders page ----
   A signed-in device opens the page: it asks for a look, follows the answer, and draws
   each kind with the form to add a folder; the form is then filled in and sent.
   argument: {result: what media-state answers as the last result, look: what media-change
   answers a look (accepted when not given), working: whether media-state says a change is
   at work, progress: how far the copy at work is, before: the answer the page showed already,
   add: {path, downloads, how}}. Returns what was sent, what the page then shows,
   and what the form sent. */
async function settle() {
  await ticks(30);
}
SPECIAL.mediaFlow = async argument => {
  const byId = keptPage();
  app.state.route = 'media';
  const before = argument.before ?? null; // what the page showed before (media-state's answer)
  Object.assign(app.MEDIA, { answer: before, asked: false, refused: null, formKey: '', browse: null });
  Object.assign(app.MEDIA.form, { kind: '', path: '', how: 'in_place', downloads: false, backup: true });
  const sent = server((path, body) => {
    if (path === '/api/control/media-state') {
      return { ok: true, working: Boolean(argument.working), result: argument.result, progress: argument.progress };
    }
    if (body?.change === 'look' && argument.look) return argument.look;
    return { ok: true, id: 'abc', message: 'Working on it. This page shows how it ends.' };
  });
  app.renderMedia();
  await settle();
  const looked = sent.splice(0);
  const page = shown(byId('media-folders'));
  const form = byId('media-add').children[0];
  const add = argument.add;
  let formSent = null;
  if (form && add) {
    const path = find(form, n => n.tag === 'input' && n.type === 'text');
    path.value = add.path;
    path.clicked(); // its input listener
    if (add.how === 'copy') {
      find(form, n => n.tag === 'input' && n.type === 'radio' && n.value === 'copy').clicked();
    }
    if (add.backup === false) {
      find(
        form,
        n => n.tag === 'input' && n.type === 'radio' && n.name === 'media-backup' && n.value === 'false'
      ).clicked();
    }
    const downloads = find(form, n => n.tag === 'input' && n.type === 'checkbox');
    downloads.checked = add.downloads;
    downloads.clicked();
    form.clicked({ preventDefault() {} });
    await settle();
    formSent = sent.filter(([p]) => p === '/api/control/media-change').map(([, body]) => body);
  }
  return { looked, page, form: form ? shown(form) : null, formSent };
};
/* A change at work, and one look at it that does not reach the server (a network
   hiccup): the page keeps looking, and shows how the change ended once it can.
   Returns what the page shows after the hiccup, whether it looks again, and after. */
SPECIAL.mediaHiccup = async () => {
  const byId = keptPage();
  app.state.route = 'media';
  Object.assign(app.MEDIA, {
    answer: { ok: true, working: true, result: null },
    asked: true,
    refused: null,
    formKey: ''
  });
  const later = [];
  globalThis.setTimeout = (run, wait) => {
    if (wait === 2000) later.push(run); // the page's next look at the change
    return 0;
  };
  let reached = false;
  globalThis.fetch = async () => {
    if (!reached) {
      reached = true;
      throw new Error('the network is down for a moment');
    }
    return {
      ok: true,
      status: 200,
      json: async () => ({
        ok: true,
        working: false,
        result: { state: 'done', message: 'Your films are connected.', kinds: [] }
      })
    };
  };
  await app.mediaState();
  await settle();
  const during = shown(byId('media-folders'));
  const looksAgain = later.length > 0;
  if (looksAgain) {
    later.shift()();
    await settle();
  }
  return { during, looksAgain, after: shown(byId('media-folders')) };
};
// A device not signed in: the page shows how to unlock, and asks the server nothing.
SPECIAL.mediaSignedOut = async () => {
  const byId = keptPage();
  app.state.route = 'media';
  app.state.control = { access: { signed_in: false, pin_set: true } };
  app.state.controlError = null; // the control service answered
  Object.assign(app.MEDIA, { answer: null, asked: false, formKey: '' });
  const sent = server(() => ({ ok: true }));
  app.renderMedia();
  await settle();
  return { sent, page: shown(byId('media-folders')), form: byId('media-add').children.length };
};

/* ---- the Restore page ----
   The page opened, then `steps` one after the other, each on a control named by its key:
   ['press', key]         a button or a choice
   ['pick', key, value]   a list or a box given this value
   ['submit', key, value] the form around a box, once this is typed in it
   `answers`: {job: what the tool answers it}; `refused`: {job: the control service's own
   refusal}; `state`: more of restore-state's answer; `access`: the sign-in, when not signed
   in. Returns the jobs asked for, the page's words, its controls, parts and boxes. */
const RESTORE_SLOTS = { look: 'found', names: 'names', check: 'plan', restore: 'result' };
SPECIAL.restoreFlow = async ({ answers = {}, refused = {}, state: more = {}, steps = [], access = null }) => {
  const byId = keptPage();
  app.state.route = 'restore';
  app.state.controlError = null;
  app.state.control = { access: access ?? { signed_in: true, pin_set: true } };
  Object.assign(app.RESTORE, { answer: null, asked: false, refused: '', waiting: null, checked: null, drawn: '' });
  const now = { ok: true, working: false, restoring: false, found: null, names: null, plan: null, result: null };
  Object.assign(now, more);
  let asked = 0;
  const sent = server((path, body) => {
    if (path !== '/api/control/restore-start') return { ...now };
    if (refused[body.job]) return refused[body.job];
    asked += 1;
    const id = 'job-' + asked;
    now[RESTORE_SLOTS[body.job]] = { state: 'done', message: '', ...answers[body.job], id };
    return { ok: true, id };
  });
  app.renderRestore();
  await settle();
  const form = byId('restore-form');
  for (const [what, key, value] of steps) {
    const node = keyedIn(form, key);
    if (!node) throw new Error('nothing on the page has the key ' + key);
    if (value !== undefined) node.value = value;
    if (what === 'submit') {
      let around = node;
      while (around.tag !== 'form') around = around.parentElement;
      around.clicked({ preventDefault() {} });
    } else if (node.clicked) {
      press(node); // a box only typed in has nothing to call
    }
    await settle();
  }
  const boxes = [];
  find(form, n => n.tag === 'input' && boxes.push([n.type, n.value, n.checked === true]) && false);
  return {
    asked: sent.filter(([path]) => path === '/api/control/restore-start').map(([, body]) => body),
    now: shown(byId('restore-now')),
    form: shown(form),
    controls: controlsIn(form),
    keys: keysIn(form),
    parts: [...partsIn(byId('restore-now')), ...partsIn(form)],
    boxes,
    said: byId('toast').textContent
  };
};

// The Updates page's NekoServer tab for a reading: every word it shows.
SPECIAL.nekoserverWords = s => {
  keptPage();
  return app.nekoserverTab(s).map(shown).join('\n');
};

/* Family Nest's Tailscale help: its words, its links, and whether it shows open. */
function helpShown(box) {
  const links = [];
  const walk = node => {
    if (node.href) links.push(node.href);
    node.children.forEach(walk);
  };
  walk(box);
  return { words: shown(box), links, open: box.open === true };
}
// The nest's slot card: { host, slot } as the page gets them.
SPECIAL.nestReach = ({ host, slot }) => {
  keptPage();
  return helpShown(app.nestReachHelp(host, slot));
};
// The backing-up server's card: { nest, check } as the page gets them.
SPECIAL.nestShare = ({ nest, check }) => {
  keptPage();
  return helpShown(app.nestShareHelp(nest, check));
};

// The slot card's last-backup lines: { host, slot } as the page gets them.
SPECIAL.nestLast = ({ host, slot }) => {
  keptPage();
  return app.nestLastBackup(host, slot).map(shown);
};

// A slot's whole card: { host, slot } as the page gets them.
SPECIAL.nestSlot = ({ host, slot }) => {
  keptPage();
  return shown(app.nestSlotCard(host, slot));
};

// The backing-up card's "What <name> can see": the nest as the page gets it.
SPECIAL.nestVisible = nest => {
  keptPage();
  return shown(app.nestVisibleHelp(nest));
};

// A nest's Restore card: the nest as the page gets it.
SPECIAL.nestRestore = c => {
  keptPage();
  return shown(app.nestRestoreCard(c));
};

// The nest machine's card: the host part of the page's state, with what the status says of
// the nest's machines, when given.
SPECIAL.nestMachine = ({ machines, ...host }) => {
  keptPage();
  app.state.status = { nest: { enabled: true, machines } };
  return helpShown(app.nestMachineCard(host));
};

// "Bring back one file": { browse, point, target } as the page has them, and what a
// click on each button sends.
SPECIAL.nestBrowse = async ({ browse, point, target, click, id }) => {
  keptPage();
  const sent = server(() => ({ ok: true }));
  const box = app.nestBrowseBox({ browse, id }, () => point, { value: target });
  const words = shown(box);
  if (click) {
    await control(box, click).clicked();
    await settle();
  }
  return { words, sent: sent.filter(([, body]) => body && body.op !== 'nest-state') };
};

// The pairing card for `c` (a nest of this home, or none): its words, and what pressing
// its button with `invite` typed sends.
SPECIAL.nestPair = async ({ c, invite }) => {
  keptPage();
  const sent = server(() => ({ ok: true }));
  const card = app.nestPairCard(c);
  find(card, n => n.tag === 'textarea').value = invite;
  await press(find(card, n => n.tag === 'button'));
  await settle();
  return { words: shown(card), sent: sent.filter(([path]) => path !== '/api/control/nest-state') };
};

/* The family library's cards (docs/family-sharing-design.md idea 6). */
// The library machine's card: the library part of the page's state.
SPECIAL.libraryMachine = lib => {
  keptPage();
  return helpShown(app.libraryMachineCard(lib));
};
// A family member's card: its words, its links, and the few words of what they see.
SPECIAL.libraryMember = ({ lib, member }) => {
  keptPage();
  const card = app.libraryMemberCard(lib, member);
  return { ...helpShown(card), shares: app.libraryShares(member) };
};
const labelled = (node, label) => find(node, n => n.tag === 'label' && n.textContent === label)?.children[0];
// "Add a family member" filled in and pressed: what it sends, and the login card after.
SPECIAL.libraryAdd = async ({ lib, name, email, tick, answer }) => {
  keptPage();
  const sent = server(path => (path === '/api/control/nest-library-add' ? answer : { ok: true, library: lib }));
  const card = app.libraryAddCard(lib);
  keyedIn(card, 'library-add-name').value = name;
  keyedIn(card, 'library-add-email').value = email;
  for (const label of tick) labelled(card, label).checked = true;
  await keyedIn(card, 'library-add').clicked();
  await settle();
  const added = app.NEST.added;
  app.NEST.added = null;
  return { sent: sent.filter(([path]) => path === '/api/control/nest-library-add'), added };
};
// The card that shows a new member's login once.
SPECIAL.libraryAdded = added => {
  keptPage();
  return shown(app.libraryAddedCard(added));
};
// A member's titles as found, and what ticking one sends.
SPECIAL.libraryPick = async ({ lib, member, found, untick }) => {
  keptPage();
  const sent = server(() => ({ ok: true, library: lib, ...found }));
  app.NEST.found = { [member.id]: found };
  const card = app.libraryMemberCard(lib, member);
  const words = shown(card);
  const tick = labelled(card, untick);
  tick.checked = !tick.checked;
  await tick.clicked();
  await settle();
  app.NEST.found = {};
  return { words, sent: sent.filter(([path]) => path === '/api/control/nest-library-mark').map(([, body]) => body) };
};

/* "Share all shown" for `count` titles, the request numbered `refuseAt` refused: how many
   titles each request carried, and how often the picker was read again. */
SPECIAL.libraryMarkMany = async ({ count, refuseAt }) => {
  let marks = 0;
  const sent = server((path, body) => {
    if (!path.endsWith('nest-library-mark')) return { ok: true, library: {} };
    marks += 1;
    return marks === refuseAt ? { ok: false, error: 'E21' } : { ok: true, changed: body.items.length };
  });
  let read = 0;
  const ids = Array.from({ length: count }, (_, i) => 'title' + i);
  await app.libraryMark('amy', ids, true, () => {
    read += 1;
  });
  await settle();
  const carried = sent.filter(([path]) => path.endsWith('nest-library-mark')).map(([, body]) => body.items.length);
  return { carried, read };
};

/* Back up now pressed on two nests, and twice on the first, while no answer has come:
   the nests the requests were sent for. */
SPECIAL.nestTwoAsks = async () => {
  const sent = [];
  globalThis.fetch = async (path, options) => {
    const body = JSON.parse(options.body);
    sent.push(body.nest ?? body.member);
    return { json: async () => ({ ok: false, error: 'E47', message: 'Not now.' }) };
  };
  // Each press is taken (or dropped) before any answer can come.
  await Promise.all(['grandma', 'grandma', 'uncle'].map(id => app.askFor({ id }, 'nest-backup')));
  await Promise.all(['amy', 'amy', 'ben'].map(member => app.nestAsk('nest-library-change', { member })));
  return sent;
};

/* A restore point chosen on the first nest's Restore card, then both cards drawn again:
   the point each one shows. */
/* A nest's Restore card with a folder of one restore point listed, another point chosen:
   what the card then shows, and what "Bring back a copy" sends, pressed on the card as it is now
   or (`early`) on the button the card had before the other point was chosen. */
SPECIAL.nestRestoreAfterPick = async ({ c, choose, early }) => {
  keptPage();
  const sent = server(() => ({ ok: true }));
  const card = app.nestRestoreCard(c);
  const before = keyedFrom(card, 'nest-bring-back:');
  const pick = find(card, n => n.tag === 'select');
  pick.value = choose;
  pick.clicked();
  const bring = early ? before : keyedFrom(card, 'nest-bring-back:');
  if (bring) {
    await bring.clicked();
    await settle();
  }
  return {
    words: shown(card),
    offered: Boolean(keyedFrom(card, 'nest-bring-back:')),
    sent: sent.filter(([path]) => path === '/api/control/nest-restore')
  };
};
SPECIAL.nestRestorePick = ({ first, second, choose }) => {
  keptPage();
  const pickOf = c => find(app.nestRestoreCard(c), n => n.tag === 'select');
  const pick = pickOf(first);
  pick.value = choose;
  pick.clicked();
  return [pickOf(first).value, pickOf(second).value];
};

/* Someone types in a box of the Family Nest page while the page has news, then presses
   Save with the mouse: whether the page was drawn again when the box was left (at
   mouse-down, before the click), and after the pointer was let go. */
SPECIAL.nestTypedSave = async () => {
  const byId = keptPage();
  const box = Object.assign(document.createElement('input'), { tagName: 'INPUT' });
  const ups = [];
  byId('nest-page').contains = () => true;
  Object.assign(document, { activeElement: box, addEventListener: (type, run) => ups.push([type, run]) });
  app.state.status = { nest: { enabled: true } };
  Object.assign(app.NEST, { asked: true, answer: null, refused: 'Locked.', drawn: '' });
  app.renderNest();
  document.activeElement = document.body;
  box.clicked(); // the box is left: mouse-down on Save
  await settle();
  const atBlur = app.NEST.drawn !== '';
  for (const [type, run] of ups) if (type === 'pointerup') run();
  await settle();
  return [atBlur, app.NEST.drawn !== ''];
};

/* All off with three lights: the most requests at work at once, and the lights sent. */
SPECIAL.lightsInTurn = async () => {
  let open = 0,
    most = 0;
  const sent = [];
  globalThis.fetch = async (path, options) => {
    if (path !== '/api/control/light') return new Promise(() => {});
    sent.push(JSON.parse(options.body).device);
    most = Math.max(most, ++open);
    await ticks(3);
    open -= 1;
    return { json: async () => ({ ok: true }) };
  };
  for (const key of ['ram', 'board', 'strip']) {
    app.cooling.lights.set(key, { data: { key }, cancelQueued() {} });
  }
  await app.allOff();
  return { most, sent };
};

/* The Downloads through a VPN card on the Apps page, for a reading: every word it shows,
   then (when asked) a button pressed or a VPN file given, and what that sent.
   argument: {status, press: a button's words, file: {text, size}, user, password}. */
SPECIAL.vpnCard = async ({ status, press, file, user, password }) => {
  keptPage();
  const sent = server(() => ({ ok: true, message: 'Done.' }));
  // The page's look at the control service after a change never answers here: it would
  // draw the whole page, which this stand-in does not have.
  const answered = globalThis.fetch;
  globalThis.fetch = (path, options) => (path === '/api/control' ? new Promise(() => {}) : answered(path, options));
  const card = app.vpnCard(status);
  if (!card) return null;
  const words = shown(card);
  const keys = keysIn(card);
  const parts = partsIn(card);
  if (press) await control(card, press).clicked();
  if (file) {
    const form = find(card, n => n.tag === 'form');
    const input = type => find(form, n => n.tag === 'input' && n.type === type);
    input('file').files =
      file.text === undefined ? [] : [{ size: file.size ?? file.text.length, text: async () => file.text }];
    input('text').value = user ?? '';
    input('password').value = password ?? '';
    await form.clicked({ preventDefault() {} });
    await settle();
    return {
      words,
      keys,
      parts,
      sent,
      password: input('password').value,
      said: globalThis.document.getElementById('toast').textContent
    };
  }
  await settle();
  return { words, sent, keys, parts };
};

/* An Add apps card on a page just loaded (no tick chosen yet), for a reading: whether its
   tick shows ticked, then its Add or Try again pressed and confirmed, and what that sent.
   argument: {item, s}. The server refuses the add, so the page only says so. */
SPECIAL.addRetry = async ({ item, s }) => {
  const byId = keptPage();
  app.ADD.choices = {};
  const sent = server(() => ({ ok: false, error: 'E47', message: 'Not now' }));
  const card = app.addCardNode(item, [item], s, false);
  const tick = find(card, n => n.tag === 'input' && n.type === 'checkbox');
  const pressed = find(card, n => n.tag === 'button' && n.dataset.focus === 'add:' + item.id);
  await pressed.clicked();
  await keyedIn(byId('dialog-content'), 'dialog-go').clicked();
  await settle();
  return { ticked: tick ? tick.checked : null, sent: sent.filter(([path]) => path === '/api/control/app-add') };
};

/* An Add apps card with an app that can be removed, its Remove (or Retry) pressed: what the
   question says, and what its button sends once it is pressed. argument: {item, inner, of,
   busy} (`inner`: the parts inside the card; `of`: the one of them whose button is pressed,
   when it is not the card's own). */
SPECIAL.removeApp = async ({ item, inner = [], of = item.id, busy = false }) => {
  const byId = keptPage();
  const sent = server(() => ({ ok: false, error: 'E47', message: 'Not now' }));
  const card = app.addCardNode(item, [item, ...inner], {}, busy);
  const pressed = find(card, n => n.tag === 'button' && n.dataset.focus === 'remove:' + of);
  if (!pressed) return { button: null };
  await pressed.clicked();
  const asked = find(byId('dialog-content'), n => n.tag === 'button' && n.dataset.focus === 'dialog-go');
  const said = wordsUnder(byId('dialog-content'));
  await asked.clicked();
  await settle();
  return {
    button: pressed.textContent,
    disabled: pressed.disabled === true,
    title: byId('dialog-title').textContent,
    said,
    go: asked.textContent,
    sent: sent.filter(([path]) => path === '/api/control/app-remove')
  };
};

/* A dialog whose unlock ran out while it was open: its button pressed (the server refuses
   that first request with E43), then the PIN typed into the dialog that opens.
   argument: 'enrol' (Use as backup card 2) or 'rename' (Name this fan). The dialog then
   shown, and the requests sent. */
SPECIAL.unlockRanOut = async which => {
  const byId = keptPage();
  // The page's look at the control service after a change is left out: it would draw
  // the whole page, which this stand-in does not have.
  // A reading on its way that never answers, and the one to follow it done already.
  app.loading.control = new Promise(() => {});
  app.loadingNext.control = Promise.resolve();
  let refused = false;
  const sent = server(path => {
    if (path === '/api/control/unlock') return { ok: true, token: 't' };
    if (!refused) {
      refused = true;
      return { ok: false, error: 'E43', message: 'Enter your PIN to change this' };
    }
    return { ok: true, message: 'Done.' };
  });
  const submit = form => form.clicked({ preventDefault() {} });
  if (which === 'enrol') {
    app.enrolDialog({ mount: '/run/media/amy/CARD' }, 2);
    await keyedIn(byId('dialog-content'), 'dialog-go').clicked();
  } else {
    app.renameDialog('fan', 'f1', 'Old', 'Fan 1');
    await submit(find(byId('dialog-content'), n => n.tag === 'form'));
  }
  await settle();
  const asked = byId('dialog-title').textContent;
  const unlock = find(byId('dialog-content'), n => n.tag === 'form');
  if (unlock) {
    find(unlock, n => n.tag === 'input').value = '1234';
    await submit(unlock);
    await settle();
  }
  delete app.loading.control;
  delete app.loadingNext.control;
  return { asked, sent: sent.map(([path]) => path) };
};

/* The card on the Apps page that takes the TMDB key, for a reading: every word it shows. */
SPECIAL.streamingKeyCard = status => {
  keptPage();
  const card = app.streamingKeyCard(status);
  return card ? shown(card) : null;
};

/* A card on the Updates page's Apps tab: every word it shows. */
SPECIAL.updateCard = u => {
  keptPage();
  return shown(app.updateCard(u));
};

/* The window about Immich's next major version, then its button with the key `press` pressed
   (or none): every word it shows, its buttons by their key with whether each is off, and
   what was sent. */
SPECIAL.immichUpgrade = async ({ installed, version, press: key = null }) => {
  const byId = keptPage();
  app.state.controlError = null;
  app.state.control = { access: { signed_in: true, pin_set: true } };
  const sent = server(() => ({ ok: false, error: 'E47', message: 'Not now.' }));
  app.confirmImmichUpgrade(installed, version);
  const said = shown(byId('dialog-content'));
  const controls = controlsIn(byId('dialog-content'));
  if (key) await press(keyedIn(byId('dialog-content'), key));
  await settle();
  return { said, controls, sent: sent.filter(([, body]) => body?.sig) };
};

/* The Updates page's Apps tab for a reading: every word it shows. */
SPECIAL.appsTabWords = s => {
  keptPage();
  return app.appsTab(app.validStatus(s)).map(shown).join('\n');
};

/* ---- someone who changes their mind, a list that changes under them ---- */
/* An answer of the server that comes only when `release` is called (answers out of order). */
function heldFetch() {
  const held = [];
  globalThis.fetch = (path, options = {}) =>
    new Promise(resolve => {
      held.push({
        path,
        body: options.body ? JSON.parse(options.body) : null,
        answer: reply =>
          resolve({
            ok: true,
            status: 200,
            headers: { get: () => null },
            json: async () => reply,
            text: async () => JSON.stringify(reply)
          })
      });
    });
  return held;
}
const inputOfValue = (node, type, value) => find(node, n => n.tag === 'input' && n.type === type && n.value === value);

/* A nest's Restore card for cards[0], then `steps` one after the other:
   ['untick', path] / ['tick', path]   a folder's tick
   ['choose', id]                      a restore point chosen
   ['everything'] / ['folders']        the whole restore point, or only the folders ticked
   ['type', folder]                    the new folder typed
   ['redraw', i]                       the card drawn again from cards[i] (the page's look every 3 s)
   ['restore']                         Restore pressed
   The server answers a restore with `answer`. Returns the card's words, whether Restore is
   off, what the restores sent, and the last message. */
SPECIAL.nestRestoreFlow = async ({ cards, steps, answer = { ok: true, message: 'Restoring.' } }) => {
  const byId = keptPage();
  Object.assign(app.NEST, { restorePick: {}, restoreDraft: {}, said: {}, answer: null });
  const sent = server(path => (path === '/api/control/nest-restore' ? answer : { ok: false, error: 'E47' }));
  let card = app.nestRestoreCard(cards[0]);
  const box = (type, value) => inputOfValue(card, type, value);
  for (const [what, value] of steps) {
    if (what === 'untick' || what === 'tick') {
      const tick = box('checkbox', value);
      tick.checked = what === 'tick';
      tick.clicked?.(); // a tick the page reads only when Restore is pressed has no listener
    } else if (what === 'choose') {
      const pick = find(card, n => n.tag === 'select');
      pick.value = value;
      pick.clicked();
    } else if (what === 'everything' || what === 'folders') {
      const radio = box('radio', what);
      if (!radio) throw new Error('The card offers no choice "' + what + '":\n' + shown(card));
      radio.checked = true;
      radio.clicked();
    } else if (what === 'type') {
      const target = find(card, n => n.tag === 'input' && n.type === 'text');
      target.value = value;
      target.clicked?.();
    } else if (what === 'redraw') {
      card = app.nestRestoreCard(cards[value]);
    } else if (what === 'restore') {
      await press(keyedIn(card, 'nest-restore-go'));
      await settle();
      card = app.nestRestoreCard(cards[cards.length - 1]); // drawn again after the answer
    }
  }
  const restore = keyedIn(card, 'nest-restore-go');
  return {
    words: shown(card),
    off: restore ? restore.disabled === true : null,
    sent: sent.filter(([path]) => path === '/api/control/nest-restore').map(([, body]) => body),
    said: byId('toast').textContent
  };
};

/* The Backup cards page with `drives` plugged in (cards-list's rows): "Use these cards again"
   pressed and confirmed (`twice`: confirmed twice while the first answer is held). The server
   answers the request with `answer`, and the look after it with `after` (else `drives`). */
SPECIAL.cardsTakeBack = async ({ drives, answer, twice = false, after = null }) => {
  const byId = keptPage();
  app.state.route = 'cards';
  app.state.status = { cards: { enabled: true, set: { cards: [] } } };
  app.state.cardsLook = { ok: true, drives, next_number: 1, task: null };
  let release = () => undefined;
  const held = new Promise(resolve => {
    release = resolve;
  });
  const sent = server(path => {
    if (path === '/api/control/cards-take-back') return twice ? held.then(() => answer) : answer;
    return { ok: true, drives: after ?? drives, next_number: 1, task: null };
  });
  app.renderCards();
  const before = shown(byId('cards-drives'));
  const open = keyedIn(byId('cards-drives'), 'cards-take-back');
  if (!open) return { before, offered: false, sent: [] };
  press(open);
  const title = byId('dialog-title').textContent,
    dialog = shown(byId('dialog-content'));
  const go = keyedIn(byId('dialog-content'), 'dialog-go');
  const pressed = [press(go)];
  if (twice) {
    pressed.push(press(go));
    release();
  }
  await Promise.all(pressed);
  await settle();
  return {
    before,
    offered: true,
    title,
    dialog,
    sent: sent.filter(([path]) => path === '/api/control/cards-take-back').map(([, body]) => body),
    said: byId('toast').textContent,
    after: shown(byId('cards-drives'))
  };
};

/* Two looks of one page asked one after the other, the second answered first: what the page
   then keeps (1: the older answer, 2: the newer). which: 'nest', 'drives', 'media' or
   'browse' (the media folder picker opened in /mnt/1, then in /mnt/2). */
SPECIAL.lateAnswers = async which => {
  keptPage();
  app.state.route = 'home';
  app.state.status = { nest: { enabled: true } };
  Object.assign(app.NEST, { libraryAsked: true, asked: true, timer: 0 });
  Object.assign(app.DRIVES, { lookTried: true, looking: 0, lookedFor: '' });
  app.MEDIA.box = Object.assign(document.createElement('div'), { isConnected: true });
  const held = heldFetch();
  const runs = {
    nest: [() => app.lookAtNest(true), n => ({ ok: true, client: null, host: null, n }), () => app.NEST.answer?.n],
    drives: [
      () => app.drivesState(),
      n => ({ ok: true, looked_at: 1, look: { n }, storage_job: {} }),
      () => app.DRIVES.answer?.look?.n
    ],
    media: [
      () => app.mediaState(),
      n => ({ ok: true, working: false, result: { state: 'done', n, kinds: [] } }),
      () => app.MEDIA.answer?.result?.n
    ],
    browse: [
      n => app.mediaBrowse('/mnt/' + n),
      n => ({ ok: true, path: '/mnt/' + n, folders: [] }),
      () => app.MEDIA.browse?.path
    ]
  };
  const [ask, reply, kept] = runs[which];
  const asked = [ask(1), ask(2)];
  const [older, newer] = held.slice(0, 2);
  newer.answer(reply(2));
  await settle();
  older.answer(reply(1));
  await settle();
  await Promise.all(asked);
  return kept();
};

/* A reading of the control service asked for while one is on its way (after a change, or an
   unlock): how many were sent before and after the first one answered. */
SPECIAL.loadAgain = async () => {
  globalThis.document = stub(); // the page is drawn into nothing here
  app.state.status = null;
  app.state.route = 'help';
  const held = heldFetch();
  const asked = [app.load('control'), app.load('control')];
  await ticks(5);
  const before = held.length;
  held[0].answer({ access: {} });
  await settle();
  const after = held.length;
  held.slice(1).forEach(h => h.answer({ access: {} }));
  await settle();
  await Promise.all(asked);
  return [before, after];
};

/* Save pressed on slot A, on slot B while A is on its way, then on A again with other numbers
   and with the same ones: the slots and days each request carried, in the order sent. */
SPECIAL.nestSlotSaves = async () => {
  keptPage();
  const held = heldFetch();
  const save = (slot, daily) => app.nestAsk('nest-retention', { slot, daily, weekly: 4, monthly: 6 });
  const asked = [save('a', 7), save('b', 7), save('a', 9), save('a', 9)];
  await ticks(5);
  while (held.some(h => !h.done)) {
    for (const h of held.filter(h => !h.done)) {
      h.done = true;
      h.answer({ ok: false, error: 'E47', message: 'Not now.' });
    }
    await settle();
  }
  await Promise.all(asked);
  return held.map(h => [h.body.slot, h.body.daily]);
};

/* The steps both flows below take as a person does, in the window when one is open, else on
   the page: shared so each flow keeps only its own. */
const showing = (byId, dialog, id) => (dialog.open ? byId('dialog-content') : byId(id));
/* The button with this key (or else these words) pressed; a missing one is an error that
   shows what is there. */
function pressNamed(node, words) {
  const pressed = control(node, words);
  if (!pressed) throw new Error('No button ' + words + ' in:\n' + wordsUnder(node));
  return press(pressed);
}
/* A tick whose words start so ticked, or words typed into a box by its id. */
function tickOrType(node, what, value, more) {
  if (what === 'tick') {
    const label = find(node, n => n.tag === 'label' && text(n.textContent).startsWith(value));
    const tick = label.children[0];
    tick.checked = true;
    tick.clicked();
  } else if (what === 'type') {
    const box = find(node, n => n.id === value);
    box.value = more;
    box.clicked();
  }
}
/* The window's form sent: [what sending it does], or [] when its button is off (Enter on a
   form whose button is off sends nothing). */
function submitted(node) {
  const form = find(node, n => n.tag === 'form');
  const go = find(form, n => n.tag === 'button' && n.type === 'submit');
  return go?.disabled !== true ? [form.clicked({ preventDefault() {} })] : [];
}
/* The answers held so far given. */
function releaseHeld(run) {
  const now = run.releases;
  run.releases = [];
  now.forEach(go => go());
}
/* What a flow ends with: the page's and the window's words and buttons, the window's title
   and the last message. */
function seenAfter(byId, dialog, id) {
  return {
    page: shown(byId(id)),
    window: dialog.open ? shown(byId('dialog-content')) : null,
    title: dialog.open ? byId('dialog-title').textContent : null,
    buttons: buttonsIn(byId(id)),
    windowButtons: dialog.open ? buttonsIn(byId('dialog-content')) : [],
    // The same by key, for the buttons that have one, and the page's marked parts.
    controls: controlsIn(byId(id)),
    windowControls: dialog.open ? controlsIn(byId('dialog-content')) : [],
    parts: partsIn(byId(id)),
    said: byId('toast').textContent
  };
}

/* What the server answers the Drives page: its look, and a change (held until a ['release']
   step with `held`). */
function drivesAnswer(run, path, reply, held) {
  if (path === '/api/control/storage-state') return run.looked;
  if (path === '/api/control/storage-look') return { ok: true };
  if (held) return new Promise(resolve => run.releases.push(() => resolve(reply)));
  return reply;
}
/* One step of drivesFlow; `waiting` holds what was pressed or sent and not waited for. */
async function drivesStep(run, waiting, where, [what, value, more]) {
  if (what === 'press') {
    const pressing = pressNamed(where(), value);
    if (run.held) waiting.push(pressing);
    else await pressing;
  } else if (what === 'release') {
    releaseHeld(run);
  } else if (what === 'submit') {
    waiting.push(...submitted(where()));
    if (!run.held) await Promise.all(waiting.splice(0));
  } else if (what === 'answer') {
    run.looked = value;
  } else if (what === 'redraw') {
    app.renderDrives();
  } else {
    tickOrType(where(), what, value, more);
  }
}
/* The Drives page drawn from `status` (/api/status) and `answer` (storage-state), signed in,
   then `steps` one after the other:
   ['press', words]       the button with these words (in the window, when one is open)
   ['tick', words]        the tick whose words start so
   ['type', id, value]    a box of the window, by its id (drive-confirm, drive-pin)
   ['submit']             the window's form sent
   ['answer', answer]     what storage-state answers from now on (the page's look changed)
   ['redraw']             the page drawn again
   `reply`: what the server answers a change. Returns what was sent (not the page's own
   looks), the page's and the window's words, each button with whether it is off, the
   window's title and the last message. */
SPECIAL.drivesFlow = async ({
  status,
  answer,
  steps = [],
  reply = { ok: true, message: 'Started.' },
  held = false
}) => {
  const byId = keptPage();
  app.state.route = 'drives';
  app.state.status = status;
  app.state.controlError = null;
  app.state.control = { access: { signed_in: true, pin_set: true } };
  Object.assign(app.DRIVES, {
    answer,
    asked: Date.now(),
    looking: 0,
    lookTried: true,
    lookedFor: '',
    refused: null
  });
  // `held`: a change's answer waits for a ['release'] step, so a second press meanwhile is seen.
  const run = { looked: answer, releases: [], held };
  const sent = server(path => drivesAnswer(run, path, reply, held));
  app.renderDrives();
  const dialog = byId('dialog');
  const where = () => showing(byId, dialog, 'drives-page');
  const waiting = [];
  for (const step of steps) {
    await drivesStep(run, waiting, where, step);
    await settle();
  }
  run.releases.forEach(go => go());
  await Promise.all(waiting);
  await settle();
  return {
    sent: sent.filter(([path]) => !['/api/control/storage-state', '/api/control/storage-look'].includes(path)),
    ...seenAfter(byId, dialog, 'drives-page')
  };
};
/* The page about a broken or missing drive, drawn from `status`, with the Restore page's look
   `found` when it was made and storage-state's answer `drives`; then `steps`: the key of a button
   pressed, [key, value] for a choice made, or a list of drivesStep's steps in the window that
   opened. `signedIn`: with the PIN. Returns the page and the window, the look it asked for, what
   else was sent, and where the last button led. */
SPECIAL.brokenFlow = async ({
  status,
  found = null,
  drives = null,
  signedIn = true,
  controlError = null,
  steps = []
}) => {
  const byId = keptPage();
  Object.assign(app.state, { route: 'broken', status, controlError });
  app.state.control = { access: { signed_in: signedIn, pin_set: true } };
  const answer = { ok: true, working: false, found };
  Object.assign(app.RESTORE, { answer: found && answer, refused: '', waiting: null });
  Object.assign(app.DRIVES, { answer: drives, asked: Date.now(), looking: 0, lookTried: true, refused: null });
  globalThis.location.hash = '#broken';
  const dialog = byId('dialog'),
    run = { looked: drives || { ok: false }, releases: [], held: false },
    waiting = [];
  const sent = server(path => {
    if (path.startsWith('/api/control/restore-')) {
      return path.endsWith('restore-start') ? { ok: true, id: 'job-1' } : answer;
    }
    return drivesAnswer(run, path, { ok: true, message: 'Started.' }, false);
  });
  app.renderBroken();
  for (const step of steps) {
    if (typeof step === 'string') {
      press(keyedIn(byId('broken-page'), step));
    } else if (step.length === 2 && step[0].startsWith('broken-copy:')) {
      const pick = keyedIn(byId('broken-page'), step[0]);
      pick.value = step[1];
      pick.clicked();
    } else {
      await drivesStep(run, waiting, () => showing(byId, dialog, 'broken-page'), step);
    }
    await settle();
  }
  return {
    ...seenAfter(byId, dialog, 'broken-page'),
    sent: sent.filter(([path]) => !/restore-|storage-/.test(path)),
    asked: sent.filter(([path]) => path === '/api/control/restore-start').map(([, body]) => body),
    led: globalThis.location.hash,
    chosen: app.RESTORE.form.what
  };
};
const text = v => (typeof v === 'string' ? v : '');

/* Each button under a node that has a key, by its key, with whether it is off. */
function controlsIn(node) {
  return buttonsOf(node)
    .filter(n => n.dataset?.focus)
    .map(n => [n.dataset.focus, n.disabled === true]);
}
function buttonsOf(node) {
  return [...(node.tag === 'button' ? [node] : []), ...node.children.flatMap(buttonsOf)];
}
/* Each button under a node, with whether it is off. */
function buttonsIn(node) {
  const found = [];
  const walk = n => {
    if (n.tag === 'button') found.push([n.textContent, n.disabled === true]);
    n.children.forEach(walk);
  };
  walk(node);
  return found;
}
/* What the server answers a flow: the reading, the page's own asks signed in, and the
   flow's routes `reply` (held until a ['release'] step with `held`). */
function flowAnswer(run, path, body, { routes, reply, held }) {
  if (path === '/api/status') return run.reading;
  if (!routes.includes(path)) return { access: { signed_in: true, pin_set: true } };
  const answer = typeof reply === 'function' ? reply(body) : reply;
  return held ? new Promise(resolve => run.releases.push(() => resolve(answer))) : answer;
}
/* A page drawn by `draw` into `id`, then `steps` one after the other, as a person takes them:
   ['press', words]       the button with these words (in the window, when one is open)
   ['tick', words]        the tick whose words start so
   ['type', id, value]    a box of the window, by its id (drive-confirm, drive-pin)
   ['submit']             the window's form sent (not waited for: the answer may be held)
   ['status', status]     a new reading of /api/status, and the page drawn again
   ['release']            the answers held so far given
   ['redraw', value]      the page drawn again from `value` (`draw(value)`)
   With `held`, the answers to these routes wait for a 'release'. Returns what was sent to
   them, the page's and the window's words and buttons, the window's title, the last message. */
async function flow({ draw, id, status, steps, reply, routes, held = false }) {
  const byId = keptPage();
  app.state.status = app.validStatus(status);
  app.state.controlError = null;
  const run = { releases: [], reading: status };
  const sent = server((path, body) => flowAnswer(run, path, body, { routes, reply, held }));
  // The page's reading after a change would draw the whole page, which this stand-in does
  // not have: one on its way that never answers stands in, and the page is drawn at the end.
  app.loading.status = new Promise(() => {});
  app.loadingNext.status = Promise.resolve();
  draw();
  const dialog = byId('dialog');
  const where = () => showing(byId, dialog, id);
  const waiting = [];
  for (const [what, value, more] of steps) {
    if (what === 'press') {
      waiting.push(pressNamed(where(), value));
    } else if (what === 'submit') {
      waiting.push(...submitted(where()));
    } else if (what === 'status') {
      run.reading = value;
      app.state.status = app.validStatus(value);
      draw();
    } else if (what === 'redraw') {
      draw(value);
    } else if (what === 'release') {
      releaseHeld(run);
    } else {
      tickOrType(where(), what, value, more);
    }
    await settle();
  }
  run.releases.forEach(go => go());
  await Promise.all(waiting);
  await settle();
  delete app.loading.status;
  delete app.loadingNext.status;
  draw();
  return {
    sent: sent.filter(([path]) => routes.includes(path)).map(([path, body]) => [path.split('/').pop(), body]),
    ...seenAfter(byId, dialog, id)
  };
}
/* One card of a nest (`card`: nestBackupCard, nestKitCard, nestSettingsCard, nestRestoreCard,
   nestSlotCard or nestHostCard) drawn for `c` (for a slot card, [host, slot]), then `steps`
   (flow above); ['redraw', c] draws it again for another state, as the page's look does. */
SPECIAL.nestFlow = ({ card, c, steps = [], reply = { ok: true, message: 'Done.' }, held = false, routes }) => {
  Object.assign(app.NEST, { restorePick: {}, restoreDraft: {}, said: {}, answer: null, kit: null, keys: null });
  app.NEST.asking.clear();
  app.state.route = 'home'; // the page's own look after a change draws nothing here
  let drawn = c;
  const draw = (next = drawn) => {
    drawn = next;
    const node = Array.isArray(next) ? app[card](...next) : app[card](next);
    document.getElementById('nest-card').replaceChildren(node);
  };
  return flow({
    draw,
    id: 'nest-card',
    status: { format: 'neko-dashboard-v1', generated_at: Date.now() / 1000 },
    steps,
    reply,
    held,
    routes: routes.map(r => '/api/control/' + r)
  }).then(said => ({ ...said, picked: app.NEST.restorePick }));
};
/* The Family Nest page after `looks` ([quiet, the server's answer] each) one after the other:
   its words and its links. */
SPECIAL.nestPage = async ({ status, control = null, looks = [] }) => {
  const byId = keptPage();
  Object.assign(app.state, { route: 'nest', status, control });
  Object.assign(app.NEST, { asked: true, answer: null, refused: null, drawn: '', library: null, libraryAsked: true });
  await inTurn(looks, ([quiet, answer]) => {
    server(() => answer);
    return app.lookAtNest(quiet);
  });
  app.renderNest();
  return helpShown(byId('nest-page'));
};
/* The guide `id` opened: its words and its links. */
SPECIAL.guideShown = id => {
  const byId = keptPage();
  app.showGuide(id);
  return helpShown(byId('dialog-content'));
};
/* The Backup cards page of a server with them switched off: its words and its links. */
SPECIAL.cardsPageOff = status => {
  const byId = keptPage();
  Object.assign(app.state, { route: 'cards', status });
  app.renderCards();
  return helpShown(byId('cards-set'));
};
/* The Backups page (its old backups) from `status`, then `steps` (flow above). */
SPECIAL.backupsFlow = ({ status, steps = [], reply = { ok: true, message: 'They may go.' }, held = false }) => {
  Object.assign(app.OLD_BACKUPS, { sent: '', at: 0 });
  app.state.route = 'backups';
  return flow({
    draw: app.renderBackups,
    id: 'old-backups',
    status,
    steps,
    reply,
    held,
    routes: ['/api/control/old-backups-go']
  });
};

/* Home drawn from a status, its alerts and the live readings (or their error's code): whether it
   shows the count of the alerts and the panel that lists them, and its CPU temperature card. */
SPECIAL.homeSays = ({ s, issues, live, liveError }) => {
  keptPage();
  const near = () => ({ setAttribute() {}, append() {} });
  globalThis.document.createElementNS = near;
  Object.assign(app.state, { route: 'home', status: app.validStatus(s), statusError: null, issues, live, liveError });
  app.renderHome();
  app.renderAttention();
  const at = id => globalThis.document.getElementById(id);
  return {
    badge: !at('overall').hidden,
    alerts: !at('attention-panel').hidden,
    temperature: shown(at('glance').children[2])
  };
};
/* The words of a warning's card on Server health (argument: [its guide, its state, old readings]). */
SPECIAL.monitorCard = ([guide, value, old]) => {
  keptPage();
  return shown(app.monitorCard(guide, value, old));
};

/* A drive array member's row (argument: the member as status.json has it): its badge's
   look and words. */
SPECIAL.memberBadge = member => {
  keptPage();
  const shownBadge = find(app.memberRow(member), n => n.className.startsWith('badge '));
  return { look: shownBadge.className, words: shownBadge.textContent };
};

/* A row of the Processes table (argument: a process as the live service lists it): each
   cell's look, its label for a phone's narrow table, and whether it holds the ⋯ menu. */
SPECIAL.processCells = process => {
  keptPage();
  return app.processRow(process).children.map(td => ({
    look: td.className,
    label: td.dataset.label,
    menu: td.children.some(n => n.tag === 'button')
  }));
};

/* A fan card's preset buttons: their names and keys, and the curve a new card starts with
   next to the one each button puts in. */
SPECIAL.fanPresets = () => {
  keptPage();
  const card = {
    draft: { points: [] },
    editor: { selected: 0 },
    edited() {
      /* the chart is not drawn here */
    }
  };
  const presets = app.presetRow(card).children.filter(b => text(b.dataset.focus).startsWith('preset:'));
  return {
    buttons: presets.map(b => [b.dataset.focus, b.textContent]),
    start: app.draftFrom(null, []).points,
    curves: presets.map(b => {
      b.clicked();
      return card.draft.points;
    })
  };
};

/* A fan output's card as the page fills it from the control service's answer (`control`):
   its badge, its lines, the button it offers, and whether its speed controls are there. */
function fanCardOf(control) {
  const fans = control.fans;
  const [out] = fans.inventory.outputs;
  return {
    id: out.id,
    target: { kind: 'output', id: out.id },
    ...app.cardRange([out]),
    acknowledged: fans.settings[out.id],
    draft: app.draftFrom(fans.settings[out.id], fans.inventory.temps, app.cardRange([out]).floor)
  };
}
SPECIAL.fanCard = control => {
  keptPage();
  const { fans } = control,
    card = fanCardOf(control);
  const part = () => document.createElement('div');
  const parts = { title: part(), badgeNode: part(), now: part(), note: part(), other: part(), controls: part() };
  app.updateOutputCard(card, fans, fans.inventory, {}, parts, card.acknowledged);
  app.updateOtherProgram(card, [fans.state[card.id]], fans, parts);
  return {
    title: parts.title.textContent,
    badge: parts.badgeNode.textContent,
    now: parts.now.textContent,
    note: parts.note.textContent,
    other: parts.other.children.filter(n => n.tag !== 'button').map(n => n.textContent),
    offers: parts.other.children.filter(n => n.tag === 'button').map(n => n.textContent),
    controls: !parts.controls.hidden
  };
};
/* "Let NekoServer control this fan" pressed on the card and in its dialog: the dialog's
   heading and words, and what is sent. */
SPECIAL.takeFanOver = async control => {
  const byId = keptPage();
  app.loading.control = new Promise(() => {});
  app.loadingNext.control = Promise.resolve();
  app.state.control = control;
  const sent = server(() => ({ ok: true }));
  app.takeOverDialog(fanCardOf(control));
  const content = byId('dialog-content');
  const said = content.children.filter(n => n.tag === 'p').map(n => n.textContent);
  const go = find(content, n => n.tag === 'button' && n.textContent === 'Let NekoServer control this fan');
  await go?.clicked();
  await settle();
  delete app.loading.control;
  delete app.loadingNext.control;
  app.state.control = null;
  return { title: byId('dialog-title').textContent, said, sent };
};

/* The report for a helper: made with `reply` as the server's answer, then the buttons of
   `press` pressed in turn ('lock': Lock in the page's head, 'late': Lock before the answer).
   What was asked, what the page shows, what it saved and copied. */
SPECIAL.reportFlow = async ({ reply, access = { signed_in: true, pin_set: true }, press: pressed = [] }) => {
  const byId = keptPage();
  app.loading.control = new Promise(() => {});
  app.loadingNext.control = Promise.resolve();
  app.state.control = { access };
  const saved = [];
  let copiedText = null;
  const clipboard = {
    async writeText(value) {
      copiedText = value;
    }
  };
  Object.defineProperty(globalThis, 'navigator', { value: { clipboard }, configurable: true });
  const plain = globalThis.document.createElement;
  globalThis.document.createElement = tag =>
    Object.assign(plain(tag), {
      click() {
        saved.push({ name: this.download, blob: this.href });
      },
      remove() {
        /* the link was only for the click */
      }
    });
  const blobs = new Map();
  const { createObjectURL } = URL;
  URL.createObjectURL = blob => {
    blobs.set('blob:' + blobs.size, blob);
    return 'blob:' + (blobs.size - 1);
  };
  const sent = server(() => reply);
  const making = app.makeReport();
  const working = !byId('report-working').hidden;
  if (pressed.includes('late')) app.lockAgain();
  await making;
  await settle();
  for (const key of pressed) {
    if (key === 'lock') app.lockAgain();
    else if (key !== 'late') await keyedIn(byId('report'), key).clicked();
    await settle();
  }
  URL.createObjectURL = createObjectURL;
  delete app.loading.control;
  delete app.loadingNext.control;
  app.state.control = null;
  const area = find(byId('report'), n => n.tag === 'textarea');
  return {
    sent,
    working,
    stillWorking: !byId('report-working').hidden,
    shown: area?.value ?? null,
    said: shown(byId('report')),
    asksPin: byId('dialog-title').textContent,
    toast: byId('toast').textContent,
    copied: copiedText,
    saved: await Promise.all(saved.map(async ({ name, blob }) => [name, await blobs.get(blob).text()]))
  };
};

SPECIAL.mediaBackupSaid = asked => {
  keptPage();
  const box = app.mediaBackupField(asked);
  const said = find(box, n => n.className === 'hint');
  box.said(false);
  const share = said.textContent;
  box.said(true);
  return [share, said.textContent];
};

/* "Who can see this dashboard", opened, one button pressed (by its key) or a login typed,
   and confirmed; what the dialogs showed and what was sent. */
SPECIAL.ownersFlow = async ({ state, press = null, typed = null, answer = null }) => {
  const byId = keptPage();
  // A reading on its way that never answers: the page is not drawn here.
  app.loading.status = new Promise(() => {});
  app.loadingNext.status = Promise.resolve();
  const sent = server(path => (path === '/api/control/owners-state' ? state : (answer ?? state)));
  app.showOwners();
  await settle();
  const content = byId('dialog-content');
  const first = shown(content);
  let question = null;
  if (press) await keyedIn(content, press).clicked();
  if (typed) {
    const form = find(content, n => n.tag === 'form');
    find(form, n => n.tag === 'input').value = typed;
    await form.clicked({ preventDefault() {} });
  }
  if ((press || typed) && press !== 'owners-only-me') {
    question = [byId('dialog-title').textContent, shown(content)];
    await keyedIn(content, 'dialog-go').clicked();
  }
  await settle();
  delete app.loading.status;
  delete app.loadingNext.status;
  return { first, question, after: shown(content), sent, said: byId('toast').textContent };
};

/* A reading the server refuses with this code: whether the page then loads itself again.
   The page is drawn after each reading, which this stand-in does not have. */
SPECIAL.reloadsAfter = async code => {
  keptPage();
  let reloads = 0;
  globalThis.location.reload = () => {
    reloads += 1;
  };
  globalThis.fetch = async () => ({
    ok: false,
    headers: { get: () => null },
    text: async () => JSON.stringify({ error: code, message: '' })
  });
  await app.load('live').catch(() => null);
  delete globalThis.location.reload;
  return reloads;
};

/* One call after the other: the ones above each bring their own page and server. */
function called([name, argument]) {
  if (!CALLS.has(name) && !DETAILED.has(name)) throw new Error('Not a function the harness offers: ' + name);
  return (SPECIAL[name] ?? app[name])(argument);
}
const answers = await calls.reduce(
  (done, call) => done.then(async list => [...list, await called(call)]),
  Promise.resolve([])
);
process.stdout.write(JSON.stringify(answers));
