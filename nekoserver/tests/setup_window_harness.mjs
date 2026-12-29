/* Runs setup-gui/setup.js against a stand-in page. The states to show come from
   argv[2] (a JSON list, one per poll; {"fail": 403} answers that poll with that
   status, {"fail": "gone"} as a server that is no longer there); argv[3] "start"
   presses Start setup on the choose screen. What the page did is printed as JSON. */
import { setImmediate as settle } from 'node:timers/promises';
// The first page's cards and part titles, the ones folded under "More options" too (the
// optional and storage extras are in a closed <details> after the apps).
function firstPageCards() {
  return (elements.extras?.children ?? []).flatMap(node =>
    node.className === 'more-options' ? node.children[1].children : [node]
  );
}

const states = JSON.parse(process.argv[2]);
const pressStart = process.argv[3] === 'start';
const posts = [];
const elements = {};

function element(id) {
  return {
    id,
    hidden: false,
    disabled: false,
    checked: false,
    open: false,
    value: '',
    textContent: '',
    className: '',
    style: {},
    dataset: {},
    children: [],
    listeners: {},
    type: '',
    addEventListener(kind, fn) {
      this.listeners[kind] ??= [];
      this.listeners[kind].push(fn);
    },
    append(...c) {
      this.children.push(...c);
    },
    replaceChildren(...c) {
      this.children = c;
    },
    setAttribute(k, v) {
      this[k] = v;
      if (k === 'id') elements[v] = this;
    },
    querySelectorAll() {
      return [];
    },
    focus() {
      /* nothing to focus in the stand-in page */
    },
    scrollIntoView() {
      /* nothing to scroll in the stand-in page */
    },
    fire(kind) {
      for (const fn of this.listeners[kind] ?? [])
        fn({
          preventDefault() {
            /* no default action here */
          }
        });
    }
  };
}

globalThis.document = {
  getElementById(id) {
    elements[id] ??= element(id);
    return elements[id];
  },
  createElement: tag => Object.assign(element(tag), { tagName: tag }),
  documentElement: element('html')
};
let poll = 0;
// {"refuseStart": "why"} in any state: Start setup is answered as the server's 409 is.
const refusal = states.find(state => state.refuseStart)?.refuseStart;
let failures = states.find(state => state.failAnswer)?.failAnswer ?? 0;
// {"postFail": 403} in any state: every button press is answered with that status.
const postFail = states.find(state => state.postFail)?.postFail;
// How many switch saves were on their way at once (one: they go one after another).
let saves = 0;
let savesAtOnce = 0;
// A switch saved: counted while it is on its way, to see how many go at once.
function saveSwitch() {
  saves += 1;
  savesAtOnce = Math.max(savesAtOnce, saves);
  return {
    json: async () => {
      saves -= 1;
      return { ok: true };
    }
  };
}
// The answer to a button press (a POST), as the setup server would give it.
function answerPost(route, options) {
  posts.push([route, JSON.parse(options.body)]);
  if (route === 'api/choose' && !postFail) return saveSwitch();
  if (postFail)
    return {
      ok: false,
      status: postFail,
      json: async () => {
        throw new SyntaxError('not JSON');
      }
    };
  if (route === 'api/start' && refusal) return { json: async () => ({ ok: false, reason: refusal }) };
  // {"login": {...}} in any state: what Show login is answered with.
  if (route === 'api/login') return { json: async () => states.find(state => state.login)?.login ?? { ok: false } };
  // {"failAnswer": 1} in any state: that many answers are not delivered (the network dropped).
  if (route === 'api/answer' && failures > 0) {
    failures -= 1;
    throw new TypeError('Failed to fetch');
  }
  return { json: async () => ({ ok: true }) };
}
globalThis.fetch = async (route, options) => {
  if (options?.method === 'POST') return answerPost(route, options);
  const state = states[Math.min(poll, states.length - 1)];
  poll += 1;
  if (state.fail === 'gone') throw new TypeError('Failed to fetch');
  if (state.fail) return { ok: false, status: state.fail, json: async () => ({}) };
  return { ok: true, status: 200, json: async () => state };
};
// The window's storage for this session: {"session": {"key": "value"}} in the first state is
// what an earlier window left there; what is in it at the end is printed.
const kept = new Map(Object.entries(states[0].session ?? {}));
globalThis.sessionStorage = {
  getItem: key => (kept.has(key) ? kept.get(key) : null),
  setItem: (key, value) => kept.set(key, String(value)),
  removeItem: key => kept.delete(key)
};
const waits = [];
globalThis.setTimeout = fn => {
  waits.push(fn);
};

await import('../setup-gui/setup.js');
// What the test asks of each state, in the order a person would do it: each takes the
// state and acts on the page (a few then wait for the page, see step below).
function pressTheStart(state) {
  if (state.phase === 'choose' && pressStart) elements.start.fire('click');
}
// {"press": "a card's title"}: that card's own switch.
function pressCard(state) {
  if (state.phase !== 'choose' || !state.press) return;
  for (const card of firstPageCards()) {
    if (card.children[0]?.textContent !== state.press) continue;
    const input = card.children[1].children[1].children[0];
    input.checked = !input.checked;
    input.fire('change');
    // {"pressTwice": true}: and straight back, before the first press was saved.
    if (state.pressTwice) {
      input.checked = !input.checked;
      input.fire('change');
    }
  }
}
// {"pressInside": "a card's title"}: the switch inside that card.
function pressInsideCard(state) {
  if (state.phase !== 'choose' || !state.pressInside) return;
  for (const card of firstPageCards()) {
    if (card.children[0]?.textContent !== state.pressInside) continue;
    const sub = card.children.find(child => (child.className ?? '').startsWith('sub-switch'));
    const input = sub.children[2].children[0];
    input.checked = !input.checked;
    input.fire('change');
  }
}
// A radio button or tick box by its id: {"check": ["ask-page-mode-2"]}, before any fill.
function checkBoxes(state) {
  for (const id of state.check ?? []) {
    for (const other of Object.values(elements))
      if (other.type === 'radio' && other.name === elements[id].name) other.checked = false;
    elements[id].checked = true;
    elements[id].fire('change');
  }
}
// The first page's Continue ({"continue": true}); it waits for setup's answer.
async function continueFirstPage(state) {
  if (state.phase !== 'choose' || !state.continue) return;
  elements.continue.fire('click');
  await settle();
  await settle();
  await settle();
}
// The review's Back ({"back": true}).
function backOnReview(state) {
  if (state.phase === 'choose' && state.back) elements.back.fire('click');
}
// A page of fields (the backup times): {"fill": {"ask-page-daily": "23:30"}} types into
// its rows and presses Save; {"skipPage": true} presses its Skip for now.
function fillPage(state) {
  if (!state.fill) return;
  for (const [id, value] of Object.entries(state.fill)) elements[id].value = value;
  elements.ask.fire('submit');
}
function skipPage(state) {
  if (state.skipPage) elements['ask-page-skip'].fire('click');
}
// {"lookAgain": true} presses the storage page's Look again.
function lookAgain(state) {
  if (state.lookAgain) elements['ask-page-again'].fire('click');
}
// A list to pick from: {"search": "rad"} types into its search box.
function searchList(state) {
  if (state.search == null) return;
  elements['ask-pick-search'].value = state.search;
  elements['ask-pick-search'].fire('input');
}
// {"tickRecommended": true} presses the list's "Tick the N recommended".
function tickRecommended(state) {
  if (state.tickRecommended) elements['ask-pick-recommended'].fire('click');
}
// {"tick": [2, 5]} ticks those rows and presses its Send.
function tickRows(state) {
  if (!state.tick) return;
  for (const n of state.tick) elements['ask-pick'].children[n - 1].children[0].checked = true;
  elements['ask-pick'].fire('change');
  elements.ask.fire('submit');
}
// A part of several steps: {"slide": ["tailscale", "jellyfin"]} slides those to yes;
// {"continue": true} presses Continue.
function slideParts(state) {
  for (const id of state.slide ?? []) {
    elements['part-' + id].checked = true;
    elements['part-' + id].fire('change');
  }
}
function continuePart(state) {
  if (state.continue) elements.ask.fire('submit');
}
// A question in its own words: {"press": 2} presses its second button.
function pressChoice(state) {
  if (state.pressChoice) elements['ask-choices'].children[state.pressChoice - 1].fire('click');
}
// A sign-in step: {"showLogin": 1} presses the first card's Show login (twice: {"showLogin": [1, 1]}),
// each press waiting for the login to come.
async function showLogin(state) {
  const presses = [state.showLogin ?? []].flat();
  const press = async n => {
    elements['ask-page'].children[n - 1].children[3].fire('click');
    await settle();
    await settle();
  };
  if (presses.length) await press(presses[0]);
  await presses.slice(1).reduce((done, n) => done.then(() => press(n)), Promise.resolve());
}
// Steps that did not finish: {"retry": 1} presses the first card's Retry this step;
// {"leave": true} the button under the cards.
function retryCard(state) {
  if (!state.retry) return;
  const card = elements['ask-page'].children[state.retry - 1];
  card.children[card.children.length - 1].fire('click');
}
function leaveCards(state) {
  if (state.leave) elements.ask.fire('submit');
}
// The terminal's numbered lines as buttons: {"choose": 2} presses the second, then Send.
function chooseOption(state) {
  if (!state.choose) return;
  elements['ask-options'].children[state.choose - 1].fire('click');
  elements.ask.fire('submit');
}
// A step that sent you to a page: {"handoff": "open"} presses Open again, "check" Check again.
function pressHandoff(state) {
  if (state.handoff) elements['ask-handoff-' + state.handoff].fire('click');
}
// The check of this computer: {"pressCheck": 1} presses the first of its buttons.
function pressCheck(state) {
  if (state.pressCheck) elements['check-buttons'].children[state.pressCheck - 1].fire('click');
}
const BEFORE_CONTINUE = [pressCheck, pressTheStart, pressCard, pressInsideCard, checkBoxes];
const BEFORE_LOGIN = [
  backOnReview,
  fillPage,
  skipPage,
  lookAgain,
  searchList,
  tickRecommended,
  tickRows,
  slideParts,
  continuePart,
  pressChoice,
  pressHandoff
];
// Every element under `node`, itself first (a string child is text, not an element).
const under = node =>
  node ? [node, ...(node.children ?? []).filter(c => c && typeof c === 'object').flatMap(under)] : [];
// The finishing page: {"finishRetry": true} presses its first "Try this step again",
// unless it is greyed out (a browser sends no click then).
function finishRetry(state) {
  if (!state.finishRetry) return;
  const button = under(elements['finish-page']).find(node => node['data-action'] === 'retry');
  if (!button?.disabled) button?.fire('click');
}
// {"toggleGroup": 2} opens (or closes) the second heading of the step list, as a person does.
function toggleGroup(state) {
  if (!state.toggleGroup) return;
  const group = elements.steps.children[state.toggleGroup - 1].children[0];
  group.open = !group.open;
  group.fire('toggle');
}
const AFTER_LOGIN = [retryCard, leaveCards, chooseOption, finishRetry, toggleGroup];

// One poll after another, in order: each step waits for the page to settle, does what the
// state asks (the plain actions at once, as a person's clicks come; the two that wait for
// setup, awaited), then lets the page's next poll timer fire.
async function step(i) {
  const state = states[i];
  await settle();
  await settle();
  BEFORE_CONTINUE.forEach(act => act(state));
  await continueFirstPage(state);
  BEFORE_LOGIN.forEach(act => act(state));
  await showLogin(state);
  AFTER_LOGIN.forEach(act => act(state));
  await settle();
  const next = waits.shift();
  if (next && i < states.length - 1) next();
}
await states.reduce((done, _state, i) => done.then(() => step(i)), Promise.resolve());
await settle();
const shown = ['readiness', 'preparing', 'choose', 'running', 'finished', 'gone', 'moved', 'finish-closed'].filter(
  id => elements[id] && !elements[id].hidden
);
// A step's row as "its title: its status" (the status alone is left out when it has none).
const stepLine = li => {
  const [title, status] = li.children[1].children;
  return status.textContent ? title.textContent + ': ' + status.textContent : title.textContent;
};
const marks = list => (list?.children ?? []).map(li => [li.className, li.children[0].textContent, stepLine(li)]);
const cards = firstPageCards()
  .filter(card => card.className.startsWith('extra'))
  .map(card => [
    card.className,
    card.children[1].children[0].textContent,
    card.children[1].children[1].children[0].disabled
  ]);
// The switches inside a card (finding and downloading): [the card's title, its class, yes or no, off].
const subs = firstPageCards()
  .filter(card => card.className.startsWith('extra'))
  .flatMap(card =>
    card.children
      .filter(child => (child.className ?? '').startsWith('sub-switch'))
      .map(sub => [
        card.children[0].textContent,
        sub.className,
        sub.children[1].textContent,
        sub.children[2].children[0].disabled
      ])
  );
// The small print each card shows now: [the card's title, its lines] (a greyed card says why).
const smallPrint = firstPageCards()
  .filter(card => card.className.startsWith('extra'))
  .map(card => [
    card.children[0].textContent,
    card.children
      .filter(child => (child.className ?? '').split(' ').includes('card-small') && !child.hidden)
      .map(child => child.textContent)
  ]);
const parts = firstPageCards()
  .filter(card => card.className === 'part-title')
  .map(title => title.textContent);
const review = {
  hidden: elements.review?.hidden ?? null,
  appsHidden: elements['choose-apps']?.hidden ?? null,
  title: elements['review-title']?.textContent ?? '',
  note: elements['review-note']?.textContent ?? '',
  sections: (elements['review-sections']?.children ?? []).map(part => [
    part.children[0].textContent,
    part.children[1].children.map(li => li.textContent)
  ])
};
const storage = (
  elements['ask-page']?.children?.[0]?.className === 'storage' ? elements['ask-page'].children[0].children : []
)
  .filter(row => row.className === 'row')
  .map(row => {
    // A row of the table has two lists: the drive of the files is the one reported, as on every other row.
    const lists = row.children[1].children.filter(child => String(child.id ?? '').startsWith('ask-page-'));
    const select = lists[lists.length - 1];
    return {
      key: select.id.replace('ask-page-', ''),
      title: row.children[0].textContent,
      value: select.value,
      note: elements[select.id + '-facts']?.textContent ?? '',
      details:
        (elements[select.id + '-facts']?.children ?? []).find(c => c.id === 'details')?.children[1]?.textContent ?? '',
      install:
        lists.length > 1
          ? {
              key: lists[0].id.replace('ask-page-', ''),
              value: lists[0].value,
              options: lists[0].children.map(option => [option.value, option.textContent])
            }
          : null,
      options: select.children.map(option => [option.value, option.textContent, !!option.disabled])
    };
  });
// The accounts page: [the app, whether its entries are shown, whether "made for you" is shown].
const accounts = (elements['ask-page-accounts']?.children ?? []).map(row => [
  row.children[0].textContent,
  !row.children[1].hidden,
  !row.children[2].hidden
]);
// A step's page in the browser: each part's tag, its text, what a link in it points to
// and the address in its box to copy.
const nested = part => [part, ...(part.children ?? []).flatMap(nested)];
const handoff = {
  hidden: elements['ask-handoff']?.hidden ?? null,
  parts: (elements['ask-handoff']?.children ?? []).map(part => [
    part.tagName ?? '',
    part.textContent || part.children.map(child => child.textContent).join(' | '),
    nested(part).find(child => child.href)?.href ?? '',
    nested(part).find(child => child.tagName === 'input')?.value ?? ''
  ])
};
// A failed step's card: [label, text] for each of its lines, the fix's steps, the details.
const cardOf = parts => {
  const lines = parts.find(part => part.className === 'card-lines');
  if (!lines) return null;
  const fix = parts.find(part => part.className === 'retry-fix');
  const details = parts.find(part => part.className === 'card-details');
  return {
    lines: lines.children.map(line => line.children.map(part => part.textContent)),
    fix: fix ? fix.children.map(li => li.textContent) : null,
    details: details.children.filter(Boolean).map(part => part.textContent)
  };
};
// The steps under their headings: [its class, its title, its status, open, its steps' lines, their cards].
const groupsOf = list =>
  (list?.children ?? [])
    .filter(row => row.className === 'group-row')
    .map(row => {
      const group = row.children[0];
      const summary = group.children[0];
      const steps = group.children[1].children;
      return [
        group.className,
        summary.children[1].textContent,
        summary.children[2].textContent,
        group.open,
        steps.map(stepLine),
        steps.map(li => cardOf(li.children[1].children.slice(2))).filter(Boolean)
      ];
    });
console.log(
  JSON.stringify({
    handoff,
    posts,
    stages: elements.stages?.hidden
      ? null
      : (elements.stages?.children ?? []).map(li => [li.className, li.children[1].textContent]),
    groups: groupsOf(elements.steps),
    groupsFinal: groupsOf(elements['steps-final']),
    flatCards: (elements.steps?.children ?? [])
      .filter(li => li.className !== 'group-row')
      .map(li => cardOf(li.children[1].children.slice(2)))
      .filter(Boolean),
    nowDetails: [
      elements['now-details']?.hidden ?? null,
      elements['now-details']?.open ?? null,
      (elements['now-notes']?.children ?? []).map(li => li.textContent),
      elements['now-log']?.textContent ?? ''
    ],
    retryCards: (elements['ask-page']?.children ?? [])
      .filter(card => card.className === 'retry')
      .map(card => ({
        title: card.children[0].textContent,
        card: cardOf(card.children),
        button: card.children[card.children.length - 1].textContent
      })),
    savesAtOnce,
    session: Object.fromEntries(kept),
    parts,
    subs,
    review,
    storage,
    accounts,
    title: elements['finish-title']?.textContent ?? '',
    shown,
    badge: elements['phase-badge']?.hidden ? '' : (elements['phase-badge']?.textContent ?? ''),
    // The state the badge shows, by its fixed name (data-state), whatever its words.
    badgeState: elements['phase-badge']?.dataset.state ?? null,
    // Every text on the finishing page, in order (its strings too), for what it says.
    finishText: under(elements['finish-page'])
      .flatMap(node => [node.textContent, ...(node.children ?? []).filter(c => typeof c === 'string')])
      .filter(Boolean),
    lines: elements['finish-lines']?.textContent ?? '',
    marks: marks(elements['steps-final']),
    progressHidden: elements.progress?.hidden ?? null,
    cards,
    smallPrint,
    pageHidden: elements['ask-page']?.hidden ?? null,
    answerHidden: elements['ask-answer']?.hidden ?? null,
    backups: (elements['ask-page-backups']?.children ?? []).map(line => line.children.map(part => part.textContent)),
    rows: (elements['ask-page']?.children ?? [])
      .filter(row => row.className !== 'backup-table')
      .map(row => [
        row.children[0]?.textContent ?? '',
        (row.children[1]?.children ?? []).map(input => input.value),
        // The lines under the inputs, each a sentence of its own: read as one.
        (row.children ?? [])
          .slice(2)
          .map(part => part.textContent)
          .join(' ')
      ]),
    fieldTypes: (elements['ask-page']?.children ?? []).map(row =>
      (row.children[1]?.children ?? []).map(input => input.type)
    ),
    options: (elements['ask-options']?.children ?? []).map(button => [
      button.children[0].textContent,
      button.children[1].textContent,
      button.className
    ]),
    optionsHidden: elements['ask-options']?.hidden ?? null,
    pick: (elements['ask-pick']?.children ?? []).map(label => [
      label.children[0].type,
      label.children[1].textContent,
      label.hidden
    ]),
    pickCount: elements['ask-pick-count']?.textContent ?? '',
    choices: (elements['ask-choices']?.children ?? []).map(button => [button.textContent, button.className]),
    sendHidden: elements['ask-page-send']?.hidden ?? null,
    skipLabel: elements['ask-page-skip']?.textContent ?? '',
    status: (elements['ask-page-status']?.children ?? []).map(line => [
      line.className,
      ...line.children.map(part => part.textContent)
    ]),
    part: (elements['ask-page']?.children ?? [])
      .filter(card => (card.className ?? '').includes('part-step'))
      .map(card => {
        const choice = card.children[card.children.length - 1];
        const input = choice.children[1].children[0];
        // The phone's app in its store: a code for each kind of phone, its name under it.
        const stores = card.children.find(part => part.className === 'step-stores');
        return {
          title: card.children[0].textContent,
          ...(stores
            ? {
                stores: stores.children
                  .filter(part => part.className === 'step-store')
                  .map(tile => [tile.children[1].textContent, tile.children[0].src, tile.children[0].alt])
              }
            : {}),
          lines: card.children.length === 3 ? card.children[1].children.map(line => line.textContent) : [],
          caption: choice.children[0].textContent,
          on: input.checked,
          off: input.disabled,
          role: input.role,
          label: input['aria-label']
        };
      }),
    skipShown: elements['ask-skip'] ? !elements['ask-skip'].hidden : null,
    askOff: ['ask-send', 'ask-page-send', 'ask-page-skip', 'ask-yes', 'ask-no'].filter(id => elements[id]?.disabled),
    drives: (elements['ask-pick']?.children ?? [])
      .filter(card => (card.className ?? '').includes('drive'))
      .map(card => ({
        name: card.children[1].textContent,
        facts: card.children
          .slice(2)
          .filter(fact => fact.id !== 'details')
          .map(fact => fact.textContent),
        details: card.children.find(c => c.id === 'details')?.children[1]?.textContent ?? '',
        off: card.children[0].disabled,
        radioHidden: card.children[0].hidden
      })),
    pickNotes: (elements['ask-pick']?.children ?? []).map(label => label.children[2]?.textContent ?? ''),
    recommended: [
      elements['ask-pick-recommended']?.textContent ?? '',
      elements['ask-pick-recommended']?.hidden ?? null
    ],
    advice: elements['ask-pick-advice']?.textContent ?? '',
    send: elements['ask-page-send']?.textContent ?? '',
    skipHidden: elements['ask-page-skip']?.hidden ?? null,
    againHidden: elements['ask-page-again']?.hidden ?? null,
    placeholder: elements['ask-input']?.placeholder ?? '',
    yesnoHidden: elements['ask-yesno']?.hidden ?? null,
    retry: (elements['ask-page']?.children ?? [])
      .filter(card => card.className === 'retry')
      .map(card =>
        card.children.map(part =>
          part.children.length
            ? [part.children[0].textContent, part.children[1].children.map(li => li.textContent)]
            : part.textContent
        )
      ),
    contextHidden: elements['ask-context']?.hidden ?? null,
    context: elements['ask-context']?.textContent ?? '',
    said: elements['ask-said']?.hidden ? '' : (elements['ask-said']?.textContent ?? ''),
    logins: (elements['ask-page']?.children ?? [])
      .filter(card => card.className === 'retry login')
      .map(card => ({
        title: card.children[0].textContent,
        user: card.children[1].textContent,
        hidden: card.children[2].hidden,
        // What Show login put there: a line of help, the username, the space between, the password.
        shownUser: card.children[2].children[1]?.children[1]?.children[0]?.value ?? null,
        apart: card.children[2].children[2]?.className ?? null,
        password: card.children[2].children[3]?.children[1]?.children[0]?.value ?? null,
        pictures: card.children[2].children.filter(part => part.src).length,
        button: card.children[3].textContent,
        note: card.children[4].textContent
      })),
    now: [
      elements['now-label']?.textContent ?? '',
      elements['now-title']?.textContent ?? '',
      elements['now-text']?.textContent ?? '',
      elements['now-text']?.className ?? ''
    ],
    stepsHidden: elements.steps?.hidden ?? null,
    askLabel: elements['ask-label']?.textContent ?? '',
    running: elements.running?.className ?? '',
    prompt: elements['ask-prompt']?.textContent ?? '',
    note: elements['ask-note']?.textContent ?? '',
    check: {
      title: elements['check-title']?.textContent ?? '',
      intro: elements['check-intro']?.textContent ?? '',
      note: elements['check-note']?.textContent ?? '',
      buttons: (elements['check-buttons']?.children ?? []).map(b => [b.textContent, b.className, b.disabled]),
      parts: under(elements['check-groups'])
        .filter(node => (node.className ?? '').startsWith('review-part'))
        .map(part => [
          part.className,
          part.children[0].textContent,
          part.children[1].children.map(li => li.textContent)
        ])
    },
    start: [elements.start?.disabled ?? null, elements.start?.textContent ?? ''],
    chooseNote: elements['choose-note']?.textContent ?? ''
  })
);
