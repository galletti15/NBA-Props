import random, unittest
import ncaab_ratings as r


def synth(seed=1):
    rnd = random.Random(seed)
    teams = {'S%d' % i: 8 for i in range(6)}
    teams.update({'W%d' % i: -8 for i in range(6)})
    rows = []
    for _ in range(400):
        a, b = rnd.sample(list(teams), 2)
        rows.append((a, b, 1, 70 + 1.5 + teams[a] / 2 - teams[b] / 2 * -1 * -1 + rnd.gauss(0, 4)))
        rows.append((b, a, -1, 70 - 1.5 + teams[b] / 2 - teams[a] / 2 * -1 * -1 + rnd.gauss(0, 4)))
    return rows


class Ratings(unittest.TestCase):
    def test_strong_beats_weak_by_double_digits(self):
        m = r.fit(synth())
        p = r.project(m, 'S0', 'W0')
        self.assertGreater(p['margin'], 10)

    def test_schedule_adjustment(self):
        rows = []
        for i in range(8):
            rows += [('A', 'weak%d' % i, 1, 80), ('weak%d' % i, 'A', -1, 60)]
            rows += [('B', 'strong%d' % i, 1, 80), ('strong%d' % i, 'B', -1, 60)]
            rows += [('strong%d' % i, 'weak%d' % i, 1, 90), ('weak%d' % i, 'strong%d' % i, -1, 55)]
        m = r.fit(rows)
        self.assertGreater(m['off']['B'], m['off']['A'])

    def test_min_games_and_neutral(self):
        m = r.fit(synth())
        self.assertIsNone(r.project(m, 'S0', 'unknown'))
        self.assertEqual(r.project(m, 'S0', 'W0', neutral=True)['margin'] > 0, True)

    def test_parse_skips_unfinished(self):
        data = {'events': [{'competitions': [{'status': {'type': {'completed': False}}, 'competitors': []}]}]}
        self.assertEqual(r.parse_scoreboard(data), [])

    def test_parse_completed(self):
        comp = {'status': {'type': {'completed': True}}, 'neutralSite': False, 'competitors': [
            {'score': '80', 'homeAway': 'home', 'team': {'id': 1}}, {'score': '60', 'homeAway': 'away', 'team': {'id': 2}}]}
        rows = r.parse_scoreboard({'events': [{'competitions': [comp]}]})
        self.assertEqual(rows, [('1', '2', 1, 80.0), ('2', '1', -1, 60.0)])


if __name__ == '__main__':
    unittest.main()
