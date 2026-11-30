"""Offline tests for the free-plan team-total cache and per-game requests."""
import unittest
from datetime import timedelta
import free_plan_totals as fp
import totals_pipeline as tp

PATH = '/events/abc/odds'
PARAMS = {'markets': 'team_totals'}
BODY = {'bookmakers': [{'title': 'Book', 'markets': [{'key': 'team_totals', 'outcomes': [
    {'name': 'Over', 'description': 'Home Team', 'point': 110.5, 'price': 1.9},
    {'name': 'Under', 'description': 'Home Team', 'point': 110.5, 'price': 1.9}]}]}]}
EMPTY = {'bookmakers': []}


class Fetch:
    def __init__(self, remaining=400.0, error=None, body=BODY):
        self.calls, self.remaining, self.error, self.body = [], remaining, error, body

    def __call__(self, sport, path, params):
        self.calls.append(path)
        if self.error:
            raise self.error
        return self.body, self.remaining


class TeamTotalCache(unittest.TestCase):
    def test_fetches_once_per_game_per_day_when_lines_exist(self):
        state, fetch = {}, Fetch()
        for _ in range(3):
            fp.cached_odds(state, 'basketball_nba', PATH, PARAMS, fetch, '2026-11-30')
        self.assertEqual(fetch.calls, [PATH])
        self.assertEqual(state['remaining'], 400.0)

    def test_empty_results_are_not_cached_so_later_runs_recheck(self):
        state, fetch = {}, Fetch(body=EMPTY)
        for _ in range(3):
            self.assertEqual(fp.cached_odds(state, 'basketball_nba', PATH, PARAMS, fetch, '2026-11-30'), EMPTY)
        self.assertEqual(len(fetch.calls), 3)
        self.assertNotIn('abc', state['team_totals'])

    def test_lines_that_appear_later_are_cached(self):
        state = {}
        fp.cached_odds(state, 'basketball_nba', PATH, PARAMS, Fetch(body=EMPTY), '2026-11-30')
        late = Fetch()
        fp.cached_odds(state, 'basketball_nba', PATH, PARAMS, late, '2026-11-30')
        fp.cached_odds(state, 'basketball_nba', PATH, PARAMS, late, '2026-11-30')
        self.assertEqual(len(late.calls), 1)

    def test_new_day_fetches_again(self):
        state, fetch = {}, Fetch()
        fp.cached_odds(state, 'basketball_nba', PATH, PARAMS, fetch, '2026-11-30')
        fp.cached_odds(state, 'basketball_nba', PATH, PARAMS, fetch, '2026-12-01')
        self.assertEqual(len(fetch.calls), 2)

    def test_pauses_at_floor_without_fetching(self):
        state, fetch = {'balance_day': '2026-11-30', 'remaining': 50.0}, Fetch()
        with self.assertRaises(RuntimeError):
            fp.cached_odds(state, 'basketball_nba', PATH, PARAMS, fetch, '2026-11-30')
        self.assertEqual(fetch.calls, [])

    def test_game_totals_still_allowed_above_game_reserve(self):
        state = {'balance_day': '2026-11-30', 'remaining': 40.0}
        fetch_list = lambda sport, path, params: ([], 39.0)
        self.assertEqual(fp.cached_odds(state, 'basketball_nba', '/odds', {'markets': 'totals'}, fetch_list, '2026-11-30'), [])

    def test_failure_is_cached_for_the_day(self):
        state, fetch = {}, Fetch(error=RuntimeError('Odds provider HTTP 422'))
        for _ in range(2):
            with self.assertRaises(RuntimeError):
                fp.cached_odds(state, 'basketball_ncaab', PATH, PARAMS, fetch, '2026-11-30')
        self.assertEqual(len(fetch.calls), 1)

    def test_unknown_requests_are_rejected(self):
        with self.assertRaises(RuntimeError):
            fp.cached_odds({}, 'basketball_nba', '/scores', {}, Fetch(), '2026-11-30')


class EveryGameChecked(unittest.TestCase):
    def test_all_games_get_team_total_requests(self):
        saved = (tp.odds, tp.team_index)
        try:
            events = [dict(id='e%d' % i, home_team='Home %d' % i, away_team='Away %d' % i,
                           commence_time=(tp.NOW + timedelta(hours=1 + i)).strftime('%Y-%m-%dT%H:%M:%SZ'), bookmakers=[])
                      for i in range(6)]
            paths = []
            def fake(sport, path, **p):
                paths.append(path)
                return events if path == '/odds' else {'bookmakers': []}
            tp.odds, tp.team_index = fake, (lambda route: {})
            result = tp.build_league('NCAAF', tp.SPORTS['NCAAF'])
            self.assertEqual(len(result['games']), 6)
            self.assertEqual(len([x for x in paths if x.endswith('/odds') and x != '/odds']), 6)
            self.assertTrue(all(g['team_odds_status'].startswith('Checked') for g in result['games']))
        finally:
            tp.odds, tp.team_index = saved


if __name__ == '__main__':
    unittest.main()
