import unittest
from datetime import datetime, timezone
import ncaab_shadow as sh


def comp(h, a, hs, as_):
    return {'status': {'type': {'completed': True}}, 'competitors': [
        {'score': str(hs), 'homeAway': 'home', 'team': {'id': h}},
        {'score': str(as_), 'homeAway': 'away', 'team': {'id': a}}]}


class Totals:
    calls = 0
    key = staticmethod(lambda s: s.lower())

    @classmethod
    def get(cls, url, **p):
        cls.calls += 1
        return {'events': []}

    @staticmethod
    def team_index(route):
        return {'florida': '1', 'vermont': '2', 'other': '3'}


def games():
    return {'games': [
        {'home': 'Florida', 'away': 'Vermont', 'projection': {'home': 76, 'away': 71, 'total': 147}, 'sample': {'home': 12, 'away': 12}, 'model_status': 'old'},
        {'home': 'Nobody', 'away': 'Vermont', 'projection': None, 'sample': None, 'model_status': 'Team names not matched exactly to ESPN'},
        {'home': 'Other', 'away': 'Vermont', 'projection': {'home': 1, 'away': 1, 'total': 2}, 'sample': None, 'model_status': 'old'}]}


class Shadow(unittest.TestCase):
    def test_new_projection_replaces_old(self):
        now = datetime(2026, 11, 8, 15, tzinfo=timezone.utc)
        state, res = {}, games()
        sh.add_shadow(res, 'x', Totals, state, now)
        g = res['games'][0]
        self.assertEqual(g['projection']['margin'], 20.0)
        self.assertNotIn('projection_v2', g)
        self.assertIsNone(g['sample'])
        self.assertIn('Opponent-adjusted', g['model_status'])
        self.assertIsNone(res['games'][1]['projection'])
        self.assertEqual(res['games'][1]['model_status'], 'Team names not matched exactly to ESPN')
        self.assertIsNone(res['games'][2]['projection'])
        self.assertEqual(res['games'][2]['model_status'], 'Insufficient completed-game history')
        first = Totals.calls
        sh.add_shadow(res, 'x', Totals, state, now)
        self.assertEqual(Totals.calls - first, 2)

    def test_failure_keeps_older_projection_and_says_so(self):
        class Bad(Totals):
            @staticmethod
            def get(url, **p):
                raise ValueError
        res = games()
        sh.add_shadow(res, 'x', Bad, {}, datetime(2026, 11, 8, tzinfo=timezone.utc))
        self.assertEqual(res['games'][0]['projection']['total'], 147)
        self.assertIn('unavailable', res['shadow_status'])


if __name__ == '__main__':
    unittest.main()
