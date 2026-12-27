"""Each page of the dashboard says a thing once: the title is in the top bar and no panel repeats
it, Home says once that all is well, a card's sentence adds to its badge, and what a reading does
not know is not said as if it were known."""

import real_computer_guard  # noqa: F401  (first of all: no test touches the real computer, TESTING.md)
import re
import shutil
import time
import unittest
from html.parser import HTMLParser
from pathlib import Path

from test_dashboard_page import page, status

ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which('node')
HTML = (ROOT / 'dashboard/index.html').read_text(encoding='utf-8')
APP = (ROOT / 'dashboard/app.js').read_text(encoding='utf-8')


class Headings(HTMLParser):
    """The headings of index.html: (level, its text, the pages that show it, seen or only read out)."""

    def __init__(self):
        super().__init__()
        self.pages, self.found, self.open = [], [], None

    def handle_starttag(self, tag, attrs):
        given = dict(attrs)
        if tag == 'section':
            self.pages = given.get('data-page', '').split()
        if re.fullmatch('h[1-6]', tag):
            only = given.get('data-only')
            self.open = [int(tag[1]), '', [only] if only else self.pages, 'sr-only' not in given.get('class', '')]

    def handle_data(self, data):
        if self.open:
            self.open[1] += data

    def handle_endtag(self, tag):
        if tag == 'section':
            self.pages = []
        if self.open and re.fullmatch('h[1-6]', tag):
            self.found.append((self.open[0], self.open[1].strip(), self.open[2], self.open[3]))
            self.open = None


def headings():
    reader = Headings()
    reader.feed(HTML)
    return reader.found


class TitleTests(unittest.TestCase):
    def test_no_panel_repeats_the_title_of_its_page(self):
        titles = dict(re.findall(r"^  (\w+): '([^']+)',?$", APP[APP.index('const ROUTES = {') :][:900], re.M))
        self.assertEqual(titles['attention'], 'Alerts')
        for _, words, pages, _ in headings():
            for shown in pages:
                with self.subTest(page=shown, heading=words):
                    self.assertNotEqual(words, titles.get(shown))

    def test_a_page_has_one_title_and_named_panels(self):
        self.assertEqual([words for level, words, _, _ in headings() if level == 1], ['Home'])  # route() fills it in
        for section in re.findall(r'<section[^>]*data-page="[^"]*"[^>]*>', HTML):
            named = re.search(r'aria-(?:labelledby|label)="', section)
            pages = re.search(r'data-page="([^"]*)"', section)[1].split()
            with self.subTest(pages=pages):
                self.assertTrue(named or any(set(shown) & set(pages) for _, _, shown, _ in headings()))


@unittest.skipUnless(NODE, 'node is not installed')
class HomeTests(unittest.TestCase):
    def home(self, issues=(), live=None, live_error=None, **given):
        [said] = page(
            ('homeSays', {'s': status(**given), 'issues': list(issues), 'live': live, 'liveError': live_error})
        )
        return said

    def test_all_well_is_said_once(self):
        calm = self.home()
        self.assertEqual((calm['badge'], calm['alerts']), (False, False))
        alert = {'id': 'a', 'level': 'critical', 'title': 'A', 'detail': 'B', 'guide': 'general'}
        # The headline names the first alert and counts the others: no badge counts them again.
        for issues in ([alert], [alert, {**alert, 'id': 'b'}]):
            said = self.home(issues)
            self.assertEqual((said['badge'], said['alerts']), (False, True))
        # That the readings are old is not in that headline, so the badge says it.
        self.assertTrue(self.home([alert], generated_at=time.time() - 86400)['badge'])

    def test_no_sensor_is_said_only_when_the_server_reported_its_sensors(self):
        live = {'generated_at': time.time(), 'sensors': []}
        self.assertIn('No CPU temperature sensor found', self.home(live=live)['temperature'])
        away = self.home(live_error='E20')['temperature']
        self.assertNotIn('No CPU temperature sensor found', away)
        self.assertIn('Live hardware data is unavailable (E20)', away)
        self.assertNotIn('No CPU temperature sensor found', self.home()['temperature'])


@unittest.skipUnless(NODE, 'node is not installed')
class CardTests(unittest.TestCase):
    def test_what_is_not_set_up_is_said_by_the_badge_and_explained_by_the_sentence(self):
        for guide in ('heartbeat', 'notifications'):
            [card] = page(('monitorCard', [guide, {'timer': {'installed': False}}, False]))
            self.assertEqual(card.count('Not set up'), 1, card)
            self.assertIn('The guide shows how to set it up.', card)

    def test_a_reason_that_is_a_sentence_gives_one_full_stop(self):
        item = {'id': 'tv', 'title': 'Steam', 'way': 'add', 'state': 'needs_you', 'reason': 'Sign in on the TV.'}
        [card] = page(('addCard', [item, {}, False]))
        self.assertIn('Still to do: Sign in on the TV.', card['lines'])

    def test_an_error_code_comes_after_its_words(self):
        self.assertEqual(
            page(
                ('controlMessage', {'error': 'E42', 'message': 'Reload the page.'}),
                ('controlMessage', {'error': 'E46', 'message': 'Not saved'}),
                ('controlMessage', {'error': 'E42'}),
                ('controlMessage', {}),
            ),
            [
                'Reload the page. (E42)',
                'Not saved. (E46)',
                'This request is not supported. (E42)',
                'Can’t reach your server. (E01)',
            ],
        )


if __name__ == '__main__':
    unittest.main()
