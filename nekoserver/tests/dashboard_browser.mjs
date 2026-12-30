/* The dashboard in a real browser (Chromium, through Playwright), served by the runtime's
   own web server. argv[2]: the page's address; argv[3]: a JSON list of checks, each
   [name, argument]. The answers are printed as a JSON list in the same order. */
import { createRequire } from 'node:module';

const require = createRequire(import.meta.url);
const { chromium } = require(process.env.NEKO_PLAYWRIGHT || 'playwright');
const [address, wanted] = process.argv.slice(2);

/* Open `route` at `width` CSS pixels wide, with the readings in. `missing`: built-ins taken
   out before the page loads ("Array.prototype.findLast"), as in an older browser. What went
   wrong in the page is kept in page.errorsSeen. `look`: the theme chosen in Settings
   ('neko' or 'professional'), as this browser stored it. */
async function open(browser, route, width = 1280, missing = [], look = null) {
  const page = await browser.newPage({ viewport: { width, height: 900 }, serviceWorkers: 'block' });
  page.errorsSeen = [];
  page.on('pageerror', error => page.errorsSeen.push(error.message));
  if (look) {
    await page.addInitScript(chosen => localStorage.setItem('neko-look', JSON.stringify(chosen)), look);
  }
  if (missing.length) {
    await page.addInitScript(names => {
      for (const name of names) {
        const parts = name.split('.');
        const owner = parts.slice(0, -1).reduce((o, key) => o?.[key], globalThis);
        if (owner) {
          delete owner[parts.at(-1)];
        }
      }
    }, missing);
  }
  await page.goto(address + '#' + route);
  await until(page, () => state.status !== null);
  await page.waitForTimeout(300);
  return page;
}

/* The first button under `where` with this key (data-focus), or else with this name. */
async function pressKeyOrName(where, wanted) {
  const keyed = where.locator('[data-focus="' + wanted + '"]');
  const named = where.getByRole('button', { name: wanted, exact: true });
  await ((await keyed.count()) ? keyed : named).first().click();
}

/* Waits until `test` (run in the page) is true, 5 seconds at most. Not waitForFunction: a
   test that is not true at once is run again through eval there, which the page's own
   Content Security Policy refuses. */
async function until(page, test, tries = 100) {
  if (await page.evaluate(test)) {
    return;
  }
  if (tries <= 0) {
    throw new Error('waited 5 s in vain for ' + test);
  }
  await page.waitForTimeout(50);
  await until(page, test, tries - 1);
}

/* Tab pressed until `focused()` names `wanted`, `tries` times at most; then what has focus. */
async function tabTo(page, focused, wanted, tries) {
  const now = await focused();
  if (now === wanted || tries <= 0) {
    return now;
  }
  await page.keyboard.press('Tab');
  return tabTo(page, focused, wanted, tries - 1);
}

const CHECKS = {
  /* Keyboard focus on the control named `label` (Tab pressed until it is reached), then
     the page's readings come in again (what it does every few seconds): where is focus? */
  async focusAfterRefresh(browser, { route, label, reload }) {
    const page = await open(browser, route);
    const name = () => {
      const n = document.activeElement;
      return n && n !== document.body ? (n.getAttribute('aria-label') || n.textContent).trim() : '(no control)';
    };
    const before = await tabTo(page, () => page.evaluate(name), label, 200);
    await page.evaluate(kind => load(kind), reload);
    return { before, after: await page.evaluate(name) };
  },
  /* The Media folders page with the keyboard alone: a folder picked from the list the
     server gives (Enter on each), then typed over, "New downloads go there" ticked with
     Space and the form sent with Enter. Returns the folder box after the pick, and the
     name of the control that had focus at each step. */
  async mediaKeyboard(browser, { width }) {
    const page = await open(browser, 'media', width);
    await page.waitForSelector('#media-path');
    const focused = () =>
      page.evaluate(() => {
        const n = document.activeElement;
        return n && n !== document.body ? n.id || (n.getAttribute('aria-label') || n.textContent).trim() : '';
      });
    const reach = wanted => tabTo(page, focused, wanted, 80);
    const steps = [await reach('media-pick')];
    await page.keyboard.press('Enter'); // the drives and shares
    await page.waitForSelector('.media-list button');
    steps.push(await focused());
    await page.keyboard.press('Enter'); // into the first one
    await page.waitForSelector('#media-use');
    steps.push(await focused());
    await page.keyboard.press('Enter'); // "Use /mnt/nas": back in the box
    const picked = await page.inputValue('#media-path');
    steps.push(await focused());
    await page.keyboard.press('End');
    await page.keyboard.type('/new films');
    steps.push(await reach('media-downloads'));
    await page.keyboard.press('Space');
    steps.push(await reach('Connect folder'));
    await page.keyboard.press('Enter');
    await page.waitForTimeout(500);
    return { picked, steps };
  },
  /* The Drives page in `look` at `width`: each kind card's badge and words, then the
     music moved onto the backups' drive: the move window's tick before its Move button, and
     whether the page and the window fit. */
  async drivesBeside(browser, { width, look }) {
    const page = await open(browser, 'drives', width, [], look);
    await page.waitForSelector('.drive-kind button');
    // What sticks out past the window's right edge (the deepest ones), named.
    const fits = () =>
      page.evaluate(() => {
        const edge = document.documentElement.clientWidth + 1;
        const out = [...document.querySelectorAll('body *')].filter(
          n => n.getClientRects().length && n.getBoundingClientRect().right > edge
        );
        return out
          .map(n => n.tagName.toLowerCase() + (n.className ? '.' + String(n.className).replaceAll(' ', '.') : ''))
          .slice(-6);
      });
    const cards = await page.evaluate(() =>
      [...document.querySelectorAll('.drive-kind')].map(c => ({
        badge: c.querySelector('.badge').textContent.trim(),
        hints: [...c.querySelectorAll('.hint')].map(h => h.textContent.trim())
      }))
    );
    const pageWide = await fits();
    await page.click('[aria-label="Move Music to another drive"]');
    await page.click('[data-focus="move-to:media"]');
    await page.waitForSelector('#drive-ack');
    const go = '#dialog [data-focus="dialog-go"]';
    const before = await page.evaluate(() => ({
      words: document.querySelector('#dialog p').textContent,
      tick: document.querySelector('#drive-ack').closest('label').textContent.trim(),
      off: document.querySelector('#dialog [data-focus="dialog-go"]').disabled
    }));
    const dialogWide = await fits();
    await page.check('#drive-ack');
    const on = await page.evaluate(() => !document.querySelector('#dialog [data-focus="dialog-go"]').disabled);
    await page.click(go);
    await page.waitForTimeout(500);
    return { cards, before, on, wide: [...pageWide, ...dialogWide], errors: page.errorsSeen };
  },
  /* The Drives page with a job a journal waits with: what it says, which buttons are
     offered and on, then "Finish without that drive" with the PIN; whether the page fits. */
  async drivesStuck(browser, { width, look, runOut = false }) {
    const page = await open(browser, 'drives', width, [], look);
    if (runOut) {
      // This device's unlock ran out on the service (12 hours, or it restarted).
      await page.route('**/api/control/data-give-up', route =>
        route.fulfill({ json: { ok: false, error: 'E43', message: 'Enter your PIN to change this' } })
      );
    }
    await page.waitForSelector('.drive-needs');
    const shown = await page.evaluate(() => ({
      title: document.querySelector('.media-outcome .badge').textContent.trim(),
      needs: [...document.querySelectorAll('.drive-needs li')].map(li => li.textContent),
      buttons: [...document.querySelectorAll('.media-outcome button')].map(b => [b.textContent, b.disabled]),
      keys: [...document.querySelectorAll('.media-outcome button')].map(b => [b.dataset.focus, b.disabled]),
      wide: document.documentElement.scrollWidth > document.documentElement.clientWidth + 1,
      out: [...document.querySelectorAll('body *')]
        .filter(
          n => n.getClientRects().length && n.getBoundingClientRect().right > document.documentElement.clientWidth + 1
        )
        .map(n => n.tagName.toLowerCase() + '.' + String(n.className).replaceAll(' ', '.'))
        .slice(-6)
    }));
    // Pressed and read in one go: the PIN field must hold the focus as the dialog opens, not
    // a frame later, when the close button may have taken it.
    const dialog = await page.evaluate(() => {
      [...document.querySelectorAll('.media-outcome button')]
        .find(b => b.textContent === 'Finish without that drive')
        .click();
      return {
        typed: document.getElementById('drive-confirm') !== null,
        focused: document.activeElement.id,
        wide: document.getElementById('dialog').scrollWidth > document.getElementById('dialog').clientWidth + 1
      };
    });
    await page.fill('#drive-pin', '2468');
    await page.click('#dialog button[type=submit]');
    await page.waitForTimeout(500);
    const after = await page.evaluate(() => document.getElementById('dialog-title').textContent);
    return { shown, dialog, after, errors: page.errorsSeen };
  },
  /* Every button of the Drives page pressed in turn in a real browser: Use this drive,
     Erase and prepare (its typed words and PIN), Stop using this drive, Switch back, Delete
     old copy, and an Extra drive's "Use for films, shows or music", which must land on
     the Media folders form for that drive. What each dialog said and whether its button
     waited for the words. */
  async drivesButtons(browser, { width, look }) {
    const page = await open(browser, 'drives', width, [], look);
    await page.waitForSelector('.drive-disk button');
    const press = async words => {
      await page.evaluate(label => {
        [...document.querySelectorAll('#drives button, main button')]
          .find(b => b.textContent.trim() === label && !b.disabled && b.offsetParent)
          .click();
      }, words);
      await page.waitForSelector('#dialog[open]');
    };
    const said = () =>
      page.evaluate(() => ({
        title: document.querySelector('#dialog h2, #dialog h3')?.textContent ?? '',
        typed: document.getElementById('drive-confirm') !== null,
        wide: document.getElementById('dialog').scrollWidth > document.getElementById('dialog').clientWidth + 1
      }));
    const confirm = async label => {
      await page.evaluate(words => {
        [...document.querySelectorAll('#dialog button')].find(b => b.textContent.trim() === words).click();
      }, label);
      await page.waitForTimeout(400);
    };
    const typedOff = () => page.evaluate(() => document.querySelector('#dialog button[type=submit]').disabled);
    const seen = {
      buttons: await page.evaluate(() =>
        [...document.querySelectorAll('.drive-disk button, .drive-kind button, #drives .update-actions button')].map(
          b => b.textContent.trim()
        )
      )
    };
    await press('Use this drive');
    seen.use = await said();
    await confirm('Use this drive');
    await press('Erase and prepare');
    seen.erase = await said();
    seen.eraseFacts = await page.evaluate(() =>
      [...document.querySelectorAll('#dialog .drive-facts dd')].map(d => d.textContent)
    );
    await page.fill('#drive-confirm', 'wrong words');
    await page.fill('#drive-pin', '2468');
    seen.eraseOffWrong = await typedOff();
    await page.fill('#drive-confirm', '500 gb  0002');
    seen.eraseOffRight = await typedOff();
    await page.click('#dialog button[type=submit]');
    await page.waitForTimeout(400);
    await press('Stop using this drive');
    seen.release = await said();
    await confirm('Stop using this drive');
    await press('Switch Music back to Media drive');
    seen.back = await said();
    await confirm('Switch Music back to Media drive');
    await press('Delete old copy');
    seen.remove = await said();
    await page.fill('#drive-confirm', 'delete music');
    await page.fill('#drive-pin', '2468');
    await page.click('#dialog button[type=submit]');
    await page.waitForTimeout(400);
    // The Extra drive's own button, clicked: the Media folders form, for that drive.
    await page.evaluate(() => {
      [...document.querySelectorAll('main button')]
        .find(b => b.textContent.trim() === 'Use for films, shows or music')
        .click();
    });
    await page.waitForSelector('#media-drive');
    await until(page, () => !document.getElementById('media-drive').closest('label').hidden);
    seen.media = await page.evaluate(() => ({
      route: location.hash,
      how: document.querySelector('#media-how-made').checked,
      drive: document.getElementById('media-drive').value,
      kind: document.getElementById('media-kind').value
    }));
    return { ...seen, errors: page.errorsSeen };
  },
  /* "Use for films, shows or music" on an Extra drive (the Drives page's button):
     the Media folders form with "A new folder on an Extra drive" chosen for that drive, new
     downloads ticked and the form sent. What the form showed, and focus left on the drive. */
  async mediaMake(browser, { width }) {
    const page = await open(browser, 'media', width);
    await page.waitForSelector('#media-path');
    await page.evaluate(() => useDriveForMedia('d4'));
    await page.waitForSelector('#media-drive:not([hidden])');
    await until(page, () => !document.getElementById('media-drive').closest('label').hidden);
    const shown = await page.evaluate(() => ({
      how: document.querySelector('#media-how-made').checked,
      drive: document.getElementById('media-drive').value,
      path: document.getElementById('media-path').closest('label').hidden,
      note: document.querySelector('.media-how .hint').textContent,
      button: document.querySelector('.media-form button[type=submit]').textContent
    }));
    // The three ways to use the drive, each with its (i): pressed, it says what the
    // choice means and leaves the choice as it was.
    const ways = await page.evaluate(() => {
      const rows = [...document.querySelectorAll('#media-ways .media-way')];
      const tip = rows[0].querySelector('.info-tip');
      tip.querySelector('button').click();
      const open = !tip.querySelector('.info-pop').hidden;
      const box = tip.querySelector('.info-pop').getBoundingClientRect();
      const seen = {
        labels: rows.map(r => r.querySelector('label').textContent),
        chosen: rows.findIndex(r => r.querySelector('input').checked),
        open,
        means: tip.querySelector('.info-pop').textContent,
        inside: box.left >= 0 && box.right <= document.documentElement.clientWidth + 1,
        oldBox: document.getElementById('media-downloads').closest('label').hidden
      };
      document.body.click();
      seen.closed = tip.querySelector('.info-pop').hidden;
      return seen;
    });
    await page.check('#media-way-room');
    await page.click('.media-form button[type=submit]');
    await page.waitForTimeout(500);
    return { shown, ways, errors: page.errorsSeen };
  },
  /* Prepare to switch off at `width`, from the button on Server health to the switch, against
     a stand-in for the control service: each phase as the server says it, on another page
     too. What each showed, what was sent, and what sticks out past the window's edge. */
  async switchOff(browser, { width, look }) {
    const sent = [];
    const phase = { now: null, last: null };
    const page = await open(browser, 'health', width, [], look);
    await page.route(/\/api\/control(\/|$)/, route => {
      const op = new URL(route.request().url()).pathname.split('/').at(-1);
      if (op === 'control') {
        return route.fulfill({
          json: {
            ok: true,
            fans: { enabled: false, outputs: [] },
            lights: { status: 'disabled', devices: [] },
            access: { local: false, pin_set: true, unlocked: true, signed_in: true },
            apps: { available: true, actions: [] },
            switch_off: phase
          }
        });
      }
      sent.push([op, route.request().postDataJSON()]);
      return route.fulfill({
        json: op === 'switch-off-look' ? { ok: true, busy: null, shares_in_use: true, refused: null } : { ok: true }
      });
    });
    await page.evaluate(() => load('control'));
    const seen = () =>
      page.evaluate(() => {
        const edge = document.documentElement.clientWidth + 1;
        const shown = n => n.getClientRects().length > 0;
        return {
          title: document.getElementById('switch-off-title').textContent,
          covered: shown(document.getElementById('switch-off')) && !shown(document.querySelector('.shell')),
          buttons: [...document.querySelectorAll('#switch-off button')].map(b => b.dataset.focus),
          focused: document.activeElement?.id,
          out: [...document.querySelectorAll('body *')]
            .filter(n => shown(n) && n.getBoundingClientRect().right > edge)
            .map(n => n.tagName.toLowerCase() + '.' + n.className)
            .slice(-6)
        };
      });
    const moveTo = async now => {
      phase.now = now;
      await page.evaluate(() => load('control'));
      await page.waitForTimeout(100);
      return seen();
    };
    const steps = [await seen()];
    await page.click('#switch-off-prepare');
    await page.waitForSelector('#dialog[open]');
    await page.click('#dialog [data-focus="dialog-go"]');
    await page.waitForTimeout(200);
    const base = { id: 'ab', stopped: false, timers_stopped: true, apps: ['Jellyfin', 'Immich'] };
    const task = 'The weekly USB copy is running now.';
    steps.push(await moveTo({ ...base, phase: 'waiting', waits: { said: task, since: Date.now() / 1000 - 4000 } }));
    // Another page of the dashboard is covered too, and stays so.
    await page.evaluate(() => {
      location.hash = 'backups';
    });
    await page.waitForTimeout(200);
    steps.push(await seen());
    steps.push(await moveTo({ ...base, phase: 'ready', forced: ['Jellyfin'], ends: 9000.5, seconds_left: 7200 }));
    await page.click('#switch-off [data-focus="switch-off"]');
    await page.waitForSelector('#dialog[open]');
    await page.click('#dialog [data-focus="dialog-go"]');
    await page.waitForTimeout(200);
    steps.push(await moveTo({ ...base, phase: 'going', asked: 'poweroff' }));
    // The server is back: nothing covers the page, and Home says how the start went.
    phase.last = {
      id: 'ab',
      boot: 'b',
      state: 'running',
      planned: true,
      drives: [
        { words: 'Apps drive', there: true },
        { words: 'Extra drive d3', there: false, disk: { model: 'WD Red Plus', serial: 'WX42D7K2L' } }
      ],
      apps: { running: 2, total: 2 }
    };
    await page.evaluate(() => {
      location.hash = 'home';
    });
    steps.push(await moveTo(null));
    const home = () => page.evaluate(() => document.getElementById('after-start').textContent);
    const after = await home();
    await page.click('[data-focus="after-start-hide"]');
    return { steps, sent, after, hidden: await home(), errors: page.errorsSeen };
  },
  /* How wide the page is at `width`: [its scroll width, the window's, whether the page's
     title and the buttons beside it overlap]. */
  async pageWidth(browser, { route, width }) {
    const page = await open(browser, route, width);
    if (route === 'media') {
      // Signed in, the folders and the form come with the server's answer.
      await page.waitForSelector('#media-path', { timeout: 3000 }).catch(() => undefined);
    }
    return page.evaluate(() => {
      const words = document.createRange(); // the title's words, not its box
      words.selectNodeContents(document.getElementById('page-title'));
      const title = words.getBoundingClientRect();
      const actions = document.querySelector('.top-actions').getBoundingClientRect();
      const overlap = // by more than a pixel (rounding)
        title.right > actions.left + 1 &&
        title.left + 1 < actions.right &&
        title.bottom > actions.top + 1 &&
        title.top + 1 < actions.bottom;
      return [document.documentElement.scrollWidth, document.documentElement.clientWidth, overlap];
    });
  },
  /* The labels on page `route` at `width`: `out`, the badges and tile values that stick out
     of the tile, card or row they are in; `lines`, how many lines each badge of the top
     tiles takes; `wide`, whether the page scrolls sideways. */
  async labelsInside(browser, { route, width }) {
    const page = await open(browser, route, width);
    return page.evaluate(() => {
      const shown = [...document.querySelectorAll('main .badge, .summary strong, .summary small')].filter(
        label => label.getClientRects().length
      );
      const sticksOut = label => {
        const words = document.createRange();
        words.selectNodeContents(label);
        const right = Math.max(label.getBoundingClientRect().right, words.getBoundingClientRect().right);
        const box = label.closest('.protection-item, .summary, .card, .row, .hero, .panel, main');
        return right > box.getBoundingClientRect().right + 1;
      };
      const linesOf = badge => {
        const words = document.createRange();
        words.selectNodeContents(badge);
        return new Set([...words.getClientRects()].map(line => Math.round(line.top))).size;
      };
      return {
        out: shown.filter(sticksOut).map(label => label.textContent),
        lines: [...document.querySelectorAll('.protection-item > .badge')]
          .filter(badge => badge.getClientRects().length)
          .map(linesOf),
        wide: document.documentElement.scrollWidth > document.documentElement.clientWidth
      };
    });
  },
  /* The side menu with every entry in it, in a window of `width` by `height`: the entries that
     are in sight and not covered, by route. */
  async menuInSight(browser, { width, height }) {
    const page = await open(browser, 'home', width);
    await page.setViewportSize({ width, height });
    return page.evaluate(() => {
      const entries = [...document.querySelectorAll('.nav[data-route]')];
      for (const entry of entries) entry.hidden = false;
      return entries
        .filter(entry => {
          const box = entry.getBoundingClientRect();
          const top = document.elementFromPoint(box.x + box.width / 2, box.y + box.height / 2);
          return box.bottom <= innerHeight && entry.contains(top);
        })
        .map(entry => entry.dataset.route);
    });
  },
  /* Ask Neko in a browser without the built-ins `missing`: two questions typed and sent
     (the second goes with the first answer). The questions the page sent, and its errors. */
  async askSent(browser, { missing }) {
    const page = await open(browser, 'ask', 1280, missing);
    const sent = [];
    await page.route('**/api/control/ask', route => {
      const asked = route.request().postDataJSON();
      sent.push(asked);
      return route.fulfill({ json: { ok: true, id: 'q' + sent.length, question: asked.question } });
    });
    await page.route('**/api/ask/*', route => route.fulfill({ json: { text: 'An answer.', done: true } }));
    const ask = async question => {
      await page.fill('#ask-input', question);
      // Its answer is asked for a second after it was sent (none when it was not sent).
      const answered = page.waitForResponse(r => r.url().includes('/api/ask/'), { timeout: 4000 });
      await page.click('#ask-send');
      await answered.catch(() => undefined);
      await page.waitForTimeout(200);
    };
    await ask('Is my server fine?');
    await ask('And how do I check?');
    return { sent, errors: page.errorsSeen };
  },
  /* Every page in `routes` opened in a browser without the built-ins `missing`: the errors
     each page had ("never loaded" when its readings never came in). */
  async pageErrors(browser, { routes, missing }) {
    const errorsOf = async route => {
      const page = await open(browser, route, 1280, missing).catch(() => null);
      const seen = page ? page.errorsSeen : ['never loaded'];
      await page?.close();
      return [route, seen];
    };
    // One page after another, as the checks run.
    const pages = await routes.reduce(
      async (earlier, route) => [...(await earlier), await errorsOf(route)],
      Promise.resolve([])
    );
    return Object.fromEntries(pages);
  },
  /* Page `route` once it has read the control service (whether this device is signed in),
     then the controls `clicks` pressed in turn, each [role, name]: the dialog open after
     them (its eyebrow and title, '' when none) and the message shown. */
  async pinAsked(browser, { route, clicks }) {
    const page = await open(browser, route);
    await page.waitForResponse(r => r.url().endsWith('/api/control'), { timeout: 5000 }).catch(() => undefined);
    await page.waitForTimeout(200);
    await clicks.reduce(async (earlier, [role, name]) => {
      await earlier;
      await page.getByRole(role, { name }).first().click();
      await page.waitForTimeout(300);
    }, Promise.resolve());
    return page.evaluate(() => {
      const dialog = document.getElementById('dialog'),
        toast = document.getElementById('toast');
      const words = id => document.getElementById(id).textContent;
      return {
        dialog: dialog.open ? [words('dialog-eyebrow'), words('dialog-title')] : '',
        toast: toast.hidden ? '' : toast.textContent
      };
    });
  },
  /* The words of the element `id` on page `route`. */
  async pageText(browser, { route, id }) {
    const page = await open(browser, route);
    return page.evaluate(n => document.getElementById(n).innerText, id);
  },
  /* The keys of the controls in the element `id` on page `route`. */
  async pageKeys(browser, { route, id }) {
    const page = await open(browser, route);
    return page.evaluate(n => [...document.querySelectorAll('#' + n + ' [data-focus]')].map(c => c.dataset.focus), id);
  },
  /* The Backup cards page against a stand-in control service: whether it is in the menu,
     what it says of the set, the drives it finds when asked, and an enrolment through its
     dialog (the privacy tick, then the button): the dialog's title and the message after. */
  async cardsPage(browser, { width }) {
    const page = await open(browser, 'cards', width);
    const nav = await page.evaluate(() => !document.getElementById('nav-cards').hidden);
    const set = await page.evaluate(() => document.getElementById('cards-set').innerText);
    const setKeys = await page.evaluate(() =>
      [...document.querySelectorAll('#cards-set [data-focus]')].map(b => b.dataset.focus)
    );
    await page.locator('[data-focus="cards-look"]').click();
    await page.waitForSelector('#cards-drives article');
    const drives = await page.evaluate(() =>
      [...document.querySelectorAll('#cards-drives article')].map(a => a.innerText.replace(/\s+/g, ' ').trim())
    );
    await page.locator('[data-focus="cards-enrol:2"]').click();
    const dialog = await page.evaluate(() => document.getElementById('dialog-title').textContent);
    await page.locator('#cards-ack').check();
    await page.locator('#dialog [data-focus="dialog-go"]').click();
    await until(page, () => !document.getElementById('toast').hidden);
    const toast = await page.evaluate(() => document.getElementById('toast').textContent);
    const widths = await page.evaluate(() => [
      document.documentElement.scrollWidth,
      document.documentElement.clientWidth
    ]);
    return { nav, set, setKeys, drives, dialog, toast, widths };
  },
  /* A check or a take-back on the Backup cards page, in theme `look` at `width`: the
     page looks for cards, then `start` (a button's name) is pressed, then the dialog's
     `go` button. Returns the buttons first offered (name, and whether it can be
     pressed), the dialog (eyebrow, title, its words), the message after, the dialog the
     PIN opens if it is asked for, each task line shown while the server runs it (with
     whether it shows as a failure and whether Write is disabled), and the page's widths.
     No `start`: only the buttons offered. */
  async cardsTask(browser, { look, width, start, go }) {
    const page = await open(browser, 'cards', width, [], look);
    await page.waitForResponse(r => r.url().endsWith('/api/control'), { timeout: 5000 }).catch(() => undefined);
    await page.locator('[data-focus="cards-look"]').click();
    await until(page, () => document.querySelectorAll('#cards-drives article').length > 0);
    const buttons = await page.evaluate(() =>
      [...document.querySelectorAll('#cards-drives button, #cards-set button')].map(b => {
        const box = b.getBoundingClientRect();
        return [b.textContent, !b.disabled && box.width > 0 && box.height > 0, b.dataset.focus ?? null];
      })
    );
    // The buttons by their names, and the same by their keys (the ones that have one).
    const offered = buttons.map(([name, on]) => [name, on]);
    const keys = buttons.filter(([, , key]) => key).map(([, on, key]) => [key, on]);
    if (!start) {
      return { offered, keys, errors: page.errorsSeen };
    }
    await pressKeyOrName(page.locator('body'), start);
    await page.waitForTimeout(200);
    const dialog = await page.evaluate(() => {
      const d = document.getElementById('dialog');
      const words = [...document.querySelectorAll('#dialog-content p')].map(p => p.textContent);
      return d.open
        ? [
            document.getElementById('dialog-eyebrow').textContent,
            document.getElementById('dialog-title').textContent,
            ...words
          ]
        : [];
    });
    const lines = [];
    let toast = '',
      asked = [];
    if (dialog.length) {
      await pressKeyOrName(page.locator('#dialog'), go);
      // A message, or the PIN asked for (the dialog open again).
      await until(
        page,
        () =>
          !document.getElementById('toast').hidden ||
          document.getElementById('dialog-title').textContent === 'Enter your dashboard PIN'
      );
      toast = await page.evaluate(() =>
        document.getElementById('toast').hidden ? '' : document.getElementById('toast').textContent
      );
      asked = await page.evaluate(() =>
        document.getElementById('dialog').open
          ? [document.getElementById('dialog-eyebrow').textContent, document.getElementById('dialog-title').textContent]
          : []
      );
      const shown = () =>
        page.evaluate(() => {
          const line = document.querySelector('[data-focus="cards-task"]');
          const write = document.querySelector('[data-focus="cards-write"]');
          return line ? [line.textContent, line.classList.contains('reason'), write.disabled] : null;
        });
      // The page looks again every 2 seconds while the task runs: 15 seconds at most.
      const watch = async left => {
        const now = await shown();
        if (now && (!lines.length || lines.at(-1)[0] !== now[0])) {
          lines.push(now);
        }
        const finished = now && !now[2] && lines.length > 1;
        const none = !now && left < 52; // nothing started: 2 seconds is enough to tell
        if (left > 0 && !finished && !none) {
          await page.waitForTimeout(250);
          await watch(left - 1);
        }
      };
      if (!asked.length) {
        await watch(60);
      }
    }
    const widths = await page.evaluate(() => [
      document.documentElement.scrollWidth,
      document.documentElement.clientWidth
    ]);
    const after = await page.evaluate(() =>
      [...document.querySelectorAll('#cards-drives article')].map(a => a.textContent)
    );
    const afterKeys = await page.evaluate(() =>
      [...document.querySelectorAll('#cards-drives article [data-focus]')].map(b => b.dataset.focus)
    );
    return { offered, keys, dialog, toast, asked, lines, after, afterKeys, errors: page.errorsSeen, widths };
  }
};

const browser = await chromium.launch();
try {
  // One check after another (never two at once), the answers in their order.
  const answers = await JSON.parse(wanted).reduce(
    async (earlier, [name, argument]) => [...(await earlier), await CHECKS[name](browser, argument)],
    Promise.resolve([])
  );
  process.stdout.write(JSON.stringify(answers));
} finally {
  await browser.close();
}
