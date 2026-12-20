"""The Themes page: the colours of every theme added for the Professional layout are
measured as Professional's own are (tests/test_professional_theme.py), in both schemes, and
each theme the page offers has its colours and a picture of itself."""

import real_computer_guard  # noqa: F401  (first of all: no test touches the real computer, TESTING.md)
import re
import unittest
from pathlib import Path

from test_dashboard_page import NODE, page
from test_professional_theme import SHAPE, TEXT, contrast, luminance, mixed

ROOT = Path(__file__).resolve().parents[1]
THEME = (ROOT / 'dashboard/theme.css').read_text()
APP = (ROOT / 'dashboard/app.js').read_text()


def colour_sets():
    """{name: {'light': {token: hex}, 'dark': {...}}} of every [data-neko-colours] block."""
    found = {}
    for name, block in re.findall(
        r":root\[data-neko-colours='([a-z-]+)'\],\n\[data-neko-preview='\1'\] \{([^}]*)\}", THEME
    ):
        modes = {'light': {}, 'dark': {}}
        for token, light, dark in re.findall(r'--([a-z-]+): light-dark\((#[0-9a-f]{6}), (#[0-9a-f]{6})\)', block):
            modes['light'][token] = light
            modes['dark'][token] = dark
        found[name] = modes
    return found


class ColourTests(unittest.TestCase):
    def setUp(self):
        self.sets = colour_sets()

    def each(self):
        for name, modes in self.sets.items():
            for scheme, tokens in modes.items():
                yield f'{name}, {scheme}', tokens

    def test_every_set_gives_every_colour_the_page_uses(self):
        self.assertEqual(sorted(self.sets), ['contrast', 'ocean', 'rose'])
        first = THEME[: THEME.index(":root[data-neko-look='professional']")]
        names = set(re.findall(r'--([a-z-]+): light-dark\(', first))
        for where, tokens in self.each():
            self.assertEqual(set(tokens), names, where)

    def test_every_text_colour_reads_on_every_surface(self):
        for where, t in self.each():
            for text in ('text', 'muted', 'purple', 'mint', 'amber', 'red', 'peach', 'pink'):
                for surface in ('bg', 'side', 'surface', 'raised', 'purple-soft'):
                    ratio = contrast(t[text], t[surface])
                    self.assertGreaterEqual(ratio, TEXT, f'{where}: {text} on {surface} is {ratio:.2f}:1')

    def test_badges_buttons_and_status_shapes_read(self):
        for where, t in self.each():
            for status in ('mint', 'amber', 'red'):
                ratio = contrast(t[status], mixed(t[status], 0.13, t['surface']))
                self.assertGreaterEqual(ratio, TEXT, f'{where}: {status} badge is {ratio:.2f}:1')
                for surface in ('bg', 'surface', 'raised'):
                    self.assertGreaterEqual(contrast(t[status], t[surface]), SHAPE, f'{where}: {status} shape')
            self.assertGreaterEqual(contrast(t['bg'], t['purple']), TEXT, f'{where}: button text')

    def test_the_status_colours_differ_in_lightness_not_only_hue(self):
        for where, t in self.each():
            values = sorted(luminance(t[s]) for s in ('mint', 'amber', 'red'))
            for darker, lighter in zip(values, values[1:]):
                self.assertGreater(lighter / darker, 1.2, where)

    def test_high_contrast_is_what_it_says(self):
        for scheme, t in self.sets['contrast'].items():
            for surface in ('bg', 'side', 'surface', 'raised'):
                self.assertGreaterEqual(contrast(t['text'], t[surface]), 15, scheme)
                self.assertGreaterEqual(contrast(t['muted'], t[surface]), 10, scheme)
            self.assertGreaterEqual(contrast(t['line'], t['bg']), SHAPE, scheme)  # its lines are seen too


class ThemeListTests(unittest.TestCase):
    def test_every_theme_offered_has_its_colours_and_its_picture(self):
        looks = APP[APP.index('const LOOKS = {') : APP.index("const FIRST_LOOK = 'professional';")]
        offered = re.findall(r"\n  '?([a-z-]+)'?: \{", looks)
        self.assertEqual(offered, ['professional', 'neko', 'high-contrast', 'ocean', 'rose'])
        for colours in re.findall(r"colours: '([a-z-]+)'", looks):
            self.assertIn(colours, colour_sets())
        # A picture takes a base theme's colours too.
        for base in ('neko', 'professional'):
            self.assertIn(f"[data-neko-preview='{base}']", THEME)
        # Every name is one the server keeps (preferences.rs: lower-case letters, digits, "-").
        for name in offered:
            self.assertRegex(name, r'^[a-z0-9-]{1,32}$')

    def test_the_page_is_in_the_menu_and_the_layout_follows_the_base_theme(self):
        html = (ROOT / 'dashboard/index.html').read_text()
        self.assertIn('href="#themes" data-route="themes"', html)
        self.assertIn('data-page="themes"', html)
        self.assertIn("themes: 'Themes',", APP)
        self.assertIn('document.documentElement.dataset.nekoLook = chosen.base;', APP)
        self.assertIn("return LOOKS[look()].base === 'professional';", APP)


class ServiceTests(unittest.TestCase):
    def test_the_dashboards_service_is_started_with_options_its_program_takes(self):
        """Every option the service is given (such as --prefs) is one the program knows;
        otherwise the dashboard does not come up at all."""
        import sys

        sys.path.insert(0, str(ROOT))
        from modules import dashboard

        units = dashboard.units(Path('/srv/n'), Path('/opt/x'), Path('/etc/x.json'), 8787, 60, 'neko.tail1.ts.net')
        service = units[dashboard.SERVICE]
        line = next(line for line in service.splitlines() if line.startswith('ExecStart='))
        given = re.findall(r' --([a-z-]+)', line)
        taken = re.search(r'"serve" => vec!\[([^\]]*)\]', (ROOT / 'runtime/src/main.rs').read_text()).group(1)
        self.assertLessEqual(set(given), set(re.findall(r'"([a-z-]+)"', taken)), line)
        self.assertIn('prefs', given)
        # The one folder it may write in is systemd's own for it, kept over restarts.
        self.assertIn(f'--prefs /var/lib/private/{dashboard.PREFS} ', line)
        self.assertIn(f'StateDirectory={dashboard.PREFS}\n', service)
        self.assertTrue(line.endswith('--port 8787 --public-host neko.tail1.ts.net'))  # read back by setup


@unittest.skipUnless(NODE, 'node is not installed')
class RememberedTests(unittest.TestCase):
    """The theme is remembered for the person, where the server knows who they are."""

    def test_what_the_server_keeps_is_taken_and_who_it_is_for_is_said(self):
        amy = {'ok': True, 'who': 'amy@example.com', 'kept': True, 'preferences': {'look': 'ocean', 'theme': 'light'}}
        same = {'ok': True, 'who': 'this server', 'kept': True, 'preferences': {'look': 'professional'}}
        home = {'ok': True, 'who': None, 'kept': False, 'preferences': None}
        gone = {'ok': True, 'who': 'amy@example.com', 'kept': True, 'preferences': {'look': 'no-such-theme'}}
        (took, hers), (kept, servers), (none, browser), (unknown, _) = page(
            ('themesKept', [amy]), ('themesKept', [same]), ('themesKept', [home]), ('themesKept', [gone])
        )
        self.assertTrue(took)  # chosen on another device since: this browser takes it
        self.assertIn('Your theme is saved for amy@example.com, on every device', hers)
        self.assertFalse(kept)  # what this browser has already
        self.assertEqual(servers, 'Your theme is saved for the browser on the server itself.')
        self.assertFalse(none)
        self.assertIn('Your theme is saved in this browser only, because on the home network', browser)
        self.assertFalse(unknown)  # a theme this release does not have is left alone

    def test_only_the_choice_made_is_sent_and_one_not_sent_is_sent_later(self):
        """Only the choice made is sent, so a second device that only switches to light does
        not send its own theme over the one chosen on the first; and a choice made while
        the server cannot be reached is sent later, not undone at the next load."""
        source = (ROOT / 'dashboard/app.js').read_text()
        self.assertIn("void keepPreferences(['theme']);", source)  # the switch at the top
        self.assertIn('void keepPreferences([key]);', source)  # a choice in Settings
        self.assertIn("void keepPreferences(scheme ? ['look', 'theme'] : ['look']);", source)
        self.assertIn("saveStore('unsent', sending);", source)
        self.assertIn("words(readStore('unsent', [])).filter(key => !sending.includes(key))", source)
        self.assertIn("void keepPreferences(unsent);", source)
        # The server changes only what was sent (preferences.rs).
        rust = (ROOT / 'runtime/src/preferences.rs').read_text()
        self.assertIn('choices.insert(name.clone(), value.clone());', rust)
        # The page's checkbox reads the theme as it is when pressed, and the page is drawn
        # again whenever the look is applied.
        self.assertIn("chooseTheme(look(), box.checked ? 'system' : shownTheme(), box.id)", source)
        self.assertIn('themesShown(); // the Themes page marks what is chosen now', source)
        # A browser's odd kept value is never sent (the server would refuse the whole request).
        self.assertIn('KEPT_VALUES[key].includes(value) ? value : KEPT_FIRST[key]', source)


if __name__ == '__main__':
    unittest.main()
