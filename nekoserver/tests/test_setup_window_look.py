"""The setup window's look: nothing on the page moves when something is chosen
or a question comes and goes, measured in a real browser (headless Chrome, Chromium or
Edge; skipped where none is installed), its Night / Lamplight switch, and the contrast
of its text in both themes."""

import real_computer_guard  # noqa: F401  (first of all: no test touches the real computer, TESTING.md)
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
PAGE = ROOT / 'setup-gui'
BROWSERS = (
    'google-chrome-stable',
    'google-chrome',
    'chromium',
    'chromium-browser',
    'microsoft-edge-stable',
    'msedge',
    r'C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe',
)


def browser():
    # NEKO_BROWSER first: CI's browser job and the rig name their pinned Chromium there.
    for name in filter(None, (os.environ.get('NEKO_BROWSER'), *BROWSERS)):
        found = shutil.which(name) or (name if Path(name).is_file() else None)
        if found:
            return found
    return None


def extra(ident, title, on=True, part='Apps', installs=0):
    return {
        'id': ident,
        'title': title,
        'explanation': 'What this part does, in a sentence or two long enough to wrap onto a second line.',
        'installs': [{'name': f'package-{n}', 'explanation': 'what it is for'} for n in range(installs)],
        'on': on,
        'part': part,
        'needs': [],
    }


CHOOSE = {
    'version': '0.50.0',
    'phase': 'choose',
    'extras': [
        extra('media_movies', 'Movies and shows - Jellyfin', installs=0),
        extra('nextcloud', 'Personal files - Nextcloud'),
        extra('tv', 'Steam on your TV', part='Optional extras', installs=6),
        extra('notifications', 'Send alerts to my phone', part='Optional extras'),
        extra(
            'network_storage',
            'My media and backup drives are in a NAS',
            on=False,
            part='Storage',
            installs=2,
        ),
    ],
    'steps': [],
    'current': None,
    'done': 0,
    'total': 0,
    'question': None,
    'finish': [],
    'title': '',
    'stopped': False,
    'complete': False,
}
STEPS = [
    {
        'id': f's{n}',
        'title': f'Step {n}',
        'explanation': 'x',
        'status': 'success' if n < 7 else 'pending',
        'reason': '',
        'packages': [],
        'notes': [],
    }
    for n in range(12)
]
STEPS[7]['status'] = 'running'
RUNNING = {**CHOOSE, 'phase': 'running', 'steps': STEPS, 'current': 's7', 'done': 7, 'total': 12}
QUESTION = {
    **RUNNING,
    'question': {
        'seq': 1,
        'text': 'Install the media apps too? [yes/no]: ',
        'secret': False,
        'kind': 'yesno',
        'context': ['=== Optional ==='],
        'page': None,
    },
}

# Before setup.js: answers its polls with window.nextState (set by the measuring script).
STUB = """window.nextState = %s;
window.fetch = async (route, options) => {
  if (options && options.method === 'POST') {
    // A switch pressed is saved: setup's server shows it that way from then on.
    if (route === 'api/choose')
      for (const [id, on] of Object.entries(JSON.parse(options.body)))
        for (const extra of window.nextState.extras) if (extra.id === id) extra.on = on;
    return { ok: true, status: 200, json: async () => ({ ok: true }) };
  }
  return { ok: true, status: 200, json: async () => window.nextState };
};
// The window has no width at first in some runs, now and then for a whole run: nothing can
// be measured in it (every box is empty, or moves when the width comes).
window.sized = async () => {
  for (let tries = 0; !innerWidth; tries++) {
    if (tries === 100) throw new Error('the window never got its width');
    await new Promise(r => setTimeout(r, 50));
  }
};"""

# A run whose window never got its width measured nothing: it is run again.
TRIES = 3

# After setup.js: measures, changes something, measures again; the result goes in a <pre>.
MEASURE = """(async () => {
  await sized();
  const pause = ms => new Promise(r => setTimeout(r, ms));
  const box = n => { const r = n.getBoundingClientRect(); return [r.x, r.y, r.width, r.height].map(Math.round); };
  const cards = () => [...document.querySelectorAll('.extra, .part-step')].map(card =>
    [...card.querySelectorAll('h3, p, .caption, .switch, .packages-toggle, .row-title, li')].map(box));
  const page = () => ['main', '.track', '#phase-badge', '#steps', '#notices'].map(s => box(document.querySelector(s)));
  const result = { presses: [], states: [] };
  await pause(1500);
  // Every switch pressed, then every switch pressed back: each press is measured
  // against the page as it was just before it (on to off, off to on).
  for (const pass of [1, 2]) {
    for (const input of document.querySelectorAll('.extra input, .part-step input:not(:disabled)')) {
      const before = JSON.stringify(cards());
      input.click();
      await pause(300);
      result.presses.push(before === JSON.stringify(cards()));
    }
  }
  result.captions = [...document.querySelectorAll('.extra .caption')].map(c => c.textContent);
  // A part's switches: reached with the keyboard, saying what they are, and remembered.
  result.switches = [...document.querySelectorAll('.part-step input')].map(input => {
    input.focus();
    return [input.type, input.getAttribute('role'), input.getAttribute('aria-label'), document.activeElement === input];
  });
  const first = document.querySelector('.part-step input:not(:disabled)');
  if (first) {
    first.click();
    await pause(100);
    let kept = null;
    try { kept = Object.keys(sessionStorage).filter(k => k.startsWith('neko-part:')).map(k => [k, sessionStorage.getItem(k)]); } catch { kept = 'no storage'; }
    result.kept = kept;
    result.partOn = [...document.querySelectorAll('.part-step input')].map(i => i.checked);
    result.partCaptions = [...document.querySelectorAll('.part-step .caption')].map(c => c.textContent);
  }
  for (const state of %s) {
    window.nextState = state;
    await pause(1500);
    const badge = document.getElementById('phase-badge');
    result.states.push({ boxes: page(), state: badge.dataset.state, words: badge.textContent });
  }
  const pre = document.createElement('pre');
  pre.id = 'measured';
  pre.textContent = JSON.stringify(result);
  document.body.append(pre);
})();"""


# After setup.js: every element of the finishing page wider than the box it is in.
TOO_WIDE = """(async () => {
  await sized();
  await new Promise(r => setTimeout(r, 2500));
  const page = document.querySelector('.finish-page');
  const tooWide = [...document.querySelectorAll('#finished *')]
    .filter(e => e.parentElement && getComputedStyle(e).display !== 'inline'
      && e.getBoundingClientRect().right > e.parentElement.getBoundingClientRect().right + 1)
    .map(e => e.tagName + '.' + e.className);
  const pre = document.createElement('pre');
  pre.id = 'measured';
  pre.textContent = JSON.stringify({ width: innerWidth, shown: !!page && !page.hidden, too_wide: tooWide });
  document.body.append(pre);
})();"""


# The page in a frame of a given width, and the script that hands what was measured in it to the
# page around it (whose text Chrome prints).
FRAME = """<!doctype html><meta charset="utf-8"><body style="margin:0">
<script>addEventListener('message', e => {
  const pre = document.createElement('pre'); pre.id = 'measured'; pre.textContent = e.data; document.body.append(pre);
});</script><iframe src="index.html" style="border:0;width:%dpx;height:900px"></iframe>"""
FRAME_ANSWERS = """<script>{
  const wait = setInterval(() => {
    const found = document.getElementById('measured');
    if (found) { clearInterval(wait); parent.postMessage(found.textContent, '*'); }
  }, 200);
}</script>"""


# After setup.js: the words beside Continue, and the review's title and the line under it.
SAID = """(async () => {
  await sized();
  await new Promise(r => setTimeout(r, 2500));
  const pre = document.createElement('pre');
  pre.id = 'measured';
  pre.textContent = JSON.stringify(['choose-hint', 'review-title', 'review-intro'].map(id => document.getElementById(id).textContent));
  document.body.append(pre);
})();"""


@unittest.skipUnless(browser(), 'no headless Chrome, Chromium or Edge here')
class NothingMovesTests(unittest.TestCase):
    """The page measured in a real browser at the window's usual size and narrow."""

    def measure(self, first, states, size, script=None, framed=None):
        """Runs `script` (MEASURE, with `states` in it, by default) on the page and returns
        what it put in its <pre id="measured">. `framed`: a width in pixels the page really
        has, inside a frame: Chrome never makes a window itself narrower than about 500."""
        with tempfile.TemporaryDirectory() as folder:
            folder = Path(folder)
            (folder / 'static').mkdir()
            for name in ('setup.css', 'setup.js', 'theme.js'):
                shutil.copy(PAGE / name, folder / 'static' / name)
            shutil.copy(ROOT / 'dashboard/theme.css', folder / 'static/theme.css')
            shutil.copy(ROOT / 'dashboard/logo.svg', folder / 'static/logo.svg')
            (folder / 'static/stub.js').write_text(STUB % json.dumps(first), encoding='utf-8')
            (folder / 'static/measure.js').write_text(script or MEASURE % json.dumps(states), encoding='utf-8')
            html = (PAGE / 'index.html').read_text(encoding='utf-8')
            html = html.replace(
                '<script src="static/theme.js"></script>',
                '<script src="static/stub.js"></script><script src="static/theme.js"></script>',
            ).replace('</head>', '<script src="static/measure.js" defer></script></head>')
            page = folder / 'index.html'
            if framed:
                html = html.replace('</head>', FRAME_ANSWERS + '</head>')
            page.write_text(html, encoding='utf-8')
            if framed:
                page = folder / 'framed.html'
                page.write_text(FRAME % framed, encoding='utf-8')
            for _ in range(TRIES):
                shown = subprocess.run(
                    [
                        browser(),
                        '--headless',
                        '--disable-gpu',
                        '--no-sandbox',
                        '--no-first-run',
                        f'--user-data-dir={folder / "profile"}',
                        f'--window-size={size}',
                        '--virtual-time-budget=30000',
                        '--dump-dom',
                        page.as_uri(),
                    ],
                    capture_output=True,
                    text=True,
                    encoding='utf-8',
                    timeout=120,
                    check=False,
                )
                found = re.search(r'<pre id="measured">(.*?)</pre>', shown.stdout, re.S)
                if found:
                    break
        self.assertIsNotNone(found, shown.stderr[-2000:])
        return json.loads(found.group(1).replace('&quot;', '"').replace('&amp;', '&'))

    def test_choosing_moves_nothing_on_the_choose_screen(self):
        # A card's title must not share its row with the switch's caption, which changes
        # from "asked later" to "yes" (or from nothing to "no") and would rewrap the title.
        for size in ('1180,480', '700,620'):
            with self.subTest(size=size):
                measured = self.measure(CHOOSE, [], size)
                # Each title, description, caption and switch is measured before and after
                # every press, both ways: none may move when its option is toggled.
                self.assertEqual(len(measured['presses']), 2 * len(CHOOSE['extras']))
                self.assertTrue(all(measured['presses']), measured['presses'])
                # The captions did change under the measuring (it measured a real toggle).
                self.assertEqual(measured['captions'], ['yes', 'yes', 'yes', 'yes', 'no'])

    def test_sliding_a_steps_yes_moves_nothing_and_works_from_the_keyboard(self):
        """The phone part's steps each have a switch: done, or not yet."""
        part = {
            'form': 'part', 'fields': {'answer': '', 'done': ''}, 'asking': 'answer', 'title': 'Set up your phone',
            'id': 'phone_ready', 'question': 'Is your phone set up, and did an app open on mobile data?',
            'steps': [
                {'id': 'tailscale', 'title': 'Tailscale on the phone', 'done': False,
                 'lines': ['Install Tailscale on the phone from the App Store or Google Play, long enough to wrap.']},
                {'id': 'jellyfin', 'title': 'Jellyfin: movies and shows', 'lines': ['Open the app.'], 'done': False},
                {'id': 'immich', 'title': 'Immich: photos', 'lines': ['Open the app.'], 'done': True},
            ],
        }  # fmt: skip
        asked = {
            **QUESTION,
            'question': {**QUESTION['question'], 'text': part['question'] + ' [yes/no]: ', 'page': part},
        }
        for size in ('1180,480', '700,620'):
            with self.subTest(size=size):
                measured = self.measure(asked, [], size)
                # Two switches that can be slid, each pressed and pressed back: nothing moved.
                self.assertEqual(measured['presses'], [True, True, True, True])
                self.assertEqual(
                    measured['switches'],
                    [
                        ['checkbox', 'switch', 'Done: Tailscale on the phone', True],
                        ['checkbox', 'switch', 'Done: Jellyfin: movies and shows', True],
                        ['checkbox', 'switch', 'Done: Immich: photos', False],  # done last time: not to be changed
                    ],
                )
                self.assertEqual(measured['partOn'], [True, False, True])
                self.assertEqual(measured['partCaptions'], ['done', 'not yet', 'done'])  # as a person reads it
                # What was slid is kept for a reload of the window, where the browser allows it.
                if measured['kept'] != 'no storage':
                    self.assertIn(['neko-part:phone_ready:tailscale', 'yes'], measured['kept'])

    def test_the_finishing_page_keeps_to_a_narrow_window(self):
        """In a window 390 pixels wide (a phone's) each app's card on the finishing page fits: its
        states, its address and its test's buttons are not cut off at the right edge."""
        import finish_page
        import wizard
        from test_finish_window import CONFIG, SUMMARY

        with mock.patch.object(wizard, 'dashboard_port', return_value=8787):
            page = finish_page.page(CONFIG, SUMMARY, pin_set=True)
        finished = {**RUNNING, 'phase': 'finished', 'finish_page': page, 'title': 'Setup finished', 'finish': ['x']}
        measured = self.measure(finished, [], '700,900', script=TOO_WIDE, framed=390)
        self.assertEqual(measured['width'], 390)
        self.assertTrue(measured['shown'], 'the finishing page was not shown')
        self.assertEqual(measured['too_wide'], [])

    def test_a_second_run_says_nothing_changes_not_nothing_is_installed(self):
        """On a server set up already the window replaces the first-install words ("Nothing
        is installed yet") beside Continue and under the review's title."""
        import explanations

        review = {
            'title': explanations.REVIEW_TITLE_AGAIN,
            'button': explanations.APPLY,
            'intro': explanations.REVIEW_INTRO_AGAIN,
            'note': explanations.CHOOSE_NOTE_AGAIN,
            'sections': [],
        }
        measured = self.measure({**CHOOSE, 'review': review}, [], '1180,860', script=SAID)
        self.assertEqual(
            measured, [explanations.CHOOSE_NOTE_AGAIN, explanations.REVIEW_TITLE_AGAIN, explanations.REVIEW_INTRO_AGAIN]
        )

    def test_a_question_coming_and_going_moves_nothing(self):
        # The "needs an answer" strip must not push the page down when a question comes, nor
        # the badge's words ("Working…", "Action required") slide the progress bar sideways.
        for size in ('1180,480', '700,620'):
            with self.subTest(size=size):
                states = self.measure(RUNNING, [RUNNING, QUESTION, RUNNING], size)['states']
                self.assertEqual([s['state'] for s in states], ['working', 'waiting', 'working'])
                self.assertEqual([s['words'] for s in states], ['Working…', 'Action required', 'Working…'])
                boxes = [s['boxes'] for s in states]
                if size == '700,620':
                    # One column: the step list comes under the question and follows its
                    # height; the page, the bar, the badge and the strip stay put.
                    boxes = [[b for i, b in enumerate(page) if i != 3] for page in boxes]
                self.assertEqual(len({json.dumps(page) for page in boxes}), 1, states)


def colours(theme, look='neko'):
    """theme.css's colours in one theme of one look: light-dark(light, dark).
    Moonlit Neko's are the first block, Professional's (the look the window starts
    with) the block named for it."""
    css = (ROOT / 'dashboard/theme.css').read_text(encoding='utf-8')
    moonlit, professional = css.split(":root[data-neko-look='professional']")
    css = professional if look == 'professional' else moonlit
    pairs = re.findall(r'--([a-z-]+): light-dark\((#[0-9a-f]{6}), (#[0-9a-f]{6})\)', css)
    return {name: lamplight if theme == 'light' else night for name, lamplight, night in pairs}


def rgb(hex_colour):
    return [int(hex_colour[i : i + 2], 16) for i in (1, 3, 5)]


def mix(first, share, second):
    """color-mix(in srgb, first share%, second)."""
    return [a * share / 100 + b * (100 - share) / 100 for a, b in zip(rgb(first), rgb(second))]


def contrast(text, surface):
    def luminance(channels):
        linear = [c / 255 / 12.92 if c / 255 <= 0.04045 else ((c / 255 + 0.055) / 1.055) ** 2.4 for c in channels]
        return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]

    light, dark = sorted((luminance(text), luminance(surface)), reverse=True)
    return (light + 0.05) / (dark + 0.05)


class ThemeTests(unittest.TestCase):
    def test_night_by_default_with_the_switch_and_no_following_the_device(self):
        html = (PAGE / 'index.html').read_text(encoding='utf-8')
        css = (PAGE / 'setup.css').read_text(encoding='utf-8')
        script = (PAGE / 'theme.js').read_text(encoding='utf-8')
        # Dark, in the Professional look, named on the page itself: the first paint is its colours.
        self.assertIn('<html lang="en-GB" dir="ltr" data-neko-theme="dark" data-neko-look="professional">', html)
        self.assertIn('id="theme-toggle"', html)
        self.assertIn('id="look-toggle"', html)  # the cat's colours are a press away
        self.assertIn("return look === 'neko' ? 'neko' : 'professional';", script)  # anything else is Professional
        # Set before the page is drawn: not deferred, and before setup.js.
        self.assertIn('<script src="static/theme.js"></script>', html)
        self.assertLess(html.index('static/theme.js'), html.index('static/setup.js'))
        self.assertNotIn('light dark', css.split('}')[0])  # not just the device's own light or dark
        self.assertIn("return theme === 'light' ? 'light' : 'dark';", script)  # anything else is Night

    def test_the_choice_is_remembered_only_where_the_browser_allows(self):
        script = (PAGE / 'theme.js').read_text(encoding='utf-8')
        for use in ('localStorage.getItem(key)', 'localStorage.setItem(key'):
            self.assertEqual(script.count('localStorage.' + use.split('.')[1].split('(')[0]), 1)  # the one place
            before = script[: script.index(use)]
            self.assertGreater(before.rfind('try {'), before.rfind('}'), use + ' must be inside try')
        self.assertIn("const KEY = 'neko-theme';", script)  # the dashboard's names and format
        self.assertIn("const LOOK_KEY = 'neko-look';", script)

    def test_the_window_serves_the_theme_script(self):
        import sys

        sys.path.insert(0, str(ROOT))
        try:
            import setup_gui
        except ImportError:  # (pwd: not on Windows)
            self.skipTest('setup_gui needs a Linux system')
        self.assertEqual(setup_gui.STATIC['theme.js'], ('theme.js', 'text/javascript; charset=utf-8'))

    def test_the_professional_look_reads_on_every_setup_surface_in_both_themes(self):
        """The window starts in the Professional look. Its colours are the
        dashboard's, promised at 4.5:1 there (theme.css); the window's own surfaces are
        held to the same."""
        for theme in ('light', 'dark'):
            c = colours(theme, 'professional')
            self.assertNotEqual(c, colours(theme))  # its own colours, not the cat's
            surfaces = {
                'page': rgb(c['bg']),
                'header': rgb(c['side']),
                'card': rgb(c['surface']),
                'raised': rgb(c['raised']),
                'card that is on': mix(c['purple-soft'], 45, c['surface']),
                'running step': rgb(c['purple-soft']),
                'question strip': mix(c['amber'], 16, c['surface']),
            }
            for surface_name, surface in surfaces.items():
                for text_name in ('text', 'muted'):
                    with self.subTest(theme=theme, text=text_name, surface=surface_name):
                        self.assertGreaterEqual(contrast(rgb(c[text_name]), surface), 4.5)
            with self.subTest(theme=theme, text='amber', surface='question strip'):
                self.assertGreaterEqual(contrast(rgb(c['amber']), surfaces['question strip']), 4.5)
            with self.subTest(theme=theme, text='purple', surface='running step'):
                self.assertGreaterEqual(contrast(rgb(c['purple']), surfaces['running step']), 4.5)

    def test_text_reads_at_five_to_one_on_every_setup_surface_in_both_themes(self):
        # theme.css promises 5:1; the setup window adds surfaces of its own (a card that is
        # on, the notice strips), checked here like the shared ones.
        for theme in ('light', 'dark'):
            c = colours(theme)
            surfaces = {
                'page': rgb(c['bg']),
                'header': rgb(c['side']),
                'card': rgb(c['surface']),
                'raised': rgb(c['raised']),
                'card that is on': mix(c['purple-soft'], 45, c['surface']),
                'running step': rgb(c['purple-soft']),
                'question strip': mix(c['amber'], 16, c['surface']),
            }
            texts = {'text': rgb(c['text']), 'muted': rgb(c['muted'])}
            for surface_name, surface in surfaces.items():
                for text_name, text in texts.items():
                    with self.subTest(theme=theme, text=text_name, surface=surface_name):
                        self.assertGreaterEqual(contrast(text, surface), 5)
            with self.subTest(theme=theme, text='amber', surface='question strip'):
                self.assertGreaterEqual(contrast(rgb(c['amber']), surfaces['question strip']), 5)
            with self.subTest(theme=theme, text='purple', surface='running step'):
                self.assertGreaterEqual(contrast(rgb(c['purple']), surfaces['running step']), 5)


if __name__ == '__main__':
    unittest.main()
