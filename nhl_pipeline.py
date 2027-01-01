"""NHL props: shots on goal and goalie saves vs a manual consensus projection. SOG = mean of RotoWire, SportsLine and 5v5 Hockey (all three required). Saves = mean of RotoWire, SportsLine and a shots x save% model (RotoWire and SportsLine both required; the model is added when the NHL stats API loads). American odds, one line per player and market: the qualifying line (pick price -125 or better) with the largest edge. Props without a consensus projection or a qualifying line are never shown. Spread is an assumed negative-binomial dispersion (not fitted to game logs). No injury, lineup or matchup adjustments."""
import csv, json, os, re, unicodedata
from datetime import datetime, timezone
import unicodedata as _u
from pathlib import Path
import numpy as np
import requests
from scipy.stats import nbinom

BASE = 'https://api.the-odds-api.com/v4/sports/icehockey_nhl'
NY_BOOKS = 'draftkings,fanduel,betmgm,williamhill_us,fanatics,betrivers,espnbet'
MARKETS = {'player_shots_on_goal': ('SOG', 'sog', 0.12), 'player_total_saves': ('SAVES', 'saves', 0.03)}
CONSENSUS_FILE = Path('data/nhl_consensus_today.csv')
MIN_SOURCES = {'sog': 3, 'saves': 2}
MAX_JUICE = -125
TEAMS = {'Anaheim Ducks':'ANA','Boston Bruins':'BOS','Buffalo Sabres':'BUF','Calgary Flames':'CGY','Carolina Hurricanes':'CAR','Chicago Blackhawks':'CHI','Colorado Avalanche':'COL','Columbus Blue Jackets':'CBJ','Dallas Stars':'DAL','Detroit Red Wings':'DET','Edmonton Oilers':'EDM','Florida Panthers':'FLA','Los Angeles Kings':'LAK','Minnesota Wild':'MIN','Montreal Canadiens':'MTL','Nashville Predators':'NSH','New Jersey Devils':'NJD','New York Islanders':'NYI','New York Rangers':'NYR','Ottawa Senators':'OTT','Philadelphia Flyers':'PHI','Pittsburgh Penguins':'PIT','San Jose Sharks':'SJS','Seattle Kraken':'SEA','St. Louis Blues':'STL','Tampa Bay Lightning':'TBL','Toronto Maple Leafs':'TOR','Utah Mammoth':'UTA','Vancouver Canucks':'VAN','Vegas Golden Knights':'VGK','Washington Capitals':'WSH','Winnipeg Jets':'WPG'}

def name(s):
    s = unicodedata.normalize('NFKD', str(s)).encode('ascii', 'ignore').decode().lower()
    return re.sub(r'[^a-z]', '', re.sub(r'\b(jr|sr|ii|iii|iv)\b', '', s))

def team_of(full):
    f = unicodedata.normalize('NFKD', str(full)).encode('ascii', 'ignore').decode()
    return TEAMS.get(f)

def imp(a):
    return 100/(a+100) if a > 0 else -a/(-a+100)

def load_consensus():
    out = {}
    if not CONSENSUS_FILE.exists():
        return out
    with CONSENSUS_FILE.open() as f:
        for r in csv.DictReader(f):
            try:
                if int(r['n']) >= MIN_SOURCES[r['stat']] and float(r['proj']) > 0:
                    out[(name(r['player']), r['stat'])] = r
            except (KeyError, ValueError):
                continue
    return out

def request(path, **params):
    r = requests.get(BASE + path, params={'apiKey': os.environ['ODDS_API_KEY'], **params}, timeout=45)
    r.raise_for_status()
    remaining = r.headers.get('x-requests-remaining')
    if remaining is not None and float(remaining) < 100:
        raise RuntimeError('Odds credits below NHL safety reserve (100); NBA and NFL also consume credits.')
    return r.json()


STATS = 'https://api.nhle.com/stats/rest/en'
SHRINK_SHOTS = 600.0
MIN_GOALIE_GP = 10

def season_id(now):
    y = now.year if now.month >= 9 else now.year-1
    return f'{y}{y+1}'

def stats_get(path, now):
    r = requests.get(STATS+path, params={'limit': -1, 'cayenneExp': f'seasonId={season_id(now)} and gameTypeId=2'}, timeout=45)
    r.raise_for_status()
    return r.json().get('data', [])

def load_model(now):
    teams, goalies = {}, {}
    for t in stats_get('/team/summary', now):
        code = team_of(t.get('teamFullName'))
        if code and t.get('shotsForPerGame') and t.get('shotsAgainstPerGame'):
            teams[code] = (float(t['shotsForPerGame']), float(t['shotsAgainstPerGame']))
    rows = stats_get('/goalie/summary', now)
    tot_sv = sum(float(x.get('saves') or 0) for x in rows)
    tot_sa = sum(float(x.get('shotsAgainst') or 0) for x in rows)
    lg = tot_sv/tot_sa if tot_sa else 0.0
    for x in rows:
        sa, sv = float(x.get('shotsAgainst') or 0), float(x.get('saves') or 0)
        gp = float(x.get('gamesPlayed') or 0)
        goalies.setdefault(name(x.get('goalieFullName', '')), []).append((sv, sa, str(x.get('teamAbbrevs', '')), gp))
    if len(teams) < 28 or not 0.85 < lg < 0.95:
        raise RuntimeError('NHL stats API data failed sanity checks')
    return teams, goalies, lg

def model_saves(player, team, opp, model):
    teams, goalies, lg = model
    if team not in teams or opp not in teams or name(player) not in goalies:
        return None
    cands = [g for g in goalies[name(player)] if team in g[2].split(',')]
    if not cands:
        return None
    sv, sa, _, gp = cands[0]
    shots = (teams[opp][0] + teams[team][1]) / 2
    if gp >= MIN_GOALIE_GP and sa > 0:
        pct = sv / sa
    else:
        pct = (sv + SHRINK_SHOTS*lg) / (sa + SHRINK_SHOTS)
    return shots*pct

def probs(mu, disp, line):
    var = mu + disp*mu*mu
    r = mu*mu/(var-mu)
    p = r/(r+mu)
    po = float(nbinom.sf(np.floor(line), r, p))
    pu = float(nbinom.cdf(np.ceil(line)-1, r, p))
    return po, pu

def write_json(path, payload):
    target = Path(path)
    target.parent.mkdir(exist_ok=True)
    temp = target.with_suffix('.tmp')
    temp.write_text(json.dumps(payload, allow_nan=False))
    temp.replace(target)

def main():
    now = datetime.now(timezone.utc)
    consensus = load_consensus()
    try:
        model = load_model(now)
        model_error = None
    except Exception as exc:
        model, model_error = None, str(exc)
    teams = {r['team'] for r in consensus.values()}
    events = [e for e in request('/events') if now < datetime.fromisoformat(e['commence_time'].replace('Z', '+00:00'))]
    events = [e for e in events if (team_of(e['home_team']) in teams or team_of(e['away_team']) in teams or team_of(e['home_team']) is None)]
    rows, skipped, skip_reasons, odds_names = [], 0, {}, set()
    for event in events:
        data = request('/events/'+event['id']+'/odds', bookmakers=NY_BOOKS, markets=','.join(MARKETS), oddsFormat='american')
        pairs = {}
        for book in data.get('bookmakers', []):
            for market in book.get('markets', []):
                for out in market.get('outcomes', []):
                    if out.get('name') not in ('Over', 'Under') or out.get('point') is None:
                        continue
                    key = (out.get('description', ''), market['key'], float(out['point']))
                    sides = pairs.setdefault(key, {}).setdefault(book['key'], {'title': book.get('title', book['key'])})
                    sides[out['name']] = float(out['price'])
        by_market = {}
        for (player, market, line), books in pairs.items():
            full = {k: v for k, v in books.items() if 'Over' in v and 'Under' in v}
            if full:
                by_market.setdefault((player, market), []).append((line, full))
        for (player, market), opts in by_market.items():
            label, stat, disp = MARKETS[market]
            n = name(player)
            odds_names.add(n)
            crow = consensus.get((n, stat))
            if not crow:
                skipped += 1
                skip_reasons[player+' '+label] = 'no consensus projection'
                continue
            mu = float(crow['proj'])
            n_sites = int(crow['n'])
            if stat == 'saves' and model:
                opp_code = team_of(event['away_team']) if crow['team'] == team_of(event['home_team']) else team_of(event['home_team'])
                ms = model_saves(player, crow['team'], opp_code, model)
                if ms:
                    mu = (mu*n_sites + ms)/(n_sites+1)
                    n_sites += 1
            cands = []
            for line, books in opts:
                po, pu = probs(mu, disp, line)
                if po+pu <= 0:
                    continue
                po /= po+pu
                fair = []
                for b in books.values():
                    a, c = imp(b['Over']), imp(b['Under'])
                    fair.append(a/(a+c))
                mp = float(np.mean(fair))
                edge = po-mp
                pick = 'OVER' if edge >= 0 else 'UNDER'
                bo = max(books.values(), key=lambda b: b['Over'])
                bu = max(books.values(), key=lambda b: b['Under'])
                price = bo['Over'] if pick == 'OVER' else bu['Under']
                if price < MAX_JUICE:
                    continue
                cands.append((abs(edge), line, po, mp, edge, pick, bo, bu))
            if not cands:
                skipped += 1
                skip_reasons[player+' '+label] = 'no line with pick price at -125 or better'
                continue
            _, line, po, mp, edge, pick, bo, bu = max(cands, key=lambda c: c[0])
            sites = 'RotoWire, SportsLine, 5v5 Hockey' if stat == 'sog' else ('RotoWire, SportsLine, shots x save% model' if n_sites == 3 else 'RotoWire, SportsLine')
            rows.append(dict(player=player, team=crow['team'], opp=event['away_team']+' at '+event['home_team'], market=label, line=line, proj=round(mu, 2), p_over=po, mkt_p_over=mp, edge=edge, pick=pick, best_over=f"{int(round(bo['Over'])):+d} {bo['title']}", best_under=f"{int(round(bu['Under'])):+d} {bu['title']}", status='Consensus projection ('+sites+'); lineup and injury status NOT connected', sample=n_sites, start=event['commence_time']))
    rows.sort(key=lambda r: abs(r['edge']), reverse=True)
    no_lines = sorted(r['player'] for (k, st), r in consensus.items() if k not in odds_names)
    diagnostics = dict(updated=now.isoformat(), skip_reasons=skip_reasons, consensus_players_without_lines=no_lines, odds_player_count=len(odds_names), model_error=model_error, players_with_props=sorted({r['player'] for r in rows}))
    payload = dict(updated=now.isoformat(), props=rows, message='NHL shots on goal use a 3-site consensus (RotoWire, SportsLine, 5v5 Hockey); goalie saves use RotoWire, SportsLine and a shots-against x save-percentage model from NHL stats. Spread is an assumed negative-binomial dispersion, not fitted to game logs. Not backtested. No lineup, injury or matchup adjustments. Probabilities are conditional on playing. American odds from New York-licensed books only. Only lines where the pick price is -125 or better are shown (one line per player and market, largest edge). Players without a full consensus projection or a qualifying line are not shown.', skipped=skipped)
    write_json('docs/nhl.json', payload)
    write_json('docs/nhl_diagnostics.json', diagnostics)

if __name__ == '__main__':
    main()
