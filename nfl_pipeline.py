"""NFL props: 4-site consensus (RotoWire/FantasyPros/SportsLine/Dimers) projection, historical spread. Rush attempts and touchdowns use RotoWire and FantasyPros only. Pass completions use FantasyPros and Dimers; interceptions use FantasyPros and RotoWire. American odds, one line per player and market: the qualifying line (pick price -125 or better) with the largest edge. Props without a consensus projection or a qualifying line are never shown. No injury, weather or matchup adjustments."""
import csv, json, os, re, unicodedata
from datetime import datetime, timezone, timedelta
from pathlib import Path
import numpy as np
import requests
import nflreadpy as nfl
from scipy.stats import norm, poisson

MAX_JUICE = -125
NY_BOOKS = 'draftkings,fanduel,betmgm,williamhill_us,fanatics,betrivers,espnbet'
MARKETS = {
    'player_pass_yds': ('PASS YDS', 'passing_yards'),
    'player_pass_attempts': ('PASS ATT', 'attempts'),
    'player_pass_completions': ('PASS CMP', 'completions'),
    'player_pass_tds': ('PASS TD', 'passing_tds'),
    'player_pass_interceptions': ('INT', 'passing_interceptions'),
    'player_rush_yds': ('RUSH YDS', 'rushing_yards'),
    'player_rush_attempts': ('RUSH ATT', 'carries'),
    'player_reception_yds': ('REC YDS', 'receiving_yards'),
    'player_receptions': ('REC', 'receptions'),
}
CONSENSUS_COLS = {
    'player_pass_yds': 'pass_yds',
    'player_pass_tds': 'pass_td',
    'player_pass_completions': 'pass_cmp',
    'player_pass_interceptions': 'pass_int',
    'player_rush_yds': 'rush_yds',
    'player_rush_attempts': 'rush_att',
    'player_reception_yds': 'rec_yds',
    'player_receptions': 'rec',
}
TWO_SITE_MARKETS = {
    'player_pass_completions': 'FantasyPros, Dimers',
    'player_pass_interceptions': 'FantasyPros, RotoWire',
}
CONSENSUS_FILE = Path('data/nfl_consensus_today.csv')
BASE = 'https://api.the-odds-api.com/v4/sports/americanfootball_nfl'

def name(s):
    s = unicodedata.normalize('NFKD', str(s)).encode('ascii', 'ignore').decode().lower()
    return re.sub(r'[^a-z]', '', re.sub(r'\b(jr|sr|ii|iii|iv)\b', '', s))

def team_code(t):
    t = str(t).upper()
    return {'JAC': 'JAX', 'LA': 'LAR', 'WSH': 'WAS'}.get(t, t)

def imp(a):
    return 100/(a+100) if a > 0 else -a/(-a+100)

def pick_player(v, team):
    best = None
    for pid, p in v.groupby('player_id'):
        last = p.iloc[-1]
        key = (team is not None and team_code(last.recent_team) == team, int(last.season), int(last.week), len(p))
        if best is None or key > best[0]:
            best = (key, p)
    return best[1]

def load_consensus():
    if not CONSENSUS_FILE.exists():
        return {}
    out = {}
    with CONSENSUS_FILE.open() as f:
        for r in csv.DictReader(f):
            out[name(r['player'])] = r
    return out

def request(path, **params):
    r = requests.get(BASE + path, params={'apiKey': os.environ['ODDS_API_KEY'], **params}, timeout=45)
    r.raise_for_status()
    remaining = r.headers.get('x-requests-remaining')
    if remaining is not None and float(remaining) < 100:
        raise RuntimeError('Odds credits below NFL safety reserve (100); NBA may also consume credits.')
    return r.json()

def forecast(g, col, season):
    x = g[col].fillna(0).astype(float).to_numpy()
    w = np.where(g['season'].to_numpy() == season, 1.0, 0.45)
    w *= np.power(0.92, np.arange(len(x))[::-1])
    mu = float(np.average(x, weights=w))
    sd = max(float(np.sqrt(np.average((x-mu)**2, weights=w))), abs(mu)*0.25, 1.0)
    return mu, sd

def write_json(path, payload):
    target = Path(path)
    target.parent.mkdir(exist_ok=True)
    temp = target.with_suffix('.tmp')
    temp.write_text(json.dumps(payload, allow_nan=False))
    temp.replace(target)

def main():
    now = datetime.now(timezone.utc)
    consensus = load_consensus()
    events = request('/events')
    events = [e for e in events if now < datetime.fromisoformat(e['commence_time'].replace('Z','+00:00'))]
    rows = []
    skipped = 0
    skip_reasons = {}
    resolved_duplicates = {}
    odds_names = set()
    if events:
        season = now.year if now.month >= 8 else now.year-1
        g = nfl.load_player_stats([season-1, season]).to_pandas()
        if 'recent_team' not in g.columns and 'team' in g.columns:
            g = g.rename(columns={'team': 'recent_team'})
        required = {'season','week','player_id','player_display_name','recent_team'} | {v[1] for v in MARKETS.values()}
        if not required.issubset(g.columns):
            raise RuntimeError('Unexpected nflverse columns: '+str(sorted(required-set(g.columns))))
        if 'season_type' in g.columns:
            g = g[g.season_type == 'REG']
        g = g.sort_values(['season','week'])
        g['match_name'] = g.player_display_name.map(name)
        all_groups = {k:v for k,v in g.groupby('match_name')}
        groups = {k:v for k,v in all_groups.items() if v.player_id.nunique()==1}
        for event in events:
            data = request('/events/'+event['id']+'/odds', bookmakers=NY_BOOKS, markets=','.join(MARKETS), oddsFormat='american')
            pairs = {}
            for book in data.get('bookmakers',[]):
                for market in book.get('markets',[]):
                    for out in market.get('outcomes',[]):
                        if out.get('name') not in ('Over','Under') or out.get('point') is None:
                            continue
                        key = (out.get('description',''),market['key'],float(out['point']))
                        sides = pairs.setdefault(key,{}).setdefault(book['key'],{'title':book.get('title',book['key'])})
                        sides[out['name']] = float(out['price'])
            by_market = {}
            for (player, market, line), books in pairs.items():
                full = {k:v for k,v in books.items() if 'Over' in v and 'Under' in v}
                if full:
                    by_market.setdefault((player, market), []).append((line, full))
            for (player, market), opts in by_market.items():
                n = name(player)
                odds_names.add(n)
                crow = consensus.get(n)
                ccol = CONSENSUS_COLS.get(market)
                try:
                    has_consensus = bool(crow and ccol and crow.get(ccol) not in (None, '') and float(crow[ccol]) > 0)
                except ValueError:
                    has_consensus = False
                if not has_consensus:
                    skipped += 1
                    skip_reasons[player] = 'no consensus projection'
                    continue
                h = groups.get(n)
                if h is None and n in all_groups:
                    crow0 = consensus.get(n)
                    team0 = team_code(crow0['team']) if crow0 else None
                    h = pick_player(all_groups[n], team0)
                    resolved_duplicates[player] = str(h.iloc[-1].recent_team)
                if h is None:
                    skipped += 1
                    skip_reasons[player] = 'no nflverse history match'
                    continue
                if len(h) < 4:
                    skipped += 1
                    skip_reasons[player] = 'fewer than 4 games of history'
                    continue
                h = h.tail(20)
                label, col = MARKETS[market]
                mu, sd = forecast(h,col,season)
                cval = float(crow[ccol])
                mu = cval
                sd = max(sd, mu*0.25, 1.0)
                status = 'Consensus projection (RotoWire, FantasyPros, SportsLine, Dimers); injury status NOT connected'
                if market in TWO_SITE_MARKETS:
                    status = 'Consensus projection (2 sites: ' + TWO_SITE_MARKETS[market] + '); injury status NOT connected'
                cands = []
                for line, books in opts:
                    if 'YDS' in label:
                        po = float(norm.sf(line,loc=mu,scale=sd))
                        pu = 1-po
                    else:
                        po = float(poisson.sf(np.floor(line),mu))
                        pu = float(poisson.cdf(np.ceil(line)-1,mu))
                    if po+pu <= 0:
                        continue
                    po /= po+pu
                    fair = []
                    for b in books.values():
                        a,c = imp(b['Over']),imp(b['Under'])
                        fair.append(a/(a+c))
                    if not fair:
                        continue
                    mp = float(np.mean(fair))
                    edge = po-mp
                    pick = 'OVER' if edge>=0 else 'UNDER'
                    bo = max(books.values(), key=lambda b: b['Over'])
                    bu = max(books.values(), key=lambda b: b['Under'])
                    price = bo['Over'] if pick=='OVER' else bu['Under']
                    if price < MAX_JUICE:
                        continue
                    cands.append((abs(edge), line, po, mp, edge, pick, bo, bu))
                if not cands:
                    skipped += 1
                    skip_reasons[player] = 'no line with pick price at -125 or better'
                    continue
                _, line, po, mp, edge, pick, bo, bu = max(cands, key=lambda c: c[0])
                over = f"{int(round(bo['Over'])):+d} {bo['title']}"
                under = f"{int(round(bu['Under'])):+d} {bu['title']}"
                rows.append(dict(player=player,team=str(h.iloc[-1].recent_team),opp=event['away_team']+' at '+event['home_team'],market=label,line=line,proj=round(mu,1),p_over=po,mkt_p_over=mp,edge=edge,pick=pick,best_over=over,best_under=under,status=status,sample=len(h),start=event['commence_time']))
    rows.sort(key=lambda r:abs(r['edge']),reverse=True)
    teams = {team_code(x['team']) for x in rows}
    no_lines = sorted(r['player'] for k, r in consensus.items() if k not in odds_names and team_code(r.get('team')) in teams)
    diagnostics = dict(updated=now.isoformat(), skip_reasons=skip_reasons, resolved_duplicates=resolved_duplicates, consensus_players_without_lines=no_lines, odds_player_count=len(odds_names), players_with_props=sorted({r['player'] for r in rows}))
    payload = dict(updated=now.isoformat(),props=rows,message='Projections use a 4-site consensus (RotoWire, FantasyPros, SportsLine, Dimers) where available; rush attempts and touchdowns use RotoWire and FantasyPros only; pass completions use FantasyPros and Dimers; interceptions use FantasyPros and RotoWire. Pass attempts are not shown (only one site projects them). Spread comes from game history. Not backtested. No injury, weather or matchup adjustments. Probabilities are conditional on playing. American odds from New York-licensed books only. Only lines where the pick price is -125 or better are shown (one line per player and market, largest edge). Players or markets without a consensus projection or a qualifying line are not shown. All upcoming games with posted markets.',skipped=skipped)
    write_json('docs/nfl.json', payload)
    write_json('docs/nfl_diagnostics.json', diagnostics)

if __name__ == '__main__':
    main()
