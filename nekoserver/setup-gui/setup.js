/* NekoServer setup window: asks setup's own little server what is happening and draws it.
   Questions can be answered here or in the terminal. */
(() => {
  'use strict';
  const $ = id => document.getElementById(id);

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

  showLanguage(document.documentElement);
  // A step waiting for another one has not failed: it runs once that one is done.
  const MARKS = {
    success: '✓',
    running: '›',
    needs_setup: '!',
    unavailable: '–',
    failed: '✕',
    blocked: '…',
    pending: '·'
  };
  // The words for a step and for a group of steps, by the state setup sends
  // (setup_stages.STATES). "Action required": the person must do something; "Waiting":
  // another step must finish first (a step says which, WAITING_FOR).
  const WORDS = {
    success: 'Completed',
    running: 'Running',
    needs_setup: 'Action required',
    unavailable: 'Not used on this server',
    failed: 'Failed',
    blocked: 'Waiting',
    pending: 'Waiting'
  };
  // A step that waits for others, named.
  const WAITING_FOR = 'Waiting for {steps}';
  // The steps done so far, of all the run has.
  const STEPS_DONE = { one: '{done} of {count} step done', other: '{done} of {count} steps done' };
  // Said when the window's answer did not reach setup's own server.
  const NOT_RECEIVED = 'Setup didn’t receive your answer. Try again here or answer in the terminal.';
  // A skip button with no label of its own (a setup of an earlier release sends none).
  const SKIP_FOR_NOW = 'Skip for now';
  // A group's words as setup 2.0.0-rc.13 and earlier sent them, with no state beside them:
  // what a window of this release shows such a group by (an upgrade, or its way back).
  // Frozen: never reworded or translated with the words above.
  const OLD_GROUP_WORDS = {
    completed: 'success',
    running: 'running',
    'needs you': 'needs_setup',
    'not on this PC': 'unavailable',
    failed: 'failed',
    waiting: 'pending'
  };
  const HEADERS = { 'Content-Type': 'application/json' };
  // What this window's buttons send, as setup reads them (setup_progress.ANSWER_*): tokens of
  // the protocol between the window and setup, never words for people. Never reword or
  // translate them: a setup of another release reads the same.
  const ANSWER = Object.freeze({ yes: 'yes', no: 'no', open: 'open', check: 'check' });
  const chosen = {}; // the switches pressed here that are not saved yet
  let switches = {}; // every switch as it stands: {id: on}
  let cards = []; // the cards of the first page
  let stage = 'apps'; // the page before setup starts, as setup's server says: 'apps' or 'review'
  let startLabel = 'Install selected apps';
  let built = false;
  let misses = 0;
  let shownCurrent = null; // the running step the list was last scrolled to
  let askedSeq = null; // the question the form shows (rebuilt only when it changes)
  let askedQuestion = null; // that question itself (its page, when it is on one)
  let pageInputs = {}; // the fields of the page shown, by key
  let pickInputs = []; // the tick boxes of a list to pick from (the "pick" page)
  let finishedShown = false; // the finishing screen is up: it stays, also once setup has closed
  let finishBuilt = null; // the finishing page its cards were made from (once each: a login shown stays shown)
  let finishQuestion = null; // the question setup waits on while the finishing page is open

  function el(tag, attrs, ...children) {
    const node = document.createElement(tag);
    for (const [k, v] of Object.entries(attrs || {})) {
      if (k === 'class') node.className = v;
      else if (k === 'text') node.textContent = v;
      else node.setAttribute(k, v);
    }
    for (const child of children) if (child != null) node.append(child);
    return node;
  }

  async function post(route, payload) {
    const response = await fetch(route, { method: 'POST', headers: HEADERS, body: JSON.stringify(payload) });
    if (response.status === 403) {
      // The address was opened again in another window: that one works now, and this
      // window says so at once (not "could not reach setup").
      stopped = true;
      showGone('moved');
      throw new Error('opened elsewhere');
    }
    return response.json();
  }

  /* ---- before setup starts: what this server is to do, then the review of it */

  let stopped = false; // this window was opened again elsewhere: it asks nothing more
  let saving = Promise.resolve(); // the last switch on its way to setup's server
  let reviewed = null; // which choices the review on the screen shows (the server's count of them)

  async function save(changes) {
    try {
      const answer = await post('api/choose', changes);
      $('choose-note').textContent = answer.ok === false && answer.reason ? answer.reason : '';
      // Saved: from now on the switch follows setup's server again.
      if (answer.ok !== false) for (const id of Object.keys(changes)) if (chosen[id] === changes[id]) delete chosen[id];
    } catch {
      /* the next poll shows what the server has; the switch stays as pressed */
    }
  }

  /* What an extra installs, folded so the cards stay short: a button at the bottom of the
     card opens the list (each package with what it is for) under it, and the button
     itself stays where it is. */
  function installsOf(extra) {
    const list = el('div', { class: 'installs', id: 'installs-' + extra.id });
    list.hidden = true;
    for (const p of extra.installs)
      list.append(
        el(
          'span',
          { class: 'chip', title: p.explanation },
          el('b', { text: p.name }),
          p.explanation ? ' · ' + p.explanation : ''
        )
      );
    const count = extra.installs.length;
    const words = counted(count, { one: 'Installs {count} package', other: 'Installs {count} packages' });
    const toggle = el('button', {
      type: 'button',
      class: 'packages-toggle',
      'aria-expanded': 'false',
      'aria-controls': list.id,
      text: '▸ ' + words
    });
    toggle.addEventListener('click', () => {
      list.hidden = !list.hidden;
      toggle.setAttribute('aria-expanded', String(!list.hidden));
      toggle.textContent = (list.hidden ? '▸ ' : '▾ ') + words;
    });
    return [toggle, list];
  }

  /* Every card as it stands now. One that needs another (the downloads: films and
     shows, or music) is off and cannot be pressed while none of those is on. The
     caption always says yes or no, in a fixed width, so nothing moves. */
  let moreSummary = null; // the heading of the first page's folded "More options"
  // What is under "More options", by the names its cards have (explanations.EXTRAS).
  // The terminal lists the same (wizard.show_first_page).
  const MORE_OPTIONS = [
    'Steam on your TV',
    'phone alerts',
    'outage warnings',
    'an AI assistant',
    'downloads through a VPN',
    'a Family Nest',
    'a NAS',
    'backup cards'
  ];
  const MORE_SWITCHED_ON = {
    one: 'More options: {options} ({count} switched on)',
    other: 'More options: {options} ({count} switched on)'
  };
  function showCards() {
    // A card counts as on for another that needs it only while what it needs is on too
    // (finding and downloading films, with Movies and shows switched off, does not).
    const counts = id => {
      const needs = cards.find(card => card.extra.id === id)?.extra.needs || [];
      return switches[id] && (!needs.length || needs.some(counts));
    };
    for (const card of cards) {
      const needs = card.extra.needs || [];
      const offered = !needs.length || needs.some(counts);
      const on = switches[card.extra.id] && offered;
      card.input.checked = on;
      card.input.disabled = !offered;
      card.node.className = cardClass(card.extra, on, offered);
      card.caption.textContent = on ? 'yes' : 'no';
    }
    if (moreSummary) {
      const on = cards.filter(card => card.more && card.input.checked).length;
      const options = listed(MORE_OPTIONS, 'plain');
      moreSummary.textContent = on
        ? counted(on, MORE_SWITCHED_ON, { options })
        : filled('More options: {options} (none switched on)', { options });
    }
  }

  /* A card's look: a switch inside a card, or a card of its own (on or off), greyed when
     what it needs is off. */
  function cardClass(extra, on, offered) {
    const away = offered ? '' : ' unavailable';
    if (extra.under) return 'sub-switch' + away;
    return 'extra' + (on ? ' on' : '') + away;
  }

  /* A guide on the web, opened beside the setup window: {label, url}. */
  function guideLink(link) {
    return el('a', {
      class: 'guide-link',
      href: link.url,
      target: '_blank',
      rel: 'noopener noreferrer',
      text: link.label + ' ↗'
    });
  }

  /* One card's own element: a line of the card it belongs to (finding and downloading,
     `parent`), or a card of its own. */
  function cardNode(extra, parent, input, caption) {
    const toggle = el('label', { class: 'switch' }, input, el('span'));
    if (parent)
      return el(
        'div',
        { class: 'sub-switch', title: extra.explanation },
        el('span', { class: 'sub-title', text: extra.title }),
        caption,
        toggle
      );
    const small = extra.small ? el('small', { class: 'card-small', text: extra.small }) : null;
    return el(
      'div',
      { class: 'extra' },
      el('h3', { text: extra.title }),
      el('div', { class: 'choice' }, caption, toggle),
      el('p', { text: extra.explanation }),
      small,
      extra.short_guide ? el('small', { class: 'card-small' }, guideLink(extra.short_guide)) : null
    );
  }

  /* Why a card cannot be switched on now: the cards it needs, by their titles. */
  function needsSaid(extra, extras) {
    const titles = extras.filter(other => extra.needs.includes(other.id)).map(other => other.title);
    return filled('Needs {cards} switched on.', { cards: extra.needs_said || listed(titles, 'or') });
  }

  /* One choice's card: its switch (saved when pressed), what it needs and installs, and
     the card it sits inside (a switch inside another's card), if any. */
  function choiceCard(extra, extras) {
    const input = el('input', { type: 'checkbox', 'aria-label': extra.title });
    const caption = el('span', { class: 'caption' });
    const parent = extra.under ? cards.find(card => card.extra.id === extra.under) : null;
    const node = cardNode(extra, parent, input, caption);
    input.addEventListener('change', () => {
      switches[extra.id] = input.checked;
      chosen[extra.id] = input.checked;
      showCards();
      // One after another: two quick presses sent side by side could arrive the other
      // way round, and the one pressed first would be the one saved.
      const change = { [extra.id]: input.checked };
      saving = saving.then(() => save(change));
    });
    // A card of its own that needs another says so, always,
    // so it reads before the card goes grey and nothing moves when it does; a switch
    // inside its card needs no words, the card it is in says it.
    if (!parent && extra.needs?.length)
      node.append(el('small', { class: 'card-small card-needs', text: needsSaid(extra, extras) }));
    if (extra.installs.length) node.append(...installsOf(extra));
    return { extra, input, caption, node, parent };
  }

  /* One card for each part a person can leave out, under the heading of its kind. */
  function buildChoices(extras) {
    const box = $('extras');
    box.replaceChildren();
    cards = [];
    let part = '';
    // The apps are the page; everything after them (the optional extras, the storage
    // extras) is under "More options", closed: a person who wants photos and films reads
    // four cards, not twelve. What is switched on in there is counted on its heading.
    const first = extras.find(extra => extra.part)?.part || '';
    const more = el('div', { class: 'extras more-cards' });
    moreSummary = el('summary', { class: 'more-summary' });
    const folded = el('details', { class: 'more-options', id: 'more-options' }, moreSummary, more);
    for (const extra of extras) {
      const target = extra.part && extra.part !== first ? more : box;
      if (extra.part && extra.part !== part) {
        part = extra.part;
        target.append(el('h2', { class: 'part-title', text: part }));
      }
      const { parent, ...card } = choiceCard(extra, extras);
      if (parent) parent.node.append(card.node);
      else target.append(card.node);
      cards.push({ ...card, more: target === more });
    }
    if (more.children.length) box.append(folded);
    built = true;
    showCards();
  }

  /* The review: what Install will do, as setup's server says it from the settings. */
  function showReview(review) {
    $('review-title').textContent = review.title;
    // A server set up already is changed, not installed: these say so (explanations.py).
    if (review.intro) $('review-intro').textContent = review.intro;
    if (review.note) $('choose-hint').textContent = review.note;
    if (!$('start').disabled) $('start').textContent = review.button;
    startLabel = review.button;
    $('review-sections').replaceChildren(
      ...review.sections.map(section =>
        el(
          'div',
          // Where the files go (first) spans the page instead of a narrow column.
          { class: section.wide ? 'review-part wide' : 'review-part' },
          el('h2', { text: section.title }),
          el('ul', {}, ...section.lines.map(line => el('li', { text: line })))
        )
      )
    );
  }

  function showStage() {
    $('choose-apps').hidden = stage !== 'apps';
    $('review').hidden = stage !== 'review';
  }

  /* Continue and Back are setup's to follow: it asks for the drives between the two
     pages, here and in the terminal, and then says which page is shown. */
  async function press(route, note) {
    try {
      const answer = await post(route, {});
      $(note).textContent = answer.ok === false && answer.reason ? answer.reason : '';
    } catch {
      $(note).textContent = 'Setup didn’t receive that. Try again.';
    }
  }

  /* Setup did not start (the settings file cannot be read right now, or setup has
     started already, said in `reason`): the button is itself again, to press once more. */
  function startAgain(reason) {
    if (reason) $('review-note').textContent = reason;
    $('start').disabled = false;
    $('start').textContent = startLabel;
  }

  async function start() {
    $('start').disabled = true;
    $('start').textContent = 'Starting…';
    try {
      // Every switch saved first; then setup starts only if its choices are still the
      // ones this review was made from (`reviewed`), or it says so and shows the new review.
      await saving;
      const answer = await post('api/start', { choices: chosen, reviewed });
      if (answer.ok === false) startAgain(answer.reason);
    } catch {
      startAgain('');
    }
  }
  $('start').addEventListener('click', () => {
    void start();
  });
  /* Continue: on to the drives and then the review, once the last switch has been saved. */
  $('continue').addEventListener('click', () => {
    void (async () => {
      await saving;
      await press('api/continue', 'choose-note');
    })();
  });
  $('back').addEventListener('click', () => {
    void press('api/back', 'review-note');
  });

  /* ---- a question, answered here or in the terminal */

  function askButtons() {
    return $('ask-yesno').querySelectorAll('button');
  }

  /* The ways to answer: off while an answer is on its way, on again for the next question. */
  function askControls(enabled) {
    for (const id of ['ask-send', 'ask-page-send', 'ask-page-skip', 'ask-page-again']) $(id).disabled = !enabled;
    for (const b of askButtons()) b.disabled = !enabled;
    for (const input of [...Object.values(pageInputs), ...pickInputs]) input.disabled = !enabled;
    for (const option of $('ask-options').children) option.disabled = !enabled;
  }

  /* `fields`: the other answers of a page (the backup times, a password's second entry), sent with the one asked. */
  async function answer(seq, text, skip = false, fields = null, again = false) {
    askControls(false);
    $('ask-note').textContent = skip ? 'Skipped. Setup continues in a moment…' : 'Sent. Setup continues in a moment…';
    if (again) $('ask-note').textContent = 'Scanning for drives…';
    try {
      let body = { seq, text };
      if (again) body = { seq, text: '', again: true };
      else if (skip) body = { seq, text: '', skip: true };
      else if (fields) body = { seq, text, fields };
      const { ok } = await post('api/answer', body);
      if (!ok) $('ask-note').textContent = 'This question was already answered in the terminal.';
    } catch {
      // Not sent: the question is still waiting, so the ways to answer come back on
      // (they stayed off, and the same question on the next poll did not bring them back).
      askControls(true);
      $('ask-note').textContent = NOT_RECEIVED;
    }
  }

  $('ask').addEventListener('submit', e => {
    e.preventDefault();
    if (askedSeq == null) return;
    if (askedQuestion && pageOf(askedQuestion)) void answerPage(askedQuestion);
    else void answer(askedSeq, $('ask-input').value);
  });
  for (const b of askButtons())
    b.addEventListener('click', () => {
      // Yes and No name their token (index.html data-answer); Skip for now sends none.
      if (askedSeq != null) void answer(askedSeq, ANSWER[b.dataset.answer] ?? '', b.id === 'ask-skip');
    });
  $('ask-page-skip').addEventListener('click', () => {
    if (askedSeq == null) return;
    const page = askedQuestion && pageOf(askedQuestion);
    // A question that can wait takes its own "not now" answer (what Enter alone gives in
    // the terminal); a step that is left takes what Ctrl+D gives there.
    if (page?.form === 'ask' && !page.leave && page.skip != null) void answer(askedSeq, page.skip);
    else void answer(askedSeq, '', true);
  });

  // The storage page's "Look again": setup reads the drives anew and shows the page again
  // (a drive formatted or plugged in while the page was open). Nothing chosen on it is sent.
  $('ask-page-again').addEventListener('click', () => {
    if (askedSeq != null) void answer(askedSeq, '', false, null, true);
  });

  /* ---- pages: related questions shown and answered together.
     Each kind of page says what it asks (prompt), draws its rows (build), reads them
     (values), says why they cannot be sent yet (problem), and names its Send button. */

  const PAGES = {
    // When the backups run: three rows.
    backup_times: {
      prompt: () => 'When should backups run? Times use your server’s clock.',
      build: buildBackupTimes,
      values: inputValues,
      problem: backupTimesProblem,
      send: () => 'Save schedule',
      skip: true,
      // Most people keep the times shown, so the note says that first. The skip button
      // (its label from guided_setup.choose_backup_times) keeps the page as it opened.
      note: page =>
        filled(page.kept === 'current' ? KEEP_CURRENT_NOTE : KEEP_SUGGESTED_NOTE, {
          button: skipLabel(page)
        })
    },
    // A password or PIN chosen now: two hidden fields that must match.
    new_password: {
      prompt: page => (page.digits ? 'Create a PIN' : 'Choose a password'),
      build: buildNewPassword,
      values: inputValues,
      problem: newPasswordProblem,
      send: page => (page.digits ? 'Save PIN' : 'Save password'),
      skip: false,
      note: passwordNote
    },
    // One or several of a long list (the download sources): a search box and a list that scrolls.
    pick: {
      prompt: page => page.what,
      build: buildPick,
      values: pickValues,
      problem: pickProblem,
      send: page => (page.multiple ? 'Add selected sources' : 'Use selected source'),
      skip: true,
      note: page =>
        filled(page.multiple ? 'Select as many as you like, or press {button}.' : 'Select one, or press {button}.', {
          button: skipLabel(page)
        })
    }
  };

  // Steps that did not finish: each with its reason, the fix setup knows and "Retry this step".
  PAGES.retry = {
    prompt: page =>
      page.steps.length === 1
        ? filled('Couldn’t finish {step}', { step: page.steps[0].title })
        : 'Some steps couldn’t finish. You can retry each one now.',
    build: buildRetry,
    values: page => ({ answer: page.leave }),
    problem: () => '',
    send: page => (page.leave === ANSWER.no ? 'Continue without retrying' : 'Finish setup'),
    skip: false,
    note: () =>
      'Retry this step runs that step again, then the steps that were waiting for it. Steps that already finished stay finished.'
  };

  // A step that asks you to sign in to apps: each saved login, shown only when asked for.
  PAGES.logins = {
    prompt: () => 'Your login for this step is saved on this server.',
    build: buildLogins,
    values: () => ({ answer: '' }),
    problem: () => '',
    send: () => 'Continue',
    skip: false,
    note: () =>
      'Show login fetches a login from your server. Setup never writes it to a log. Make sure nobody else can see your screen.'
  };

  // A few named values asked together (what one download source needs to sign in).
  PAGES.fields = {
    prompt: page => page.what,
    build: buildFields,
    values: inputValues,
    problem: () => '',
    send: () => 'Save these details',
    skip: true,
    note: page =>
      page.note ||
      filled('Leave a field empty to keep its default. {button} leaves this one out. The others stay as they are.', {
        button: skipLabel(page)
      })
  };

  // A question in its own words (questions.py): a short question, a line under it, and
  // buttons that say what they do, or a box to fill in. Nothing here tells anyone to type.
  PAGES.ask = {
    prompt: page => page.title,
    build: buildAsk,
    values: () => ({ answer: pageInputs.answer ? pageInputs.answer.value : '' }),
    problem: () => '',
    send: page => page.send,
    sends: page => page.kind === 'text' || page.kind === 'secret',
    skip: page => page.leave || page.skip != null,
    note: page => page.hint
  };

  // Several steps about one thing (the phone, the TV): each with a sliding yes of its
  // own, and one Continue. All on yes confirms the part; with some still off, those stay
  // for the next run of setup and the ones marked are kept.
  PAGES.part = {
    prompt: page => page.title,
    build: buildPart,
    values: partValues,
    problem: () => '',
    send: () => 'Continue',
    skip: false,
    note: () =>
      'Slide each step to “done” once you have done it. Steps left on “not yet” come back the next time you run setup.'
  };

  // The drives connected to this PC: one is chosen by clicking it (its number is what the
  // terminal takes). Nothing is typed back: choosing a drive changes nothing on it.
  PAGES.drives = {
    prompt: page => page.what,
    build: buildDrives,
    values: pickValues,
    problem: (page, values) => (values.choice ? '' : 'Select a drive in the list first.'),
    send: () => 'Use this drive',
    skip: page => page.skippable,
    note: page => page.names
  };

  // The logins of the apps: one choice, and a row for each app that is typed in only
  // where the choice or the app needs it.
  PAGES.accounts = {
    prompt: page => page.title,
    build: buildAccounts,
    values: accountsValues,
    problem: accountsProblem,
    send: () => 'Save these logins',
    skip: false,
    note: () =>
      'Passwords stay hidden here and in the terminal, and setup never writes them to a log. Wherever setup asks you to sign in, Show login shows the saved login.'
  };

  // Where everything is stored: a line for each role with the drives to choose from, a
  // line for where each app keeps your files, and the removable drive of the offline copy.
  PAGES.storage = {
    prompt: page => page.title,
    build: buildStorage,
    values: inputValues,
    problem: storageProblem,
    send: () => 'Use these drives',
    skip: false,
    note: page => page.names
  };

  function pageOf(q) {
    return q.page && Object.hasOwn(PAGES, q.page.form) ? q.page : null;
  }

  /* The label of a page's skip button: the page's own, which says what skipping does there
     (questions.py, guided_setup, media-connect.py), or the general one. */
  function skipLabel(page) {
    return page?.skip_label || SKIP_FOR_NOW;
  }

  // The backup times page's note, by what its skip button keeps (page.kept): the times
  // setup suggests on a first run, or the ones the server has now on a later run.
  const KEEP_SUGGESTED_NOTE =
    'These times suit most homes. {button} keeps the times and numbers this page opened with and ignores any changes you make here. To use your changes, press Save schedule.';
  const KEEP_CURRENT_NOTE =
    'These are the times your server uses now. {button} keeps them and ignores any changes you make here. To use your changes, press Save schedule.';

  // What a new password's page says under its boxes: a PIN's length, whether both boxes
  // may be left empty, and that it is never logged.
  const PASSWORD_NOTES = {
    password: 'It stays hidden here and in the terminal, and setup never writes it to a log.',
    pin: 'Use {least} to {most} digits. It stays hidden here and in the terminal, and setup never writes it to a log.',
    optional_pin:
      'Use {least} to {most} digits, or leave both boxes empty to continue without a PIN. It stays hidden here and in the terminal, and setup never writes it to a log.'
  };
  function passwordNote(page) {
    if (!page.digits) return PASSWORD_NOTES.password;
    return filled(PASSWORD_NOTES[page.optional ? 'optional_pin' : 'pin'], { least: page.least, most: page.most });
  }

  function inputValues() {
    return Object.fromEntries(Object.entries(pageInputs).map(([key, input]) => [key, input.value]));
  }

  function nightEnd(page) {
    return String(page.night_end).padStart(2, '0') + ':00';
  }

  function timeInput(key, value, label) {
    const input = el('input', { type: 'time', id: 'ask-page-' + key, step: '60', required: '', 'aria-label': label });
    input.value = value;
    return input;
  }

  /* A row of a page: its title, its inputs, and the lines under them (`note`: one line, or
     a list of whole sentences, each its own line). */
  function row(title, inputs, note) {
    const notes = (Array.isArray(note) ? note : [note]).filter(Boolean);
    return el(
      'div',
      { class: 'row' },
      el('span', { class: 'row-title', text: title }),
      el('span', { class: 'row-inputs' }, ...inputs),
      ...notes.map(text => el('small', { text }))
    );
  }

  /* Each row says what runs at its time, in the words setup says in the terminal
     (guided_setup: daily_said, weekly_said, monthly_said). */
  /* The weekly USB copy's row: only on a server that has the weekly copy, so nobody is
     asked the time of a job that never runs; its inputs keep their times. */
  function weeklyRow(page, day) {
    if (page.weekly_copy === false) return null;
    return row(page.weekly_name, [day, pageInputs.weekly], page.weekly_said);
  }

  function buildBackupTimes(page) {
    const f = page.fields;
    const day = el('select', { id: 'ask-page-weekly_day', 'aria-label': 'Day of the weekly USB copy' });
    for (const name of page.weekdays || []) day.append(el('option', { value: name, text: name }));
    day.value = f.weekly_day;
    pageInputs = {
      daily: timeInput('daily', f.daily, 'Time of the daily backups'),
      weekly_day: day,
      weekly: timeInput('weekly', f.weekly, 'Time of the weekly USB copy'),
      monthly: timeInput('monthly', f.monthly, 'Time of the monthly check')
    };
    // How many nightly backups are kept: a number for each kind, within its limits.
    const counts = (page.counts || []).map(count => {
      const input = el('input', {
        type: 'number',
        id: 'ask-page-keep_' + count.group,
        min: String(count.least),
        max: String(count.most),
        step: '1',
        inputmode: 'numeric',
        'aria-label': filled('Number of {what} to keep', { what: count.what })
      });
      input.value = f['keep_' + count.group] ?? '';
      pageInputs['keep_' + count.group] = input;
      // What the number does, exceptions included: setup's own sentences (guided_setup.count_said),
      // and for an earlier number outside the limits, its review.
      const review = count.review ? [count.review, 'Leave it empty to keep them as they are.'] : [];
      return row(filled('Keep the latest {what}', { what: count.what }), [input], [...count.said, ...review]);
    });
    // What is backed up, where it goes and when: read, not changed here.
    const table = el('div', { class: 'backup-table', id: 'ask-page-backups' });
    for (const line of page.table || [])
      table.append(
        el(
          'div',
          { class: 'backup-row' },
          el('b', { text: line.what }),
          el('span', { text: [line.when, line.kept, line.covers].filter(Boolean).join(' · ') }),
          line.same_drive
            ? el('small', {
                text: 'This backup is on the same drive as the files it protects. If that drive fails, you lose both.'
              })
            : null,
          line.note ? el('small', { text: line.note }) : null
        )
      );
    $('ask-page').replaceChildren(
      row('Daily backups', [pageInputs.daily], page.daily_said),
      weeklyRow(page, day),
      row('Monthly check and updates', [pageInputs.monthly], page.monthly_said),
      ...counts,
      table
    );
  }

  function backupTimesProblem(page, values) {
    for (const key of ['daily', 'weekly', 'monthly'])
      if (!/^\d\d:\d\d$/.test(values[key])) return 'Enter each time in hours and minutes, as HH:MM.';
    if (Number(values.monthly.slice(0, 2)) >= page.night_end)
      return filled('The monthly check must start at night, before {end}.', { end: nightEnd(page) });
    for (const count of page.counts || []) {
      const kept = (values['keep_' + count.group] ?? '').trim();
      // Empty is an answer only where a count from before stays as it is.
      if (kept === '' && count.review) continue;
      if (!/^\d+$/.test(kept) || Number(kept) < count.least || Number(kept) > count.most)
        return filled('Keep the latest {what}: enter a number from {least} to {most}.', {
          what: count.what,
          least: count.least,
          most: count.most
        });
    }
    return '';
  }

  function hiddenInput(key, label) {
    return el('input', { type: 'password', id: 'ask-page-' + key, autocomplete: 'new-password', 'aria-label': label });
  }

  /* Both fields, or only the second when the first was typed in the terminal. */
  function buildNewPassword(page) {
    const first = page.digits ? 'New PIN' : page.what;
    const second = page.again_label || (page.digits ? 'Confirm PIN' : 'Confirm password');
    const again = hiddenInput('again', second);
    if (page.asking === 'again') {
      pageInputs = { again };
      $('ask-page').replaceChildren(row(second, [again], 'You entered the first one in the terminal.'));
      return;
    }
    pageInputs = { password: hiddenInput('password', first), again };
    $('ask-page').replaceChildren(row(first, [pageInputs.password]), row(second, [again]));
  }

  // Why a new password or PIN cannot be sent yet, for each of the two.
  const PASSWORD_PROBLEMS = {
    again: { password: 'Type the same password to confirm it.', pin: 'Type the same PIN to confirm it.' },
    empty: { password: 'Enter the password in both boxes.', pin: 'Enter the PIN in both boxes.' },
    short: {
      password: { one: 'Use at least {count} character.', other: 'Use at least {count} characters.' },
      pin: { one: 'Use at least {count} digit.', other: 'Use at least {count} digits.' }
    },
    long: { one: 'Use at most {count} digit.', other: 'Use at most {count} digits.' },
    differ: {
      password: 'The passwords don’t match. Enter it in both boxes again.',
      pin: 'The PINs don’t match. Enter it in both boxes again.'
    }
  };

  function newPasswordProblem(page, values) {
    const kind = page.digits ? 'pin' : 'password';
    if (page.asking === 'again') return values.again ? '' : PASSWORD_PROBLEMS.again[kind];
    if (page.optional && !values.password && !values.again) return '';
    if (!values.password) return PASSWORD_PROBLEMS.empty[kind];
    if (page.digits && !/^\d+$/.test(values.password)) return 'Use digits only (0 to 9).';
    if (values.password.length < (page.least ?? 1)) return counted(page.least, PASSWORD_PROBLEMS.short[kind]);
    if (page.most && values.password.length > page.most) return counted(page.most, PASSWORD_PROBLEMS.long);
    if (values.password !== values.again) return PASSWORD_PROBLEMS.differ[kind];
    return '';
  }

  /* The list is drawn once; the search box only hides rows, so ticks are kept. */
  function buildPick(page) {
    const kind = page.multiple ? 'checkbox' : 'radio';
    const list = el('div', { class: 'pick', id: 'ask-pick', role: 'group', 'aria-label': page.what });
    pickInputs = [];
    (page.items || []).forEach((item, index) => {
      const input = el('input', { type: kind, name: 'ask-pick', value: String(index + 1) });
      pickInputs.push(input);
      list.append(
        el(
          'label',
          { class: 'pick-row' },
          input,
          el('span', { class: 'pick-name', text: item.label }),
          item.note ? el('small', { text: item.note }) : null
        )
      );
    });
    const count = el('small', { id: 'ask-pick-count', class: 'muted' });
    const search = el('input', {
      type: 'search',
      id: 'ask-pick-search',
      placeholder: counted((page.items || []).length, {
        one: 'Search {count} source',
        other: 'Search {count} sources'
      }),
      'aria-label': 'Search the list'
    });
    const showCount = () => {
      const ticked = pickInputs.filter(input => input.checked).length;
      count.textContent = page.multiple ? counted(ticked, { one: '{count} selected', other: '{count} selected' }) : '';
    };
    // The recommended ones, ticked with one press (a list of row numbers, when there is one).
    const recommended = (page.recommended || []).filter(n => n >= 1 && n <= pickInputs.length);
    const tickRecommended = el('button', {
      type: 'button',
      class: 'secondary',
      id: 'ask-pick-recommended',
      text: counted(recommended.length, {
        one: 'Select the recommended source',
        other: 'Select the {count} recommended sources'
      })
    });
    tickRecommended.hidden = !page.multiple || !recommended.length;
    tickRecommended.addEventListener('click', () => {
      for (const n of recommended) pickInputs[n - 1].checked = true;
      showCount();
    });
    search.addEventListener('input', () => {
      const wanted = search.value.trim().toLowerCase();
      for (const label of list.children) label.hidden = !label.textContent.toLowerCase().includes(wanted);
    });
    // Ticked when the list opens: the recommended ones and those already set up, so
    // pressing the button alone accepts them.
    for (const n of page.ticked || []) if (n >= 1 && n <= pickInputs.length) pickInputs[n - 1].checked = true;
    list.addEventListener('change', showCount);
    showCount();
    pageInputs = { search };
    const advice = page.advice ? el('small', { class: 'muted', id: 'ask-pick-advice', text: page.advice }) : null;
    const top = el('div', { class: 'pick-top' }, search, tickRecommended, count);
    $('ask-page').replaceChildren(...[top, list, advice].filter(Boolean));
  }

  /* The numbers ticked, as the terminal takes them: "3", or "1 4 7". */
  function pickValues() {
    return {
      choice: pickInputs
        .filter(input => input.checked)
        .map(input => input.value)
        .join(' ')
    };
  }

  function pickProblem(page, values) {
    if (values.choice) return '';
    return filled(
      page.multiple ? 'Select at least one source, or press {button}.' : 'Select a source, or press {button}.',
      {
        button: skipLabel(page)
      }
    );
  }

  /* A question's answers: a button for each choice (the first of a yes or no stands
     out), or one box, a password box for something private. */
  function buildAsk(page) {
    pageInputs = {};
    pickInputs = [];
    if (page.kind === 'text' || page.kind === 'secret') {
      const input = el('input', {
        type: page.kind === 'secret' ? 'password' : 'text',
        id: 'ask-page-answer',
        autocomplete: 'off',
        spellcheck: 'false',
        'aria-label': page.title
      });
      pageInputs = { answer: input };
      $('ask-page').replaceChildren(input);
      return;
    }
    const choices = el('div', { class: 'ask-choices', id: 'ask-choices', role: 'group', 'aria-label': page.title });
    page.choices.forEach((choice, index) => {
      const button = el('button', {
        type: 'button',
        // The first stands out where Enter alone takes it in the terminal (a yes or no, and
        // a choice of two whose first is the default): the window says the same default.
        // The question's own main answer when it has one (a yes/no whose default, or safe
        // answer, is no: a drive lost for good, a restore, a NAS disk's password).
        class: (page.main ? choice.answer === page.main : (page.kind === 'yesno' || page.first) && index === 0)
          ? 'primary'
          : 'secondary',
        text: choice.label
      });
      button.addEventListener('click', () => {
        if (askedSeq != null) void answer(askedSeq, choice.answer);
      });
      pickInputs.push(button); // off with the other controls while the answer is on its way
      choices.append(button);
    });
    $('ask-page').replaceChildren(choices);
  }

  /* What the person marked on a part's page, kept for a reload of the window by the
     part's id (only where the browser allows it; without it the switches simply start off). */
  function marked(page, step, value) {
    const key = 'neko-part:' + (page.id ?? page.title) + ':' + step.id;
    try {
      if (value === undefined) return (sessionStorage.getItem(key) ?? keptByTitle(page, step, key)) === 'yes';
      sessionStorage.setItem(key, value ? 'yes' : 'no');
    } catch {
      /* no storage here: nothing is remembered */
    }
    return value === true;
  }

  /* A mark a window of 2.0.0-rc.13 or earlier kept under the part's title (a page of that
     setup has no id): moved over to the part's id, and its value. */
  function keptByTitle(page, step, key) {
    if (page.id == null) return null;
    const old = 'neko-part:' + page.title + ':' + step.id;
    const value = sessionStorage.getItem(old);
    if (value != null) {
      sessionStorage.setItem(key, value);
      sessionStorage.removeItem(old);
    }
    return value;
  }

  // Each QR code on a phone step says what scanning it does.
  const STORE_CAPTIONS = {
    iphone: 'Install {app} on an iPhone',
    android: 'Install {app} on an Android phone',
    other: 'Install {app} ({phone})'
  };
  const SERVER_ADDRESS_CODE = 'Scan to open the server address';

  /* One card for each step of a part: its title, what to do, and its switch. The caption
     beside the switch has a fixed box (setup.css), so sliding it moves nothing. */
  let partSwitches = [];
  /* What a step of a part has besides its lines: an address to open on the phone, with
     its QR code, and "Show login" for the login it is signed in with. */
  function stepExtras(step) {
    const parts = [];
    // The phone's app in its store: a code to scan for an iPhone, one for an Android phone.
    const stores = (step.stores || []).filter(store => qrPicture(store.qr));
    if (stores.length) {
      parts.push(
        el(
          'div',
          { class: 'step-stores' },
          el('small', { class: 'muted', text: 'To install the app, scan the code for your phone with its camera.' }),
          ...stores.map(store => {
            const caption = filled(STORE_CAPTIONS[store.phone_id] ?? STORE_CAPTIONS.other, {
              app: store.app,
              phone: store.phone
            });
            const code = el('img', { class: 'login-qr', alt: caption, width: '120', height: '120' });
            code.src = qrPicture(store.qr);
            return el('figure', { class: 'step-store' }, code, el('figcaption', { text: caption }));
          })
        )
      );
    }
    if (step.address) {
      const address = el(
        'div',
        { class: 'step-address' },
        el('small', { class: 'muted', text: 'Server address to enter in the app:' }),
        el('code', { text: step.address })
      );
      if (qrPicture(step.qr)) {
        const code = el('img', { class: 'login-qr', alt: SERVER_ADDRESS_CODE, width: '120', height: '120' });
        code.src = qrPicture(step.qr);
        address.append(el('figure', { class: 'step-store' }, code, el('figcaption', { text: SERVER_ADDRESS_CODE })));
      }
      parts.push(address);
    }
    if (step.login) {
      // The username and the password are on the step's own card from the start, beside
      // the app and its address, so the person sees what to sign in with; Hide takes them away.
      const { shown, button, note, show } = loginParts(step.login);
      parts.push(el('div', { class: 'row-inputs' }, button, note), shown);
      void show();
    }
    return parts;
  }

  function buildPart(page) {
    pageInputs = {};
    pickInputs = [];
    partSwitches = [];
    const cards = page.steps.map((step, index) => {
      const input = el('input', {
        type: 'checkbox',
        role: 'switch',
        id: 'part-' + step.id,
        'aria-label': filled('Done: {step}', { step: step.title })
      });
      input.value = step.id;
      input.checked = step.done || marked(page, step);
      const caption = el('span', { class: 'caption', text: input.checked ? 'done' : 'not yet' });
      input.addEventListener('change', () => {
        caption.textContent = input.checked ? 'done' : 'not yet';
        marked(page, step, input.checked);
      });
      if (step.done) input.disabled = true;
      else pickInputs.push(input); // off with the other controls while the answer is on its way
      partSwitches.push(input);
      return el(
        'div',
        { class: 'retry part-step' },
        el('div', {
          class: 'row-title',
          text: filled(step.done ? '{number}. {step} (done last time)' : '{number}. {step}', {
            number: index + 1,
            step: step.title
          })
        }),
        step.done ? null : el('ul', {}, ...step.lines.map(line => el('li', { text: line }))),
        ...(step.done ? [] : stepExtras(step)),
        el('div', { class: 'choice' }, caption, el('label', { class: 'switch' }, input, el('span')))
      );
    });
    // What setup checked itself, above the steps: passed, not yet, or not known (never
    // shown as passed), each with its reason and what to do next.
    const marks = { pass: '✓', fail: '✕', unknown: '?' };
    const status = (page.status || []).map(line =>
      el(
        'div',
        { class: 'status-row ' + (marks[line.status] ? line.status : 'unknown') },
        el('span', { class: 'status-mark', text: marks[line.status] || '?' }),
        el('b', { text: line.title }),
        el('span', { text: line.reason }),
        line.next ? el('small', { text: line.next }) : null,
        line.shows ? el('small', { text: line.shows }) : null
      )
    );
    const checked = status.length ? [el('div', { class: 'status-rows', id: 'ask-page-status' }, ...status)] : [];
    $('ask-page').replaceChildren(...checked, ...cards);
  }

  /* Yes when every switch is on; the steps marked go along either way. */
  function partValues() {
    return {
      answer: partSwitches.every(input => input.checked) ? ANSWER.yes : ANSWER.no,
      done: partSwitches
        .filter(input => input.checked)
        .map(input => input.value)
        .join(' ')
    };
  }

  /* One card for each drive: what it is, what is on it, the role it has already, and why
     it cannot be the one asked for (such a card cannot be chosen). */
  function buildDrives(page) {
    pickInputs = [];
    pageInputs = {};
    const list = el('div', { class: 'pick drives', id: 'ask-pick', role: 'group', 'aria-label': page.what });
    for (const drive of page.rows) {
      const input = el('input', { type: 'radio', name: 'ask-pick', value: String(drive.number) });
      input.disabled = !!drive.why;
      // Only the ones that can be chosen are switched off and on again around an answer.
      if (!drive.why) pickInputs.push(input);
      // In plain words: what it is and how it stands; its filesystem and ID are in its details.
      const facts = [
        drive.why ? filled('Can’t be used for this: {why}', { why: drive.why }) : drive.state,
        drive.caution
      ].filter(Boolean);
      list.append(
        el(
          'label',
          { class: drive.why ? 'pick-row drive off' : 'pick-row drive' },
          input,
          el('span', {
            class: 'pick-name',
            text: filled('{number} · {drive}', { number: drive.number, drive: drive.what })
          }),
          ...facts.map(text => el('small', { text })),
          driveDetails(drive)
        )
      );
    }
    const parts = [page.needs ? el('p', { class: 'drives-needs', text: page.needs }) : null, list];
    $('ask-page').replaceChildren(...parts.filter(Boolean));
  }

  /* The accounts page. The choice is two radio buttons; under it a row for each app. With
     strong passwords made for you a row only says so, unless the app has data already:
     then its current login is typed in, as in every row with your own logins. */
  let accountRows = [];
  function buildAccounts(page) {
    pickInputs = [];
    pageInputs = {};
    accountRows = [];
    const choice = el('div', { class: 'ask-choices accounts-mode', role: 'radiogroup', 'aria-label': page.title });
    for (const [value, label] of page.choices) {
      const input = el('input', { type: 'radio', name: 'accounts-mode', value, id: 'ask-page-mode-' + value });
      input.checked = (page.fields.mode || '1') === value;
      input.addEventListener('change', showAccountRows);
      pickInputs.push(input);
      choice.append(el('label', { class: 'pick-row' }, input, el('span', { class: 'pick-name', text: label })));
    }
    // The rows to fill in first (the backup password, an app with data already): with
    // strong passwords made for you, the rest are one line under them, not a row each, so
    // the one box to fill is not buried under rows that all say the same.
    const typedFirst = app => (app.always || app.existing ? 0 : 1);
    const apps = [...page.apps].sort((a, b) => typedFirst(a) - typedFirst(b));
    const rows = el('div', { class: 'storage accounts', id: 'ask-page-accounts' });
    for (const app of apps) rows.append(accountRow(page, app));
    const made = el('p', { class: 'drives-needs accounts-made', id: 'ask-page-made' });
    const problem = el('p', { class: 'drives-needs account-problem', text: page.fields.problem || '' });
    $('ask-page').replaceChildren(el('p', { class: 'drives-needs', text: page.hint }), choice, rows, made, problem);
    showAccountRows();
  }

  // What a password box asks for: a PIN, a password of at least n characters, or a password.
  function passwordHint(app) {
    if (app.pin) return 'New PIN (6 to 8 digits)';
    return app.least ? filled('Password (at least {least} characters)', { least: app.least }) : 'Password';
  }

  /* One app's row of the accounts page: its user name (or none, for a secret of the server
     itself), the password typed twice, and what is made when it is not typed. */
  function accountRow(page, app) {
    const user = el('input', {
      type: app.email ? 'email' : 'text',
      id: 'ask-page-user:' + app.id,
      autocomplete: 'off',
      spellcheck: 'false',
      placeholder: app.email ? filled('Email to sign in to {app}', { app: app.name }) : 'Username',
      'aria-label': filled(app.email ? 'Email to sign in to {app}' : 'Username for {app}', { app: app.name })
    });
    user.value = page.fields['user:' + app.id] || '';
    const password = hiddenInput(
      'pass:' + app.id,
      filled(app.pin ? 'New PIN for {app}' : 'Password for {app}', { app: app.name })
    );
    const again = hiddenInput(
      'again:' + app.id,
      filled(app.pin ? 'Confirm PIN for {app}' : 'Confirm password for {app}', { app: app.name })
    );
    password.placeholder = passwordHint(app);
    again.placeholder = app.pin ? 'Confirm PIN' : 'Confirm password';
    // A secret of the server itself (the dashboard PIN, the shared folders' password): no user name.
    if (app.secret_only) user.hidden = true;
    const madeWords = app.pin
      ? 'Setup creates a PIN for you. It lets you restart apps from the dashboard. Show login shows it at the end of setup.'
      : 'Setup creates a strong password and saves it for you.';
    const made = el('small', { text: madeWords });
    const typed = el('span', { class: 'row-inputs account-inputs' }, user, password, again);
    const node = el(
      'div',
      { class: 'row' },
      el('span', { class: 'row-title', text: app.name }),
      typed,
      made,
      app.existing ? el('small', { text: page.existing }) : null,
      // Why a row is typed in with either choice (the backup password: never made for you).
      app.note ? el('small', { text: app.note }) : null
    );
    accountRows.push({ app, user, password, again, typed, made, node });
    // Off with the other controls while the answer is on its way.
    Object.assign(pageInputs, { ['user:' + app.id]: user, ['pass:' + app.id]: password, ['again:' + app.id]: again });
    return node;
  }

  function accountsMode() {
    return pickInputs.find(input => input.checked)?.value || '';
  }

  /* A row is typed in with your own logins, and always for an app that has data already
     and for the backup password. */
  function showAccountRows() {
    const madeFor = [];
    for (const row of accountRows) {
      const typed = accountsMode() === '2' || row.app.existing || row.app.always;
      row.typed.hidden = !typed;
      row.made.hidden = typed;
      row.node.hidden = !typed;
      if (!typed) madeFor.push(row.app.name);
    }
    const made = $('ask-page-made');
    made.hidden = !madeFor.length;
    made.textContent = madeFor.length
      ? filled(
          'Setup creates and saves these for you: {apps}. You don’t need to enter anything for them. Show login shows each one when you need it.',
          { apps: listed(madeFor, 'plain') }
        )
      : '';
  }

  function accountsValues() {
    const values = { mode: accountsMode() };
    for (const row of accountRows) {
      values['user:' + row.app.id] = row.user.value;
      values['pass:' + row.app.id] = row.password.value;
      values['again:' + row.app.id] = row.again.value;
    }
    return values;
  }

  function accountsProblem(page, values) {
    if (!values.mode) return 'Choose one of the two options first.';
    for (const row of accountRows) {
      const problem = row.typed.hidden ? '' : accountRowProblem(row.app, values);
      if (problem) return problem;
    }
    return '';
  }

  /* What is wrong with one typed-in row of the accounts page, or ''. */
  function accountRowProblem(app, values) {
    const user = values['user:' + app.id];
    const password = values['pass:' + app.id];
    const again = values['again:' + app.id];
    const named = { app: asGiven(app.name), least: app.least };
    if (!app.secret_only && !user.trim())
      return filled(app.email ? '{app}: enter the email.' : '{app}: enter the username.', named);
    // No PIN is a choice: phones can then only look at the dashboard.
    if (app.pin && !password && !again) return '';
    if (!password) return filled(app.pin ? '{app}: enter a PIN.' : '{app}: enter a password.', named);
    if (app.least && password.length < app.least) return filled('{app}: use at least {least} characters.', named);
    if (password !== again)
      return filled(app.pin ? '{app}: the PINs don’t match.' : '{app}: the passwords don’t match.', named);
    return '';
  }

  /* A list to choose from; an option that cannot be chosen says why and is off. */
  function chooser(key, label, options, value) {
    const select = el('select', { id: 'ask-page-' + key, 'aria-label': label });
    for (const option of options) {
      const node = el('option', { value: option.value, text: option.text });
      node.disabled = !!option.off;
      select.append(node);
    }
    select.value = value ?? '';
    pageInputs[key] = select;
    return select;
  }

  /* A drive's details (Linux's name for it, its filesystem and ID), folded away under its
     line. A setup of 2.0.0-rc.13 or earlier sends them with the terminal's heading only. */
  function driveDetails(drive) {
    return el(
      'details',
      { class: 'drive-details' },
      el('summary', { text: 'Technical details' }),
      el('small', { text: drive.about ?? drive.details.replace(/^Details: /, '') })
    );
  }

  /* A drive as a line of the storage page lists it: why it cannot have the role, or that it
     is the one chosen before or recommended. */
  function driveOption(drive, role) {
    if (drive.why) return '{number} · {drive} (can’t be used: {why})';
    if (String(drive.number) !== role.recommended) return '{number} · {drive}';
    return role.before ? '{number} · {drive} (chosen before)' : '{number} · {drive} (recommended)';
  }

  /* How the chosen drive stands, under its line (it changes with the choice). */
  function driveFacts(role, select, facts) {
    const drive = role.rows.find(row => String(row.number) === select.value);
    // When the caution already names the drive's state, the state is not said again before it.
    const said = drive && stateInCaution(drive) ? '' : drive?.state;
    facts.textContent = drive ? [said, drive.caution].filter(Boolean).join(' · ') : '';
    if (drive) facts.append(driveDetails(drive));
  }

  /* Whether a drive's caution says how it stands already (setup says so; a setup of
     2.0.0-rc.13 or earlier does not, and its words are compared). */
  function stateInCaution(drive) {
    if (typeof drive.state_in_caution === 'boolean') return drive.state_in_caution;
    return !!(drive.state && drive.caution?.includes(drive.state));
  }

  /* The drives no line of the storage page can use, each with why and how to make it
     usable (a new disk with no filesystem: the command to format it). The lists name such
     a drive with the first sentence of why only, and it cannot be chosen there, so this is
     where the page says how to make it usable. */
  function unusableDrives(page) {
    const seen = new Map();
    for (const role of page.roles) {
      for (const drive of role.rows) {
        const before = seen.get(drive.number) || { what: drive.what, why: drive.why || '', usable: false };
        seen.set(drive.number, {
          what: drive.what,
          why: (drive.why || '').length > before.why.length ? drive.why : before.why,
          usable: before.usable || !drive.why
        });
      }
    }
    const unusable = [...seen.values()].filter(drive => !drive.usable && drive.why);
    if (!unusable.length) return [];
    return [
      el('p', { class: 'drives-needs', text: 'Cannot be used yet:' }),
      ...unusable.map(drive => el('p', { class: 'drives-needs', text: drive.what + ': ' + drive.why }))
    ];
  }

  /* The storage page: every line is a list to choose from. A drive is named by what it
     is (its size, kind and model), with its number in the terminal's list; one that
     cannot have the role is in the list with the reason, and cannot be chosen. */
  function buildStorage(page) {
    pickInputs = [];
    pageInputs = {};
    const rows = [el('p', { class: 'drives-needs', text: page.hint })];
    for (const role of page.roles) {
      const options = role.rows.map(drive => ({
        value: String(drive.number),
        text: filled(driveOption(drive, role), {
          number: drive.number,
          drive: drive.what,
          why: drive.why_short ?? drive.why
        }),
        off: drive.why
      }));
      options.unshift({ value: '', text: role.optional ? 'None for now' : 'Select a drive…' });
      // The recommended drive is chosen already: a person who changes nothing gets a sensible layout.
      const select = chooser(role.key, role.title, options, page.fields[role.key] || role.recommended || '');
      const facts = el('small', { class: 'drive-facts', id: 'ask-page-' + role.key + '-facts' });
      select.addEventListener('change', () => driveFacts(role, select, facts));
      driveFacts(role, select, facts);
      // How the drive stands ("ready to use", Details) goes inside its line, not apart under it.
      const line = row(role.title, [select], [role.said, role.needs]);
      line.append(facts);
      rows.push(line);
      select.addEventListener('change', () => offTaken(page));
    }
    if (page.places.length)
      rows.push(
        el('p', {
          class: 'drives-needs',
          text: 'Where each app stores its files. The recommended place is already selected. Change it only if you want to.'
        })
      );
    for (const place of page.places) {
      const options = place.options.map(([value, text]) => ({ value, text }));
      const select = chooser(place.key, place.title, options, page.fields[place.key] || place.recommended || '');
      select.addEventListener('change', () => offTaken(page));
      // Files kept on the backups' drive: what that means for their backup, said while it is chosen.
      const beside = el('small', { class: 'drive-facts', id: 'ask-page-' + place.key + '-facts' });
      const say = () => {
        beside.textContent = select.value === 'media' ? place.beside_backup || '' : '';
      };
      select.addEventListener('change', say);
      say();
      if (place.install) {
        // A row of the table: the drive the group's apps are installed on, and the drive its files are on.
        const options = place.install.options.map(([value, text]) => ({ value, text }));
        const installed = chooser(
          place.install.key,
          filled('{group}: installed on', { group: place.group }),
          options,
          page.fields[place.install.key]
        );
        rows.push(
          row(
            place.group,
            [
              el('span', { class: 'pair-title', text: 'Installed on' }),
              installed,
              el('span', { class: 'pair-title', text: 'Files on' }),
              select
            ],
            ''
          ),
          beside
        );
      } else rows.push(row(place.title, [select], ''), beside);
    }
    rows.push(...unusableDrives(page), el('p', { class: 'drives-needs', text: page.network }));
    $('ask-page').replaceChildren(el('div', { class: 'storage' }, ...rows));
    offTaken(page);
  }

  /* "On a separate drive: 2 · ..." is not on offer while drive 2 has a line of its own
     above (the apps drive, say): it is said so, and cannot be chosen, so it does not read
     as a third drive beside the two already chosen. */
  function offTaken(page) {
    const taken = takenDrives(page);
    for (const place of page.places) {
      const select = pageInputs[place.key];
      for (const option of select?.children ?? []) markTaken(option, taken);
      if (select?.selectedOptions?.[0]?.disabled) select.value = place.recommended || '';
    }
  }

  // Each drive chosen for a role, by its number: the role as a sentence names it ("the apps
  // drive", modules/storage.py PAGE_ROLES_IN_SENTENCE).
  function takenDrives(page) {
    const taken = {};
    for (const role of page.roles) {
      const value = pageInputs[role.key]?.value;
      if (value && !taken[value]) taken[value] = role.in_sentence;
    }
    return taken;
  }

  // An option "drive:N" is turned off, and says why, while drive N has a role.
  function markTaken(option, taken) {
    const value = String(option.value ?? '');
    if (!value.startsWith('drive:')) return;
    const role = taken[value.slice('drive:'.length)];
    option.base ??= option.textContent;
    option.disabled = !!role;
    option.textContent = role ? filled('{option} (already {role})', { option: option.base, role }) : option.base;
  }

  /* A role without a drive is said before anything is sent, and so is the offline backup on
     a drive of another line: it must be a drive of its own. The apps and the backups may
     share one drive (setup says what that means). */
  function storageProblem(page, values) {
    const chosen = {};
    for (const role of page.roles) {
      const value = values[role.key];
      if (!value && !role.optional) return filled('Select a drive for “{line}” first.', { line: role.title });
      const shareable = role.key === 'media_hdd' && chosen[value]?.key === 'data_ssd';
      if (value && chosen[value] && !shareable)
        return filled('One drive can’t be both “{first}” and “{second}”.', {
          first: chosen[value].title,
          second: role.title
        });
      if (value && !chosen[value]) chosen[value] = role;
    }
    // A drive of its own for an app's files cannot be the USB backup drive.
    for (const place of page.places) {
      const value = values[place.key] || '';
      if (value.startsWith('drive:') && values.usb && value.slice(6) === values.usb)
        return filled('The drive for “{place}” can’t also be the USB backup drive.', { place: place.title });
    }
    return '';
  }

  /* One card for each step: why it stopped, what usually fixes it, and its Retry button
     (the button under the cards leaves them as they are). */
  function buildRetry(page) {
    pageInputs = {};
    pickInputs = [];
    const cards = page.steps.map(step => {
      const button = el('button', { type: 'button', class: 'primary', text: 'Retry this step' });
      button.addEventListener('click', () => {
        if (askedSeq != null) void answer(askedSeq, step.answer);
      });
      pickInputs.push(button); // off with the other controls while an answer is on its way
      if (step.card)
        return el(
          'div',
          { class: 'retry' },
          el('div', { class: 'row-title', text: step.title + (step.card.optional ? ' (optional)' : '') }),
          ...cardParts(step.card).filter(Boolean),
          button
        );
      const fix = step.fix
        ? el(
            'div',
            { class: 'retry-fix' },
            el('b', { text: filled('What usually fixes it: {fix}', { fix: step.fix.title }) }),
            el('ol', {}, ...step.fix.steps.map(line => el('li', { text: line })))
          )
        : null;
      return el(
        'div',
        { class: 'retry' },
        el('div', { class: 'row-title', text: step.title }),
        el('p', { class: 'retry-why', text: step.reason }),
        fix,
        button
      );
    });
    $('ask-page').replaceChildren(...cards);
  }

  /* "Show login" for one saved login: the button, where the login appears until Hide,
     and a line for when it cannot be fetched. */
  function loginParts(id) {
    const shown = el('div', { class: 'login-shown' });
    shown.hidden = true;
    const button = el('button', { type: 'button', class: 'secondary', text: 'Show login' });
    const note = el('small', { class: 'muted' });
    const hide = () => {
      shown.replaceChildren();
      shown.hidden = true;
      button.textContent = 'Show login';
    };
    const show = async () => {
      note.textContent = '';
      let login = null;
      try {
        login = await post('api/login', { app: id });
      } catch {
        /* said below */
      }
      if (!login?.ok) {
        note.textContent = login?.reason || 'Setup couldn’t fetch the login. Try again, or show it in the terminal.';
        return;
      }
      showLogin(shown, login);
      button.textContent = 'Hide';
    };
    button.addEventListener('click', () => (shown.hidden ? show() : hide()));
    return { shown, button, note, show };
  }

  /* A card for one saved login: its name and username, and "Show login", which asks
     setup's own server for the password and shows it until Hide. */
  function loginCard(app) {
    const { shown, button, note } = loginParts(app.id);
    return el(
      'div',
      { class: 'retry login' },
      el('div', { class: 'row-title', text: app.title }),
      el('p', { class: 'retry-why', text: 'Username: ' + app.username }),
      shown,
      button,
      note
    );
  }

  function buildLogins(page) {
    pageInputs = {};
    pickInputs = [];
    $('ask-page').replaceChildren(...page.apps.map(loginCard));
  }

  /* A step that sends you to a page in your browser (guided_setup.handoff). The window
     shows, in one place: what to do and why (the Tailscale steps), the address as a link to click
     or copy (with its QR code there), "Open again", which asks setup to open it once
     more, "Check again", which runs the step's check without opening anything, and
     "Show login" for the step's saved login. Setup knows only that it opened the page,
     not whether that tab is still open, so nothing here says it is. */
  function buildHandoff(page) {
    const target = $('ask-handoff');
    const shown = page?.handoff;
    target.hidden = !shown;
    if (!shown) {
      target.replaceChildren();
      return;
    }
    const parts = [];
    if (shown.why) parts.push(el('p', { class: 'retry-why', text: shown.why }));
    const steps = shown.steps || [];
    if (steps.length)
      parts.push(
        el('ol', { class: 'handoff-steps', id: 'ask-handoff-steps' }, ...steps.map(line => el('li', { text: line })))
      );
    const links = shown.links || [];
    parts.push(...links.map(handoffLink));
    if (steps.length && !links.length && shown.missing) parts.push(el('p', { class: 'muted', text: shown.missing }));
    const buttons = [];
    if (shown.open) buttons.push(handoffButton(ANSWER.open, 'Open page again', 'Opening the page again…'));
    if (shown.check) buttons.push(handoffButton(ANSWER.check, 'Check again', 'Checking again…'));
    if (buttons.length) parts.push(el('div', { class: 'row-inputs' }, ...buttons));
    parts.push(...(shown.logins || []).map(loginCard));
    target.replaceChildren(...parts);
  }

  /* A QR code as setup draws it: an SVG picture in the answer itself. Anything else
     (an address to load from, a script) is not a QR code, and shows nothing. */
  function qrPicture(value) {
    const picture = String(value || '');
    return /^data:image\/svg\+xml;base64,[A-Za-z0-9+/]+=*$/.test(picture) ? picture : '';
  }

  /* The page's address as text to copy (with Copy), and its QR code when setup made one.
     Not a link: the address comes from setup's answer, and "Open again" opens it in the
     browser setup started, so the window never turns that text into something to click. */
  function handoffLink(link) {
    const box = el(
      'div',
      { class: 'step-address' },
      loginValue('The page for this step. Copy it into your browser.', String(link.url || ''), 'step-url')
    );
    if (qrPicture(link.qr)) {
      const code = el('img', { class: 'login-qr', alt: 'The address as a QR code', width: '140', height: '140' });
      code.src = qrPicture(link.qr);
      box.append(code);
    }
    return box;
  }

  /* "Open again" and "Check again": the answer each stands for (ANSWER), sent as it is. */
  function handoffButton(word, label, note) {
    const button = el('button', { type: 'button', class: 'secondary', id: 'ask-handoff-' + word, text: label });
    button.addEventListener('click', () => {
      if (askedSeq == null) return;
      void answer(askedSeq, word);
      $('ask-note').textContent = note;
    });
    pickInputs.push(button); // off with the other controls while the answer is on its way
    return button;
  }

  /* One of a login's two values, as large text a phone's camera reads, with Copy.
     `look`: the field's class (a page's address is smaller text, the whole of it shown). */
  function loginValue(name, value, look = 'login-password') {
    const field = el('input', { type: 'text', readonly: '', 'aria-label': name, class: look });
    field.value = value;
    const copy = el('button', { type: 'button', class: 'secondary', text: 'Copy' });
    copy.addEventListener('click', async () => {
      try {
        await navigator.clipboard.writeText(value);
        copy.textContent = 'Copied';
      } catch {
        field.select?.();
        copy.textContent = 'Select and copy it yourself';
      }
    });
    return el(
      'div',
      { class: 'login-value' },
      el('small', { class: 'muted', text: name }),
      el('div', { class: 'row-inputs' }, field, copy)
    );
  }

  /* The username and the password as text to copy, far apart (setup.css): a phone's
     camera pointed at one does not take the other with it. No QR code of either: the
     page's codes are for the phone's apps and the server's address. */
  function showLogin(target, login) {
    // The line of help is first: nothing else stands near the password.
    target.replaceChildren(
      el('small', {
        text: 'To copy one to a phone, point its camera at the text, hold on it and copy it. Capital letters matter.'
      }),
      loginValue('Username', login.username),
      el('div', { class: 'login-apart', 'aria-hidden': 'true' }),
      loginValue('Password', login.password)
    );
    target.hidden = false;
  }

  /* One row for each value; a login's value is typed hidden. */
  function buildFields(page) {
    pageInputs = {};
    const rows = page.rows.map(field => {
      const input = el('input', {
        type: field.secret ? 'password' : 'text',
        id: 'ask-page-' + field.key,
        autocomplete: 'off',
        spellcheck: 'false',
        'aria-label': field.label
      });
      pageInputs[field.key] = input;
      return row(field.label, [input], field.secret ? 'Hidden, and setup never writes it to a log.' : '');
    });
    // What to do first (the steps of a form), above its boxes.
    const steps = (page.lines || []).length
      ? [el('ul', { class: 'form-steps', id: 'ask-page-steps' }, ...page.lines.map(line => el('li', { text: line })))]
      : [];
    $('ask-page').replaceChildren(...steps, ...rows);
  }

  async function answerPage(q) {
    const page = pageOf(q);
    const kind = PAGES[page.form];
    const values = kind.values(page);
    const problem = kind.problem(page, values);
    if (problem) {
      $('ask-note').textContent = problem;
      $('ask-note').className = 'muted small problem';
      return;
    }
    // The terminal's prompt stands for one field: its answer is that value, the rest ride along.
    await answer(q.seq, values[page.asking] ?? '', false, values);
  }

  /* A step you confirm yourself (the phone, a TV test) can be left for later: the
     window's "Skip for now" does what Ctrl+D in the terminal does. */
  function canSkip(q, form) {
    return form.kind === 'yesno' && q.page?.form === 'confirm_step';
  }

  function askNote(q, yesno) {
    if (q.secret) return 'The terminal doesn’t show it either.';
    if (yesno) return '';
    return 'If you leave it empty, setup uses its suggestion, where it has one.';
  }

  /* ---- a question as setup says it: no terminal text in the window.
     The terminal's words are for typing: how to answer there ("[yes/no]", "Enter alone
     skips"), its headings, its echo of the window's answers, its numbered lists and Linux's
     device details. Setup says what a question is (setup_progress.asked_as: its kind, its
     words for the window, its choices, what an empty answer takes) and the kind of each
     line before it (setup_progress.lines_as), so the window draws its own buttons and
     lists and leaves the terminal's own lines out. What setup says nothing about is read
     from its words, as the window of 2.0.0-rc.13 read them (unsaidForm, unsaidLineKind). */

  // The kinds of line that are about the terminal alone. A numbered choice is one too,
  // where the window shows it as a button.
  const TERMINAL_KINDS = new Set(['echo', 'heading', 'rule', 'title', 'details', 'terminal']);

  // The question's form: {kind, text, choices: [{answer, label}], default}.
  function formOf(q) {
    return q.window ?? unsaidForm(q);
  }

  // The lines the terminal printed before the question, each {text, kind}.
  function linesOf(q) {
    const lines = Array.isArray(q.lines) ? q.lines : (q.context || []).map(text => ({ text, kind: null }));
    return lines.map(line => ({ text: String(line.text ?? ''), kind: line.kind || unsaidLineKind(line.text) }));
  }

  // The words of the lines a person reads here. `buttons`: the numbered choices are the
  // window's buttons, so not said again as lines.
  function plainLines(lines, buttons = false) {
    return lines
      .filter(line => !TERMINAL_KINDS.has(line.kind) && !(buttons && line.kind === 'choice'))
      .map(line => line.text.trim())
      .filter(Boolean);
  }

  /* The choices of a question that are pressed instead of typed (the drives, a menu's
     lines): each puts its answer in the field, ready to send. */
  function showChoices(choices) {
    const target = $('ask-options');
    target.hidden = !choices.length;
    target.replaceChildren();
    for (const choice of choices) {
      const button = el(
        'button',
        { type: 'button', class: 'option' },
        el('b', { text: choice.answer }),
        el('span', { text: choice.label })
      );
      button.addEventListener('click', () => {
        $('ask-input').value = choice.answer;
        for (const other of target.children) other.className = other === button ? 'option picked' : 'option';
        $('ask-send').focus();
      });
      target.append(button);
    }
  }

  function showPage(q, page) {
    const kind = page ? PAGES[page.form] : null;
    $('ask-page').hidden = !page;
    $('ask-page-actions').hidden = !page;
    pageInputs = {};
    pickInputs = [];
    // A page's rows are inputs of the same form: hidden, a required one would still
    // stop every later Send, so off the page they go.
    if (!page) {
      $('ask-page').replaceChildren();
      return;
    }
    kind.build(page);
    $('ask-page-send').textContent = kind.send(page);
    $('ask-page-send').hidden = kind.sends ? !kind.sends(page) : false;
    $('ask-page-skip').hidden = !(typeof kind.skip === 'function' ? kind.skip(page) : kind.skip);
    $('ask-page-skip').textContent = skipLabel(page);
    $('ask-page-again').hidden = page.again !== true;
  }

  const SAID_LINES = 3; // more than this since the last answer is a listing, not a reply to it

  /* A question in its own words (an 'ask' page) hides the terminal's text above it. What the
     terminal said back to the last answer is shown, though: why it was not taken ("D:/Movies
     is not a folder on this PC"), or why the next question comes ("... may read /srv/films
     but not write there"). Only the lines after the window's last answer, and only a few:
     a list is not a reply. */
  function showSaid(page, lines) {
    let said = [];
    if (page?.form === 'ask' && !page.above) {
      const echoed = lines.map(line => line.kind === 'echo').lastIndexOf(true);
      said = plainLines(lines.slice(echoed + 1));
      if (said.length > SAID_LINES) said = [];
    }
    $('ask-said').textContent = said.join(' ');
    $('ask-said').hidden = !said.length;
  }

  function showQuestion(q, current) {
    const form = $('ask');
    if (!q) {
      form.hidden = true;
      askedSeq = null;
      askedQuestion = null;
      pageInputs = {};
      return;
    }
    form.hidden = false;
    if (q.seq === askedSeq) return; // already on screen; keep what is being typed
    askedSeq = q.seq;
    askedQuestion = q;
    const page = pageOf(q);
    const asked = formOf(q);
    showContext(page, asked, linesOf(q));
    const label = page?.form === 'storage' ? 'Your drives' : 'Question';
    $('ask-label').textContent = current ? filled('{label} · {step}', { label, step: current.title }) : label;
    $('ask-prompt').textContent = promptOf(q, page, asked);
    const yesno = asked.kind === 'yesno' && !page; // a page has its own buttons
    $('ask-answer').hidden = yesno || !!page;
    $('ask-yesno').hidden = !yesno;
    $('ask-skip').hidden = !canSkip(q, asked);
    $('ask-skip').textContent = skipLabel(q.page);
    showPage(q, page);
    buildHandoff(q.page);
    showChoices(page || yesno ? [] : asked.choices);
    const input = $('ask-input');
    input.type = q.secret ? 'password' : 'text';
    input.value = '';
    input.placeholder =
      q.secret || !asked.default ? '' : filled('Leave it empty to use {value}', { value: asked.default });
    input.disabled = false;
    askControls(true);
    $('ask-note').textContent = page ? PAGES[page.form].note(page) : askNote(q, yesno);
    $('ask-note').className = 'muted small';
    if (page) Object.values(pageInputs)[0]?.focus();
    else if (!yesno) input.focus();
  }

  // What the terminal said before the question, where it is about the question.
  function showContext(page, asked, lines) {
    const context = $('ask-context');
    // The terminal's echo of answers the window gave ("... 03:00  (from the setup window)") is
    // the terminal's record, not news, so it is left out: a page answered all at once would
    // otherwise leave a block of them above the next question.
    const buttons = !page && asked.kind !== 'yesno' && asked.choices.length > 0;
    const shown = plainLines(lines, buttons);
    context.textContent = shown.join('\n');
    // A list to pick from shows every row itself (the terminal's last lines are its tail),
    // and the retry cards say what the terminal said.
    // A question in its own words shows what came before it only when it is about that.
    // The backup times and the accounts are pages that say everything themselves.
    const alone =
      ['pick', 'retry', 'logins', 'drives', 'part', 'storage', 'backup_times', 'accounts'].includes(page?.form) ||
      (page?.form === 'ask' && !page.above);
    context.hidden = !shown.length || alone;
    showSaid(page, lines);
    context.scrollTop = context.scrollHeight; // the last lines matter most
  }

  // The question in the window's words. The storage page is a page of choices, so its label says so.
  function promptOf(q, page, asked) {
    if (page) return PAGES[page.form].prompt(page);
    const text = asked.text || 'Your answer';
    return q.secret ? filled('{question} (hidden here and in the terminal)', { question: text }) : text;
  }

  /* ---- a question setup says nothing about: read from the terminal's words, exactly as
     the window of 2.0.0-rc.13 read them. Asked by setup of that release or earlier (an
     upgrade, or its way back), or by a program that does not say its questions' form.
     Frozen: these follow the terminal's English of that release, never a later wording. */
  const OLD_ECHO = /\(from the setup window\)\s*$/;
  // The parts of a question that only say how to answer in the terminal.
  const OLD_ANSWER_KEYS = /\[(?:yes\/no[^\]]*|[yY]\/[nN]|\d+\/\d+)\]/g; // [yes/no], [yes/no, Enter = no], [1/2]
  const OLD_BRACKET = /\([^()]*\)/g; // taken out only when it names a key: "(Enter for 04:15)", not "(the apps drive)"
  const OLD_KEYS = /\b(?:Enter|press|type)\b/i;
  const OLD_HOW_TO_TYPE = [
    /,? or (?:press )?Enter(?: alone)? to [^:.;]*/gi, // ", or Enter to go on"
    /Type (?:yes|no|1 or 2|its number|a number|their numbers|the folder|the number)\b[^.:]*[.:]?/gi // "Type yes to go on"
  ];
  // A whole line that is about the terminal alone, and its kind.
  const OLD_LINE_KINDS = [
    { pattern: OLD_ECHO, kind: 'echo' },
    { pattern: /^(?:={3}|-{3}|─{3})/, kind: 'heading' }, // a heading or a ruled line
    { pattern: /\b(?:press Enter|Enter alone|Enter for|Ctrl\+[A-Z])\b/i, kind: 'terminal' },
    { pattern: /^Details: /, kind: 'details' }, // Linux's own names for a drive (the window's lists have Details)
    { pattern: /^Tip: .*\btype r\b/i, kind: 'terminal' },
    { pattern: /^\[?\d{1,3} ?[\]).:=] /, kind: 'choice' } // a numbered line of a list: the window shows its own buttons
  ];

  function unsaidQuestionKind(q) {
    if (q.secret) return 'secret';
    return q.kind === 'yesno' ? 'yesno' : 'text';
  }

  function unsaidForm(q) {
    return {
      kind: unsaidQuestionKind(q),
      text: oldPlainPrompt(q.text),
      choices: oldNumberedChoices(q),
      default: oldDefaultOf(q.text)
    };
  }

  function unsaidLineKind(text) {
    const line = String(text ?? '').trim();
    return OLD_LINE_KINDS.find(({ pattern }) => pattern.test(line))?.kind ?? 'said';
  }

  // `whole`: false keeps a sentence such as "Type a number to show that login" when it is the
  // whole question, less its keys.
  function oldPlainPrompt(text, whole = true) {
    let plain = String(text || '')
      .replace(OLD_ANSWER_KEYS, '')
      .replace(OLD_BRACKET, words => (OLD_KEYS.test(words) ? '' : words));
    if (whole) for (const pattern of OLD_HOW_TO_TYPE) plain = plain.replace(pattern, '');
    // "Press Enter when the drive is ready…": the window's button is Send.
    plain = plain.replace(/\bpress Enter\b/gi, words => (words.startsWith('P') ? 'Press Send' : 'press Send'));
    plain = plain.replace(/\s+/g, ' ').trim();
    while (/[:,;]$/.test(plain)) plain = plain.slice(0, -1).trimEnd();
    if (!plain && whole) return oldPlainPrompt(text, false);
    return plain || 'Your answer';
  }

  /* What Enter alone keeps, when the question names it: "[admin]", "(Enter for 04:15)". */
  function oldDefaultOf(text) {
    const named = /\bEnter (?:for|alone:) ([^)]+)\)/.exec(text);
    if (named) return named[1].trim();
    return (oldBracketedDefault(text) ?? '').trim();
  }

  /* The value in brackets at the very end of a question ("User name [admin]: "): what
     /\[([^\]/]+)\]:?\s*$/ found, step by step, so a long line never takes long. The
     brackets hold at least one character and no "]" or "/". */
  function oldBracketedDefault(text) {
    let end = String(text || '').trimEnd();
    if (end.endsWith(':')) end = end.slice(0, -1);
    if (!end.endsWith(']')) return null;
    const close = end.length - 1;
    const after = Math.max(end.lastIndexOf(']', close - 1), end.lastIndexOf('/', close - 1));
    const open = end.indexOf('[', after + 1);
    return open !== -1 && open < close - 1 ? end.slice(open + 1, close) : null;
  }

  /* The numbered lines the terminal printed just before a question that asks for a
     number ("  1) sdb 256 GB", " 2. Radarr", "[1] ...", "1 = ..."): each can be clicked
     instead of typed. */
  function oldNumberedChoices(q) {
    if (q.secret || !/number|which one|choose|type 1 or 2|\[1\]/i.test(q.text)) return [];
    const found = [];
    for (const line of q.context || []) {
      const numbered = /^\s*\[?(\d{1,3})\s?[\]).:=]\s+(\S.*)$/.exec(line);
      if (numbered) found.push({ answer: numbered[1], label: numbered[2] });
    }
    return found.length >= 2 ? found : [];
  }

  /* ---- while it runs */

  /* ---- where the person is: the six stages at the top, on every page */

  function showStages(stages) {
    const list = $('stages');
    list.hidden = !stages;
    if (!stages) return;
    list.replaceChildren(
      ...stages.map(stage => {
        const item = el(
          'li',
          { class: 'stage ' + stage.state },
          el('span', { class: 'stage-number', 'aria-hidden': 'true', text: String(stage.number) }),
          el('span', { text: stage.title })
        );
        if (stage.state === 'now') item.setAttribute('aria-current', 'step');
        return item;
      })
    );
  }

  /* ---- the steps, under a few headings */

  /* What a step that did not finish says, each on its own line: what failed, what still
     works, what you can do (with the known fix's steps), whether a retry is safe. The
     step's own reason and the log file are under "Show details". `key`: a card in the
     step list, made again on every poll, keeps its details open once opened. */
  const cardsOpen = {};
  function cardParts(card, key) {
    const lines = card.lines.map(([label, text]) =>
      el('div', { class: 'card-line' }, el('b', { text: label }), el('span', { text: text }))
    );
    const fix = card.fix
      ? el('ol', { class: 'retry-fix' }, ...card.fix.steps.map(line => el('li', { text: line })))
      : null;
    const details = el(
      'details',
      { class: 'card-details' },
      el('summary', { text: 'Show details' }),
      el('p', { class: 'retry-why', text: card.reason }),
      card.log ? el('p', { class: 'muted', text: 'The full log: ' + card.log }) : null
    );
    if (key) {
      details.open = !!cardsOpen[key];
      details.addEventListener('toggle', () => {
        cardsOpen[key] = details.open;
      });
    }
    return [el('div', { class: 'card-lines' }, ...lines), fix, details];
  }

  function stepTitle(s) {
    return s.optional ? filled('{step} (optional)', { step: s.title }) : s.title;
  }

  /* A step's status in words, from its state: a step that waits for others names them
     (setup_gui sends their titles as `waiting_for`). */
  function stepWord(s) {
    if (s.status === 'blocked' && s.waiting_for?.length) return filled(WAITING_FOR, { steps: listed(s.waiting_for) });
    return WORDS[s.status] ?? '';
  }

  /* One step's row: its mark, its title and status, and under it its reason, or the
     whole card when it did not finish. */
  function stepRow(s, current) {
    const said = s.card
      ? cardParts(s.card, s.id)
      : [s.reason && !['success', 'blocked'].includes(s.status) ? el('small', { text: s.reason }) : null];
    const item = el(
      'li',
      { class: s.status + (s.optional ? ' optional' : '') },
      el('span', { class: 'mark', 'aria-hidden': 'true', text: MARKS[s.status] || '·' }),
      el(
        'div',
        {},
        el('span', { class: 'step-title', text: stepTitle(s) }),
        el('span', { class: 'step-status', text: stepWord(s) }),
        ...said
      )
    );
    if (s.status === 'running') item.setAttribute('aria-current', 'step');
    // Keep the step under way in view as the list moves on (not on every poll).
    if (s.status === 'running' && current !== shownCurrent) {
      queueMicrotask(() => item.scrollIntoView({ block: 'center' }));
      shownCurrent = current;
    }
    return item;
  }

  const opened = {}; // the groups opened or closed here by the person, by id: kept over each poll

  /* A group's state, for its mark and colour: the key setup sends (setup_stages.grouped),
     or the words alone from a setup of 2.0.0-rc.13 or earlier. */
  function groupState(group) {
    if (Object.hasOwn(MARKS, group.state ?? '')) return group.state;
    return OLD_GROUP_WORDS[group.status] || 'pending';
  }

  /* A heading with its status, folded open on its steps. It is open at first while one of
     them runs or needs the person (setup says which); once the person opens or closes
     it, it stays as they left it. */
  function groupItem(group, rows) {
    const key = group.id ?? group.title; // an earlier setup's group has no id: its title is the key
    const open = key in opened ? opened[key] : group.open;
    const kind = groupState(group);
    const node = el(
      'details',
      // Its own name for the status: "running" alone is the class of the window's two-column
      // layout, and gave an open group that layout (its steps squeezed beside its heading).
      { class: 'group group-' + kind },
      el(
        'summary',
        {},
        el('span', { class: 'mark', 'aria-hidden': 'true', text: MARKS[kind] || '·' }),
        el('span', { class: 'group-title', text: group.title }),
        el('span', { class: 'group-status', text: WORDS[kind] })
      ),
      el('ol', { class: 'group-steps' }, ...rows)
    );
    node.open = open;
    node.addEventListener('toggle', () => {
      if (node.open !== open) opened[key] = node.open;
    });
    return el('li', { class: 'group-row' }, node);
  }

  function stepList(target, steps, current, groups) {
    if (!groups?.length) {
      target.replaceChildren(...steps.map(s => stepRow(s, current)));
      return;
    }
    const byId = Object.fromEntries(steps.map(s => [s.id, s]));
    target.replaceChildren(
      ...groups.map(group =>
        groupItem(
          group,
          group.steps.filter(id => byId[id]).map(id => stepRow(byId[id], current))
        )
      )
    );
  }

  function showCurrent(state, current) {
    $('now-label').textContent = filled('Step {number} of {total}', {
      number: state.steps.indexOf(current) + 1,
      total: state.steps.length
    });
    $('now-title').textContent = current.title;
    $('now-text').textContent = current.explanation;
    const box = $('now-packages');
    box.replaceChildren();
    if (current.packages.length) {
      box.append(el('div', { class: 'eyebrow', text: 'Installing' }));
      for (const p of current.packages)
        box.append(
          el('span', { class: 'package' }, el('b', { text: p.name }), p.explanation ? ' · ' + p.explanation : '')
        );
    }
    showDetails(current.notes, state.log);
  }

  /* The step's own last log lines, folded under "Show details" so they never fill the
     card: what is happening is said above them in plain words. */
  function showDetails(notes, log) {
    $('now-details').hidden = !notes.length && !log;
    $('now-notes').replaceChildren(...notes.map(n => el('li', { text: n })));
    $('now-log').textContent = log ? filled('The full log is in {path}', { path: technical(log) }) : '';
  }

  // "Show details" stays open once the person opens it, also after a reload of the window.
  const DETAILS_KEY = 'neko-setup-details';
  try {
    $('now-details').open = localStorage.getItem(DETAILS_KEY) === 'open';
  } catch {
    /* no storage here: it starts closed */
  }
  $('now-details').addEventListener('toggle', () => {
    try {
      localStorage.setItem(DETAILS_KEY, $('now-details').open ? 'open' : 'closed');
    } catch {
      /* no storage here: it is not remembered */
    }
  });

  /* A menu of its own: its name, and what the terminal said last (the same words). */
  function showSession(session) {
    $('now-label').textContent = 'Also in the terminal';
    $('now-title').textContent = session.title;
    $('now-text').textContent = session.lines.join('\n');
    $('now-packages').replaceChildren();
    showDetails([], '');
  }

  function showBetween(state) {
    const waiting = state.steps.filter(s => s.status === 'needs_setup');
    $('now-label').textContent = 'Between steps';
    $('now-title').textContent = 'Getting the next step ready…';
    $('now-text').textContent = waiting.length
      ? filled('Left for you to finish: {steps}', { steps: listed(waiting.map(s => s.title)) })
      : '';
    $('now-packages').replaceChildren();
    showDetails([], state.log);
  }

  function progress(state) {
    const pct = state.total ? Math.round((100 * state.done) / state.total) : 0;
    $('fill').style.width = pct + '%';
    $('count').textContent = counted(state.total, STEPS_DONE, { done: state.done });
  }

  /* The badge at the top: its words, its look, and the fixed name of the state it shows
     (data-state), which tests read instead of the words. */
  function badge(text, kind, shows) {
    const node = $('phase-badge');
    node.hidden = !text;
    node.textContent = text;
    node.className = 'badge' + (kind ? ' ' + kind : '');
    node.dataset.state = shows;
  }

  /* The switches follow setup's server (one switched in the terminal shows here too),
     except one pressed here that is still on its way. */
  function renderChoose(state) {
    badge('Not started', '', 'choose');
    $('linux').textContent = state.linux;
    if (!built) buildChoices(state.extras);
    for (const extra of state.extras) if (!(extra.id in chosen)) switches[extra.id] = extra.on;
    showCards();
    if (state.review) {
      showReview(state.review);
      reviewed = state.revision ?? null;
    }
    stage = state.stage === 'review' ? 'review' : 'apps';
    showStage();
  }

  function renderRunning(state) {
    progress(state);
    const waiting = state.question;
    // The badge says how setup stands; the notice under it, only what to do (index.html).
    badge(waiting ? 'Action required' : 'Working…', waiting ? 'waiting' : '', waiting ? 'waiting' : 'working');
    // A menu of its own (the recovery menu, the uninstaller) has a name, no steps.
    const current = state.session ? { title: state.session.title } : state.steps.find(s => s.id === state.current);
    // Asked before anything is installed (the storage page): the page's own title is its heading.
    showQuestion(state.question, state.stage === 'storage' ? null : current);
    $('now').hidden = !!state.question;
    $('now-text').className = state.session ? 'said' : '';
    if (state.session) showSession(state.session);
    else if (current) showCurrent(state, current);
    else showBetween(state);
    $('running').className = state.session ? 'running alone' : 'running';
    $('steps').hidden = !!state.session;
    stepList($('steps'), state.steps, state.current, state.groups);
  }

  /* How one thing stands: its label, a mark for its state, and the words for it (none for
     a label that says it all: "Account available"). */
  function stateChip(found) {
    const marks = { done: '✓', failed: '✕', waiting: '…', not_tested: '?' };
    return el(
      'span',
      { class: 'finish-state ' + (marks[found.state] ? found.state : 'not_tested') },
      el('b', { text: (marks[found.state] || '?') + ' ' + found.label }),
      found.words ? ': ' + found.words : null
    );
  }

  // What the page says once an answer to a test is kept: what was recorded. "Test later"
  // records nothing new: an earlier answer still counts (finish_states.answered).
  const TEST_RECORDED = {
    seen: 'Recorded: it worked.',
    not_working: 'Recorded: it didn’t work.',
    later: 'Not tested yet.',
    later_answered: 'Not tested again. Your earlier answer still counts.'
  };

  /* A test a person can try: its question and three answers, each saying what it records
     (wizard.TEST_ASKED); "Test later" keeps nothing waiting and never replaces an earlier
     answer (finish_states.answered). */
  function testRow(test) {
    const said = el('small', { class: 'muted', text: test.words });
    const answers = [
      ['seen', test.yes],
      ['not_working', test.no],
      ['later', 'Test later']
    ].map(([word, label]) => {
      const button = el('button', { type: 'button', class: 'secondary', text: label });
      button.addEventListener('click', async () => {
        let answer = null;
        try {
          answer = await post('api/test', { test: test.id, word });
        } catch {
          /* said below */
        }
        const answeredBefore = word === 'later' && ['done', 'failed'].includes(test.state);
        const recorded = TEST_RECORDED[answeredBefore ? 'later_answered' : word];
        const notReceived =
          answer?.reason || 'Setup didn’t receive your answer. You can answer the same tests on the dashboard.';
        said.textContent = answer?.ok ? recorded : notReceived;
      });
      return button;
    });
    return el(
      'div',
      { class: 'finish-test' },
      el('span', { text: test.question }),
      el('div', { class: 'row-inputs' }, ...answers),
      said
    );
  }

  /* One address of an app: where it is, how it stands (checked from here or not), and Open. */
  function addressRow(address) {
    const parts = [el('b', { text: address.label + ': ' })];
    if (address.url) {
      parts.push(
        el('code', { text: address.url }),
        el('a', { class: 'secondary button', href: address.url, target: '_blank', rel: 'noopener', text: 'Open' })
      );
    }
    parts.push(el('small', { class: 'muted', text: address.words }));
    return el('div', { class: 'finish-address ' + (address.state || 'not_tested') }, ...parts);
  }

  /* How signing in to an app stands: its account, its saved login, this PC's Firefox, phones and TVs. */
  function signinPart(signin) {
    if (!signin?.states?.length) return null;
    const parts = [el('div', { class: 'finish-states' }, ...signin.states.map(stateChip))];
    if (signin.devices) parts.push(el('small', { class: 'muted', text: signin.devices }));
    return el('div', { class: 'finish-signin' }, ...parts);
  }

  // The label of the address an app with neither address set up opens at (appCard).
  const ON_THIS_SERVER = 'On this server: ';

  /* An app's card: its states, its addresses, how signing in stands, its buttons and its test. */
  function appCard(app) {
    const parts = [
      el('div', { class: 'row-title', text: app.name }),
      el('div', { class: 'finish-states' }, ...app.states.map(stateChip))
    ];
    const addresses = app.addresses || [];
    parts.push(...addresses.map(addressRow));
    const buttons = [];
    // An app with neither address set up opens on this server only. Seen on another computer,
    // the page says how to reach it from there instead (finish_page.opened_here).
    if (app.url && !addresses.some(address => address.url)) {
      parts.push(
        el('div', { class: 'finish-address' }, el('b', { text: ON_THIS_SERVER }), el('code', { text: app.url }))
      );
      buttons.push(
        el('a', { class: 'secondary button', href: app.url, target: '_blank', rel: 'noopener', text: 'Open' })
      );
    }
    if (app.reach) parts.push(el('small', { text: app.reach }));
    const signin = signinPart(app.signin);
    if (signin) parts.push(signin);
    let shown = null;
    if (app.login) {
      const login = loginParts(app.login);
      buttons.push(login.button, login.note);
      shown = login.shown;
    }
    if (buttons.length) parts.push(el('div', { class: 'row-inputs' }, ...buttons));
    if (shown) parts.push(shown);
    if (app.test) parts.push(testRow(app.test));
    return el('div', { class: 'retry finish-app' }, ...parts);
  }

  /* "Try this step again" on the finishing page: setup is waiting on its last question
     (press Enter in the terminal), and this button answers it with the step to run. */
  function retryButton(step) {
    const button = el('button', {
      type: 'button',
      class: 'primary',
      'data-action': 'retry',
      text: 'Try this step again'
    });
    const note = el('small', { class: 'muted' });
    button.addEventListener('click', async () => {
      const seq = finishQuestion?.seq;
      if (seq == null) {
        note.textContent = 'Setup isn’t waiting for this window any more. Run setup again to try this step.';
        return;
      }
      button.disabled = true;
      let sent = null;
      try {
        sent = await post('api/answer', { seq, text: step });
      } catch {
        /* said below */
      }
      if (!sent?.ok) {
        button.disabled = false;
        note.textContent = 'Setup didn’t receive that. Try again, or run setup again later.';
      }
    });
    return [button, note];
  }

  /* Something left to do: how it stands, what is left in plain words, and its button. */
  function itemRow(item) {
    const parts = [el('span', { text: item.text })];
    if (item.todo) parts.push(el('small', { class: 'muted', text: item.todo }));
    if (item.retry) parts.push(el('div', { class: 'row-inputs' }, ...retryButton(item.retry)));
    return el('li', {}, ...parts);
  }

  /* A titled list of the finishing page's items (with a line under the title), or nothing. */
  function itemList(title, items, under) {
    if (!items?.length) return null;
    const note = under ? el('small', { class: 'muted', text: under }) : null;
    return el(
      'div',
      { class: 'retry' },
      el('div', { class: 'row-title', text: title }),
      note,
      el('ul', {}, ...items.map(itemRow))
    );
  }

  /* What to do next, as short numbered steps and the link to the whole guide. */
  function guideCard(guide) {
    return el(
      'div',
      { class: 'retry finish-guide' },
      el('div', { class: 'row-title', text: guide.title }),
      el('ol', { class: 'handoff-steps' }, ...guide.steps.map(step => el('li', { text: step }))),
      guideLink(guide.link)
    );
  }

  /* The finishing page: a card for each app, what is left, the backups, the dashboard,
     the short guides, and how to come back later. */
  function buildFinish(page) {
    const cards = page.apps.map(appCard);
    const portal = page.portal
      ? el(
          'div',
          { class: 'retry' },
          el('div', { class: 'row-title', text: 'App menu at home' }),
          addressRow({ label: 'At home', ...page.portal })
        )
      : null;
    const note = page.reach_note && cards.length ? el('small', { class: 'muted', text: page.reach_note }) : null;
    // What needs fixing or waits for you comes first, above the apps' cards, so it is not
    // buried under every app.
    const first = [
      itemList('Failed', page.attention, page.attention_note),
      itemList('Action required', page.waiting, page.waiting_note),
      itemList('Still in progress', page.running, 'These finish without you.')
    ];
    const more = [
      portal,
      el(
        'div',
        { class: 'retry' },
        el('div', { class: 'row-title', text: 'Backups' }),
        el('div', { class: 'finish-states' }, ...page.backups.map(stateChip))
      ),
      itemList('Optional, to finish later', page.optional, 'Nothing else waits for these.'),
      page.tests.length
        ? el(
            'div',
            { class: 'retry' },
            el('div', { class: 'row-title', text: 'More tests' }),
            ...page.tests.map(testRow)
          )
        : null
    ];
    if ((page.secrets || []).length) {
      const rows = page.secrets.map(secret => {
        const login = loginParts(secret.login);
        return el(
          'div',
          { class: 'finish-test' },
          el('span', { text: secret.name }),
          el('div', { class: 'row-inputs' }, login.button, login.note),
          login.shown
        );
      });
      more.push(
        el('div', { class: 'retry' }, el('div', { class: 'row-title', text: 'Your PIN and passwords' }), ...rows)
      );
    }
    if (page.dashboard) {
      more.push(
        el(
          'div',
          { class: 'retry' },
          el('div', { class: 'row-title', text: 'Dashboard' }),
          ...(page.dashboard.url
            ? [
                el('code', { text: page.dashboard.url }),
                el('a', {
                  class: 'secondary button',
                  href: page.dashboard.url,
                  target: '_blank',
                  rel: 'noopener',
                  text: 'Open dashboard'
                })
              ]
            : []),
          el('small', { text: page.dashboard.where })
        )
      );
    }
    more.push(...(page.guides || []).map(guideCard));
    if ((page.later || []).length) {
      more.push(
        el(
          'div',
          { class: 'retry finish-later' },
          el('div', { class: 'row-title', text: 'Coming back later' }),
          ...page.later.map(line => el('small', { text: line }))
        )
      );
    }
    const intro = page.subheading ? el('p', { class: 'muted', text: page.subheading }) : null;
    $('finish-page').replaceChildren(
      ...[intro, ...first].filter(Boolean),
      ...cards,
      ...[note, ...more].filter(Boolean)
    );
  }

  /* The finishing screen's lines, each {text, kind}: the kinds setup says (finish_kinds).
     From a setup of 2.0.0-rc.13 or earlier, which says none, its ruled lines and its title
     are read from their words, as that release's window read them. */
  function finishLines(state, title) {
    const kinds = state.finish_kinds;
    if (Array.isArray(kinds) && kinds.length === state.finish.length)
      return state.finish.map((text, i) => ({ text, kind: kinds[i] || unsaidLineKind(text) }));
    return state.finish.map(text => ({ text, kind: oldFinishKind(text, title) }));
  }

  function oldFinishKind(text, title) {
    const line = text.trim();
    if (/^=+$/.test(line)) return 'rule';
    if (line.replace(/!$/, '') === title.replace(/!$/, '')) return 'title';
    return unsaidLineKind(text);
  }

  function renderFinished(state) {
    progress(state);
    // The run's one outcome (wizard.judge): the terminal's headline, this heading and the
    // badge all say it. Without it, setup's own verdict is used.
    const outcome = state.outcome;
    const ready = outcome ? outcome.outcome === 'ready' : state.complete === true;
    const title = state.title || (ready ? 'Setup complete' : "Setup isn't finished yet");
    // The finishing page's own heading (finish_page: what was checked) when setup made one,
    // on every render: the terminal's title is only for a setup without that page.
    $('finish-title').textContent = state.finish_page ? state.finish_page.heading : title;
    // Only what the heading does not say already (none: no badge).
    let word = outcome?.badge || '';
    let shows = outcome?.outcome || (ready ? 'ready' : 'pending');
    // Stopped before the steps began (a site that could not be reached, say): not "finished".
    if (state.stopped) {
      word = 'Stopped';
      shows = 'stopped';
    }
    badge(word, ready && !state.stopped ? 'done' : 'waiting', shows);
    // The question setup waits on while the page is open ("Try this step again" answers it).
    finishQuestion = state.question;
    // The finishing page, when setup made one: cards and buttons, no command lines. Made
    // again only for a new page or a new question (after a step was tried again, or its
    // try was refused), so a login shown stays and "Try this step again" works again.
    const page = state.finish_page;
    $('finish-page').hidden = !page;
    $('finish-lines').hidden = !!page;
    const built = page ? JSON.stringify([page, finishQuestion?.seq]) : null;
    if (page && finishBuilt !== built) {
      buildFinish(page);
      finishBuilt = built;
    }
    // The terminal's ruled lines and its own title are the card's title here.
    $('finish-lines').textContent = finishLines(state, title)
      .filter(line => !line.text.trim() || !TERMINAL_KINDS.has(line.kind))
      .map(line => line.text)
      .join('\n')
      .trim();
    $('steps-final').hidden = !state.steps.length;
    stepList($('steps-final'), state.steps, null, state.groups);
    finishedShown = true;
  }

  /* ---- the check of this computer, before anything is changed (readiness_page.py) */

  let checkBuilt = null; // the check the page shows, as setup sent it (made anew only for a new look)
  const CHECKING_AGAIN = 'Looking at this computer again…';
  const NOT_CHECKED = 'Setup didn’t receive that. Try again here or answer in the terminal.';

  /* A titled list on the check's page; `kind` colours it (stop, warning, info). */
  function checkPart(title, lines, kind) {
    return el(
      'div',
      { class: 'review-part wide check-' + kind },
      el('h2', { text: title }),
      el('ul', {}, ...lines.map(line => el('li', { text: line })))
    );
  }

  /* What is not needed to decide, folded away under its title. */
  function checkFolded(title, parts) {
    return el(
      'details',
      { class: 'more-options' },
      el('summary', { class: 'more-summary', text: title }),
      el('div', { class: 'more-cards check-groups' }, ...parts)
    );
  }

  function checkButton(button, isMain) {
    const node = el('button', { type: 'button', class: isMain ? 'primary' : 'secondary', text: button.label });
    node.addEventListener('click', async () => {
      const buttons = $('check-buttons').children;
      for (const each of buttons) each.disabled = true;
      $('check-note').textContent = button.answer === 'again' ? CHECKING_AGAIN : '';
      let sent = null;
      try {
        sent = await post('api/readiness', { answer: button.answer });
      } catch {
        /* said below */
      }
      if (sent?.ok) return;
      for (const each of buttons) each.disabled = false;
      $('check-note').textContent = NOT_CHECKED;
    });
    return node;
  }

  function renderCheck(state) {
    badge('Nothing changed yet', '', 'choose');
    const check = state.readiness;
    const built = JSON.stringify([check, state.revision]);
    if (checkBuilt === built) return;
    checkBuilt = built;
    $('check-title').textContent = check.title;
    $('check-intro').textContent = [check.intro, check.fine].filter(Boolean).join(' ');
    $('check-note').textContent = '';
    const parts = check.groups.map(group => checkPart(group.title, group.lines, group.kind));
    if (check.rest) {
      const rest = check.rest.groups.map(group => checkPart(group.title, group.lines, group.kind));
      parts.push(checkFolded(check.rest.title, rest));
    }
    if (!check.stopped) {
      const changes = check.changes.map(part => checkPart(part.title, part.lines, 'info'));
      parts.push(el('h2', { class: 'check-changes', text: check.changes_title }), ...changes);
    }
    $('check-groups').replaceChildren(...parts);
    $('check-buttons').replaceChildren(...check.buttons.map((button, i) => checkButton(button, i === 0)));
  }

  function renderPreparing() {
    badge('Working…', '', 'working');
  }

  // The page's sections: the one of the state's phase shows ('gone' and 'moved' are this window's own).
  const SECTIONS = ['readiness', 'preparing', 'choose', 'running', 'finished', 'gone', 'moved'];
  function showSection(shown) {
    for (const id of SECTIONS) $(id).hidden = id !== shown;
  }

  function render(state) {
    $('version').textContent = 'setup · v' + state.version;
    const phase = state.phase;
    showSection(phase);
    $('progress').hidden = ['readiness', 'preparing', 'choose'].includes(phase) || !state.total;
    showStages(state.stages);
    if (phase === 'readiness') renderCheck(state);
    if (phase === 'preparing') renderPreparing();
    if (phase === 'choose') renderChoose(state);
    if (phase === 'running') renderRunning(state);
    if (phase === 'finished') renderFinished(state);
    // One notice at a time while setup runs, always in the same place (setup.css).
    $('notices').hidden = phase !== 'running';
    $('question').hidden = !state.question || phase !== 'running';
    $('working').hidden = !$('question').hidden;
    if (phase !== 'running') showQuestion(null);
  }

  function showGone(why) {
    // setup has ended and its server with it, or this window was opened again elsewhere
    $('notices').hidden = true;
    $('question').hidden = true;
    if (finishedShown && why !== 'moved') {
      // The finishing screen is what the person needs (addresses, what is left): it stays.
      $('finish-closed').hidden = false;
      badge('Setup closed', 'off', 'closed');
      return;
    }
    $('stages').hidden = true;
    const shown = why === 'moved' ? 'moved' : 'gone';
    showSection(shown);
    badge(why === 'moved' ? 'Opened elsewhere' : 'Setup ended', 'off', why === 'moved' ? 'moved' : 'ended');
  }

  async function poll() {
    if (stopped) return;
    let state = null;
    try {
      const response = await fetch('api/state', { cache: 'no-store' });
      if (response.status === 403) {
        // The address was opened again in another window: that one works now.
        stopped = true;
        showGone('moved');
        return;
      }
      if (!response.ok) throw new Error(response.status);
      state = await response.json();
      misses = 0;
    } catch {
      // Setup's server answers until setup ends; a few misses in a row mean it is gone.
      misses += 1;
      if (misses >= 4) showGone('ended');
    }
    // Setup answered: a mistake in drawing its state is this page's, never "setup ended".
    if (state) {
      try {
        render(state);
      } catch (error) {
        console.error('The setup window could not show this state:', error);
      }
    }
    if (!stopped)
      setTimeout(
        () => {
          void poll();
        },
        misses ? 2000 : 1000
      );
  }
  void poll();
})();
