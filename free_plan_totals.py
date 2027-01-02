"""Daily, cached game-total, spread and team-total odds for the free plan."""
import copy
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
import totals_pipeline as totals
import ncaab_shadow
import spreads_model

STATE = Path('data/free-plan-totals.json')
OUT = Path('docs/totals.json')
RESERVE = 25
TEAM_RESERVE = 50
STALE_HOURS = {'basketball_nba': 6}
NY_BOOKS = 'draftkings,fanduel,betmgm,betrivers,espnbet'
NOTE = ('FREE PLAN: game-total and spread odds fetched at most once per league per UTC day (NBA: re-fetched when the cached pull is over 6 hours old, so late-posting games appear). '
        'Team-total odds are fetched at most once per game per UTC day once lines exist (about 1 credit per game); games with no posted lines are re-checked on each refresh at no credit cost. Requests pause at a 50-credit floor; unposted lines are unavailable, not inferred. '
        'NBA/NFL player-prop automatic refreshes are paused; manual runs still spend credits. '
        'Projections use 3-source consensus (PropFinder, SportsLine, DRatings) where available. '
        'Spread projection = consensus away score minus consensus home score (home line; negative means home favored). '
        'NBA and NCAAB: all games in the next 24 hours. NFL and NCAAF: all games in the next 7 days. Decimal odds. '
        'Odds come only from New York-licensed books (DraftKings, FanDuel, BetMGM, BetRivers, theScore Bet). '
        'Cached odds retain sportsbook timestamps and may be stale. '
        'A 25-credit reserve pauses further game-total requests after a low balance is reported.')

def load(path, default):
    if not path.exists():
        return default
    return json.loads(path.read_text())

def write(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix('.tmp')
    temp.write_text(json.dumps(value, allow_nan=False))
    temp.replace(path)

def has_team_lines(data):
    return any(m.get('key') == 'team_totals' for b in data.get('bookmakers', []) for m in b.get('markets', []))

def refetch_due(entry, sport):
    hours = STALE_HOURS.get(sport)
    if not hours:
        return False
    stamp = entry.get('attempt_at')
    if not stamp:
        return True
    try:
        last = datetime.fromisoformat(stamp)
    except ValueError:
        return True
    return datetime.now(timezone.utc) - last > timedelta(hours=hours)

def cached_team_totals(state, sport, path, params, fetch, today):
    event_id = path.split('/')[2]
    cache = state.setdefault('team_totals', {})
    entry = cache.get(event_id)
    if entry and entry.get('day') == today:
        if 'data' in entry:
            return copy.deepcopy(entry['data'])
        raise RuntimeError(entry.get('error', 'Team-total request failed earlier today'))
    if state.get('balance_day') == today and state.get('remaining', TEAM_RESERVE+1) <= TEAM_RESERVE:
        raise RuntimeError('Team-total odds paused at the 50-credit floor')
    entry = {'day': today}
    cache[event_id] = entry
    try:
        data, remaining = fetch(sport, path, params)
        if not isinstance(data, dict):
            raise RuntimeError('Unexpected team-total response')
        if has_team_lines(data):
            entry['data'] = data
        else:
            cache.pop(event_id, None)
        if remaining is not None:
            state.update(remaining=remaining, balance_day=today)
        return copy.deepcopy(data)
    except Exception as exc:
        entry['error'] = str(exc) if isinstance(exc, RuntimeError) else type(exc).__name__
        raise RuntimeError(entry['error']) from None

def cached_odds(state, sport, path, params, fetch, today):
    market = params.get('markets')
    if market == 'team_totals':
        return cached_team_totals(state, sport, path, params, fetch, today)
    if path != '/odds' or market not in ('totals', 'spreads'):
        raise RuntimeError('Free-plan mode allows only game-total, spread and team-total odds')
    entries = state.setdefault('leagues', {})
    slot = sport if market == 'totals' else sport + '|spreads'
    entry = entries.setdefault(slot, {})
    if entry.get('attempt_day') == today and not refetch_due(entry, sport):
        if entry.get('data_day') == today:
            return copy.deepcopy(entry['data'])
        raise RuntimeError('Already attempted today; cached data retained. '+entry.get('error',''))
    if state.get('balance_day') == today and state.get('remaining', RESERVE+1) <= RESERVE:
        raise RuntimeError('Free-plan odds paused at the 25-credit reserve')
    entry['attempt_day'] = today
    entry['attempt_at'] = datetime.now(timezone.utc).isoformat()
    try:
        data, remaining = fetch(sport, path, params)
        if not isinstance(data, list):
            raise RuntimeError('Unexpected game-odds response')
        entry.update(data=data, data_day=today)
        entry.pop('error', None)
        if remaining is not None:
            state.update(remaining=remaining, balance_day=today)
        return copy.deepcopy(data)
    except Exception as exc:
        entry['error'] = str(exc) if isinstance(exc, RuntimeError) else type(exc).__name__
        raise RuntimeError(entry['error']) from None

def fetch(sport, path, params):
    import os
    r = totals.requests.get('https://api.the-odds-api.com/v4/sports/'+sport+path,
        params=dict(apiKey=os.environ['ODDS_API_KEY'], bookmakers=NY_BOOKS, oddsFormat='decimal', **params), timeout=30)
    if not r.ok:
        raise RuntimeError('Odds provider HTTP '+str(r.status_code))
    balance = r.headers.get('x-requests-remaining')
    return r.json(), float(balance) if balance is not None else None

def main():
    state = load(STATE, {})
    previous = {x['league']: x for x in load(OUT, {'leagues':[]}).get('leagues',[])}
    now = datetime.now(timezone.utc)
    today = now.date().isoformat()
    state['team_totals'] = {k: v for k, v in state.get('team_totals', {}).items() if v.get('day') == today}
    totals.NOW = now
    totals.CACHE.clear()
    totals.odds = lambda sport,path,**params: cached_odds(state,sport,path,params,fetch,today)
    original_index = totals.team_index
    def safe_index(route):
        try:
            return original_index(route)
        except Exception as exc:
            print('ESPN team index unavailable:', route, type(exc).__name__)
            return {}
    totals.team_index = safe_index
    original_build = totals.build_league
    def build_with_shadow(label, config):
        result = original_build(label, config)
        if label in ('NCAAB', 'NBA', 'NFL', 'NCAAF'):
            ncaab_shadow.add_shadow(result, config[1], totals, state, now)
            try:
                spreads_model.add_spreads(result, config[0], totals)
            except Exception as exc:
                print('Spread model skipped:', label, type(exc).__name__)
        return result
    totals.build_league = build_with_shadow
    leagues = []
    for label, config in totals.SPORTS.items():
        try:
            result = totals.build_league(label, config)
        except Exception as exc:
            result = copy.deepcopy(previous.get(label, dict(league=label,games=[],available_games=None)))
            result['errors'] = ['Refresh unavailable; prior unstarted games retained: '+str(exc)]
            result['games'] = [g for g in result.get('games',[]) if datetime.fromisoformat(g['start'].replace('Z','+00:00'))>now]
            for g in result['games']:
                g['home_quotes'],g['away_quotes'] = [],[]
                g['spread_quotes'] = []
                g['team_odds_status'] = 'Refresh unavailable; team lines cleared and projections may be stale'
            result['available_games'] = len(result['games'])
        leagues.append(result)
        write(STATE,state)
    write(OUT,dict(updated=now.isoformat(),note=NOTE,leagues=leagues))

if __name__ == '__main__':
    main()
