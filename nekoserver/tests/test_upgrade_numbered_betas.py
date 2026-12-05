"""The upgrade reads numbered betas such as "v2.0.0-beta.2" as releases, ranked after the
1.x ones. Read as no release at all, a beta "is not newer than this release", and no 1.x
server could move to it from the dashboard."""

import real_computer_guard  # noqa: F401  (first of all: no test touches the real computer, TESTING.md)
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import upgrade  # noqa: E402
from neko_common import release_name  # noqa: E402


class NumberedBetaTests(unittest.TestCase):
    def test_betas_rank_after_this_release_and_before_their_own(self):
        order = ['v1.2.3', 'v1.2.4', 'v2.0.0-beta.1', 'v2.0.0-beta.2', 'v2.0.0-beta.10', 'v2.0.0-rc.1', 'v2.0.0']
        ranks = [upgrade.numbers(tag) for tag in order]
        self.assertEqual(ranks, sorted(ranks))
        self.assertGreater(upgrade.numbers('v2.0.0-beta.2'), upgrade.numbers('1.2.4'))

    def test_the_old_beta_tags_still_rank_as_their_release(self):
        self.assertEqual(upgrade.numbers('v0.46.1-beta'), upgrade.numbers('v0.46.1'))
        self.assertIsNone(upgrade.numbers('v2.0.0-beta.x'))

    def test_the_name_the_beta_s_dashboard_answers_with(self):
        self.assertEqual(release_name(upgrade.numbers('v2.0.0-beta.2')), '2.0.0-beta.2')
        self.assertEqual(release_name(upgrade.numbers('v1.2.4')), '1.2.4')


if __name__ == '__main__':
    unittest.main()
