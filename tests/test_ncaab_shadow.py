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
        evs = [{'competitions': [comp(h, a, 85, 60)]} for h, a in (('1', '2'), ('1', '3'), ('2', '3'))]
        evs += [{'competitions': [comp(a, h, 70, 72)]} for h, a in (('1', '2'), ('1', '3'), ('2', '3'))]
        return {'events': evs}

    @staticmethod
    def team_index(route):
        return {'florida': '1', 'vermont': '2', 'other': '3'}


class Shadow(unittest.TestCase):
    def test_attaches_projection_and_caches_old_days(self):
        now = datetime(2026, 11, 8, 15, tzinfo=timezone.utc)
        state, res = {}, {'games': [{'home': 'Florida', 'away': 'Vermont'}, {'home': 'Nobody', 'away': 'Vermont'}]}
        sh.add_shadow(res, 'x', Totals, state, now)
        self.assertIsNotNone(res['games'][0]['projection_v2'])
        self.assertIsNone(res['games'][1]['projection_v2'])
        first = Totals.calls
        self.assertIn('20261101', state['ncaab_days'])
        self.assertNotIn('20261108', state['ncaab_days'])
        sh.add_shadow(res, 'x', Totals, state, now)
        self.assertEqual(Totals.calls - first, 2)

    def test_failure_is_reported_not_raised(self):
        class Bad(Totals):
            @staticmethod
            def get(url, **p):
                raise ValueError
        res = {'games': []}
        sh.add_shadow(res, 'x', Bad, {}, datetime(2026, 11, 8, tzinfo=timezone.utc))
        self.assertIn('unavailable', res['shadow_status'])


if __name__ == '__main__':
    unittest.main()
