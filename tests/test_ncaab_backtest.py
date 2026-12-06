import random, unittest
import ncaab_backtest as bt


def make_days(n_days=20, n_teams=40, seed=2):
    rnd = random.Random(seed)
    o = {i: rnd.gauss(0, 6) for i in range(n_teams)}
    d = {i: rnd.gauss(0, 6) for i in range(n_teams)}
    days = {}
    for k in range(n_days):
        rows = []
        for _ in range(25):
            h, a = rnd.sample(range(n_teams), 2)
            hp = 72 + 1.5 + o[h] + d[a] + rnd.gauss(0, 8)
            ap = 72 - 1.5 + o[a] + d[h] + rnd.gauss(0, 8)
            rows += [[str(h), str(a), 1, hp], [str(a), str(h), -1, ap]]
        days['202611%02d' % (k + 1)] = rows
    return days


class Backtest(unittest.TestCase):
    def test_games_from_pairs_home_first(self):
        rows = [['2', '1', -1, 60.0], ['1', '2', 1, 80.0]]
        self.assertEqual(bt.games_from(rows), [('1', '2', False, 80.0, 60.0)])

    def test_evaluate_reports_every_lambda(self):
        out = bt.evaluate(make_days(), warmup=8)
        self.assertEqual(set(out), {str(x) for x in bt.LAMBDAS})
        for v in out.values():
            self.assertGreater(v['games'], 0)
            self.assertLess(v['margin_mae'], v['margin_mae_if_predicting_zero'] + 3)

    def test_no_lookahead_first_test_day_uses_only_earlier_days(self):
        days = make_days(10)
        out = bt.evaluate(days, lams=(4,), warmup=9)
        self.assertLessEqual(out['4']['games'], 25)


if __name__ == '__main__':
    unittest.main()
