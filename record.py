"""Record tracker: NBA/NFL/NHL props plus NBA/NFL/NCAAB totals (Overs & Unders) and NBA/NFL/NCAAF/NCAAB spreads (favorite / underdog). Run: python record.py [--backfill]"""
import sys, json, re, statistics, subprocess, unicodedata
from pathlib import Path
import pandas as pd
import requests
from espn_data import update_history, norm
from pipeline import NAME_ALIASES
import ncaab_shadow

LOG = Path('data/pick_log.csv')
OUT = Path('docs/record.json')
SOURCES = {'NBA': ('docs/data.json', '2026-12-10T00:00:00Z'), 'NFL': ('docs/nfl.json', '2026-12-09T23:57:00Z'), 'NHL': ('docs/nhl.json', '2026-12-21T00:00:00Z')}
TOTALS_PATH = 'docs/totals.json'
TOTALS_START = {'NBA': '2026-12-11T10:20:00Z', 'NFL': '2026-12-11T10:25:00Z', 'NCAAB': '2026-12-09T17:25:00Z'}
SPREADS_START = {'NBA': '2027-01-01T00:00:00Z', 'NFL': '2027-01-01T00:00:00Z', 'NCAAF': '2027-01-01T00:00:00Z', 'NCAAB': '2027-01-01T00:00:00Z'}
ROUTES = {'NBA': 'basketball/nba', 'NFL': 'football/nfl', 'NCAAB': 'basketball/mens-college-basketball', 'NCAAF': 'football/college-football', 'NHL': 'hockey/nhl'}
TOT = ('GAME TOTAL', 'TEAM TOTAL', 'SPREAD')
BOOKS = ['betmgm', 'fanduel', 'draftkings', 'caesars', 'williamhill', 'novig', 'thescore', 'espnbet', 'fanatics']
COLS = ['sport', 'date', 'player', 'team', 'opp', 'market', 'pick', 'line', 'proj', 'edge', 'tip', 'actual', 'result']
PARTS = {'PRA': ('PTS', 'REB', 'AST'), 'PR': ('PTS', 'REB'), 'PA': ('PTS', 'AST'), 'RA': ('REB', 'AST'), 'ST+BK': ('STL', 'BLK')}
NFL_COLS = {'PASS YDS': 'passing_yards', 'PASS ATT': 'attempts', 'PASS CMP': 'completions', 'PASS TD': 'passing_tds', 'INT': 'passing_interceptions', 'RUSH YDS': 'rushing_yards', 'RUSH ATT': 'carries', 'REC YDS': 'receiving_yards', 'REC': 'receptions'}

def utc(x):
    t = pd.Timestamp(x)
    return t.tz_localize('UTC') if t.tzinfo is None else t.tz_convert('UTC')

def key(r):
    return (r['sport'], r['player'], r['market'], r.get('pick', 'OVER'), r['tip'])

def nname(s):
    s = unicodedata.normalize('NFKD', str(s)).encode('ascii', 'ignore').decode().lower()
    return re.sub(r'[^a-z]', '', re.sub(r'\b(jr|sr|ii|iii|iv)\b', '', s))

def tcode(t):
    t = str(t).upper()
    return {'JAC': 'JAX', 'LA': 'LAR', 'WSH': 'WAS'}.get(t, t)

def load_log():
    if not LOG.exists():
        return {}
    df = pd.read_csv(LOG).astype(object)
    if 'pick' not in df.columns:
        df['pick'] = 'OVER'
    df = df.where(df.notna(), None)
    return {key(r): r for r in df.to_dict('records')}

def add_picks(rows, payload, as_of, sport):
    for r in payload.get('props', []):
        tip_raw = r.get('tip') or r.get('start')
        if r.get('pick') not in ('OVER', 'UNDER') or not tip_raw:
            continue
        if sport == 'NBA' and r.get('proj_source', 'consensus') != 'consensus':
            continue
        if sport in ('NFL', 'NHL') and 'onsensus' not in str(r.get('status', '')):
            continue
        tip = utc(tip_raw)
        if as_of >= tip:
            continue
        edge = abs(r['edge']) if r.get('edge') is not None else None
        row = dict(sport=sport, date=tip.tz_convert('America/New_York').strftime('%Y-%m-%d'), player=r['player'],
                   team=r['team'], opp=r['opp'], market=r['market'], pick=r['pick'], line=r['line'], proj=r['proj'], edge=edge,
                   tip=tip.isoformat(), actual=None, result=None)
        old = rows.get(key(row))
        if old and old.get('result'):
            continue
        rows[key(row)] = row

def allowed(book):
    b = re.sub(r'[^a-z0-9]', '', str(book or '').lower())
    return any(a in b for a in BOOKS)

def line_of(quotes):
    ls = [float(q['line']) for q in (quotes or []) if allowed(q.get('book')) and q.get('line') is not None]
    return float(statistics.median(ls)) if ls else None

def add_totals(rows, payload, as_of):
    for lg in payload.get('leagues', []):
        label = lg.get('league')
        if label not in TOTALS_START or as_of < utc(TOTALS_START[label]):
            continue
        for g in lg.get('games', []):
            p = g.get('projection')
            if not p or not str(g.get('model_status', '')).startswith('Consensus') or not g.get('start'):
                continue
            tip = utc(g['start'])
            if as_of >= tip:
                continue
            home, away = g['home'], g['away']
            items = [('GAME TOTAL', away + ' at ' + home, home, away, line_of(g.get('game_quotes')), p.get('total'))]
            if p.get('home') is not None and p.get('away') is not None and abs(p['home'] - p['away']) > 1e-9:
                items.append(('TEAM TOTAL', home, home, away, line_of(g.get('home_quotes')), p.get('home')))
                items.append(('TEAM TOTAL', away, away, home, line_of(g.get('away_quotes')), p.get('away')))
            for market, name, team, opp, line, proj in items:
                if line is None or proj is None or abs(proj - line) < 1e-9:
                    continue
                side = 'OVER' if proj > line else 'UNDER'
                row = dict(sport=label, date=tip.tz_convert('America/New_York').strftime('%Y-%m-%d'), player=name,
                           team=team, opp=opp, market=market, pick=side, line=line, proj=proj, edge=None,
                           tip=tip.isoformat(), actual=None, result=None)
                old = rows.get(key(row))
                if old and old.get('result'):
                    continue
                rows[key(row)] = row

def add_spreads(rows, payload, as_of):
    for lg in payload.get('leagues', []):
        label = lg.get('league')
        if label not in SPREADS_START or as_of < utc(SPREADS_START[label]):
            continue
        for g in lg.get('games', []):
            sp = g.get('spread_projection')
            if not sp or sp.get('home_line') is None or not g.get('start'):
                continue
            if not str(g.get('model_status', '')).startswith('Consensus'):
                continue
            tip = utc(g['start'])
            if as_of >= tip:
                continue
            line = line_of(g.get('spread_quotes'))
            proj = float(sp['home_line'])
            if line is None or abs(proj - line) < 1e-9:
                continue
            fav_home = line <= 0
            diff = (line - proj) if fav_home else (proj - line)
            side = 'FAV' if diff > 0 else 'DOG'
            home, away = g['home'], g['away']
            row = dict(sport=label, date=tip.tz_convert('America/New_York').strftime('%Y-%m-%d'), player=away + ' at ' + home,
                       team=home, opp=away, market='SPREAD', pick=side, line=line, proj=proj, edge=None,
                       tip=tip.isoformat(), actual=None, result=None)
            old = rows.get(key(row))
            if old and old.get('result'):
                continue
            rows[key(row)] = row

def backfill(rows, sport, path, since):
    out = subprocess.check_output(['git', 'log', '--reverse', '--since=' + since, '--format=%H %cI', '--', path], text=True)
    n = 0
    for line in out.splitlines():
        sha, ts = line.split()
        try:
            payload = json.loads(subprocess.check_output(['git', 'show', sha + ':' + path]))
        except Exception:
            continue
        if sport == 'TOTALS':
            add_totals(rows, payload, utc(ts))
            add_spreads(rows, payload, utc(ts))
        else:
            add_picks(rows, payload, utc(ts), sport)
        n += 1
    print(sport, 'snapshots read', n)

def finish(r, actual):
    r['actual'] = actual
    line = float(r['line'])
    side = r.get('pick', 'OVER')
    if side == 'UNDER':
        r['result'] = 'W' if actual < line else ('L' if actual > line else 'P')
    else:
        r['result'] = 'W' if actual > line else ('L' if actual < line else 'P')

def finish_spread(r, margin):
    r['actual'] = margin
    line = float(r['line'])
    cover = margin + line
    if cover == 0:
        r['result'] = 'P'
        return
    home_covers = cover > 0
    pick = r.get('pick')
    if pick in ('FAV', 'DOG'):
        fav_covers = home_covers == (line <= 0)
        wins = fav_covers if pick == 'FAV' else not fav_covers
    else:
        wins = home_covers if pick == 'HOME' else not home_covers
    r['result'] = 'W' if wins else 'L'

def due(rows, sport, now, totals=False):
    return [r for r in rows.values() if r['sport'] == sport and (r['market'] in TOT) == totals
            and not r.get('result') and now >= utc(r['tip']) + pd.Timedelta(hours=4)]

def grade_nba(rows, now):
    todo = due(rows, 'NBA', now)
    hist = update_history()
    if not todo:
        return
    inv = {v: k for k, v in NAME_ALIASES.items()}
    for r in todo:
        tip = utc(r['tip'])
        k = norm(r['player'])
        keys = {k, NAME_ALIASES.get(k), inv.get(k)} - {None}
        day = pd.Timestamp(tip.date())
        g = hist[(hist.TEAM_ABBREVIATION == r['team']) & (hist.OPP == r['opp'])].copy()
        g['d'] = (g.GAME_DATE - day).abs()
        g = g[g.d <= pd.Timedelta(days=1)]
        if g.empty:
            continue
        p = g[g.KEY.isin(keys)].sort_values('d')
        if p.empty:
            r['result'] = 'VOID'
            continue
        row = p.iloc[0]
        finish(r, float(sum(row[c] for c in PARTS.get(r['market'], (r['market'],)))))

def grade_nfl(rows, now):
    todo = due(rows, 'NFL', now)
    if not todo:
        return
    try:
        import nflreadpy as nfl
    except ImportError:
        print('nflreadpy not installed; NFL grading skipped')
        return
    season = now.year if now.month >= 8 else now.year - 1
    st = nfl.load_player_stats([season]).to_pandas()
    if 'recent_team' not in st.columns and 'team' in st.columns:
        st = st.rename(columns={'team': 'recent_team'})
    st['tc'] = st.recent_team.map(tcode)
    st['mn'] = st.player_display_name.map(nname)
    sc = nfl.load_schedules([season]).to_pandas()
    sc['gd'] = pd.to_datetime(sc.gameday)
    sc['h'] = sc.home_team.map(tcode)
    sc['a'] = sc.away_team.map(tcode)
    for r in todo:
        team = tcode(r['team'])
        day = pd.Timestamp(utc(r['tip']).date())
        g = sc[((sc.h == team) | (sc.a == team)) & ((sc.gd - day).abs() <= pd.Timedelta(days=1))]
        col = NFL_COLS.get(r['market'])
        if g.empty or col is None or col not in st.columns:
            continue
        wk = g.iloc[0]['week']
        tw = st[(st.week == wk) & (st.tc == team)]
        if tw.empty:
            continue
        p = tw[tw.mn == nname(r['player'])]
        if p.empty:
            r['result'] = 'VOID'
            continue
        v = p.iloc[0][col]
        finish(r, 0.0 if pd.isna(v) else float(v))

def tkey(s):
    s = unicodedata.normalize('NFKD', str(s)).encode('ascii', 'ignore').decode().lower()
    s = re.sub(r'[^a-z0-9]', '', s)
    return {'laclippers': 'losangelesclippers'}.get(s, s)

def scoreboard(sport, d):
    params = {'dates': d, 'limit': 400}
    if sport == 'NCAAB':
        params['groups'] = 50
    elif sport == 'NCAAF':
        params['groups'] = 80
    try:
        j = requests.get('https://site.api.espn.com/apis/site/v2/sports/' + ROUTES[sport] + '/scoreboard', params=params, timeout=25).json()
    except Exception:
        return []
    out = []
    for ev in j.get('events', []):
        comp = (ev.get('competitions') or [{}])[0]
        if not comp.get('status', ev.get('status', {})).get('type', {}).get('completed'):
            continue
        h = a = None
        for c in comp.get('competitors', []):
            item = (c.get('team', {}).get('displayName', ''), float(c.get('score') or 0))
            if c.get('homeAway') == 'home':
                h = item
            else:
                a = item
        if h and a:
            out.append(dict(home=h[0], hs=h[1], away=a[0], aws=a[1], id=ev.get('id')))
    return out

def find_event(evs, sport, home, away):
    for e in evs:
        if tkey(e['home']) == tkey(home) and tkey(e['away']) == tkey(away):
            return e
    if sport in ('NCAAB', 'NCAAF'):
        c = [e for e in evs if ncaab_shadow.match_single_team(home, e['home']) and ncaab_shadow.match_single_team(away, e['away'])]
        if len(c) == 1:
            return c[0]
    return None

def grade_totals(rows, now):
    cache = {}
    for sport in ROUTES:
        for r in due(rows, sport, now, totals=True):
            tip = utc(r['tip']).tz_convert('America/New_York')
            evs = []
            for off in (0, 1, -1):
                d = (tip + pd.Timedelta(days=off)).strftime('%Y%m%d')
                if (sport, d) not in cache:
                    cache[(sport, d)] = scoreboard(sport, d)
                evs += cache[(sport, d)]
            if r['market'] == 'SPREAD':
                e = find_event(evs, sport, r['team'], r['opp'])
                if e:
                    finish_spread(r, e['hs'] - e['aws'])
                continue
            if r['market'] == 'GAME TOTAL':
                e = find_event(evs, sport, r['team'], r['opp'])
                if e:
                    finish(r, e['hs'] + e['aws'])
                continue
            e = find_event(evs, sport, r['team'], r['opp'])
            if e:
                finish(r, e['hs'])
                continue
            e = find_event(evs, sport, r['opp'], r['team'])
            if e:
                finish(r, e['aws'])

def num(v):
    try:
        return float(str(v).split('/')[0])
    except (TypeError, ValueError):
        return None

def nhl_box(event_id):
    try:
        j = requests.get('https://site.api.espn.com/apis/site/v2/sports/hockey/nhl/summary', params={'event': event_id}, timeout=25).json()
    except Exception:
        return {}
    out = {}
    for t in j.get('boxscore', {}).get('players', []):
        for grp in t.get('statistics', []):
            labels = grp.get('labels') or []
            for a in grp.get('athletes', []):
                nm = nname(a.get('athlete', {}).get('displayName', ''))
                if nm:
                    out.setdefault(nm, {}).update(dict(zip(labels, a.get('stats', []))))
    return out

def grade_nhl(rows, now):
    todo = due(rows, 'NHL', now)
    if not todo:
        return
    boards, boxes = {}, {}
    for r in todo:
        parts = str(r['opp']).split(' at ')
        if len(parts) != 2:
            continue
        away, home = parts
        tip = utc(r['tip']).tz_convert('America/New_York')
        evs = []
        for off in (0, 1, -1):
            d = (tip + pd.Timedelta(days=off)).strftime('%Y%m%d')
            if d not in boards:
                boards[d] = scoreboard('NHL', d)
            evs += boards[d]
        e = find_event(evs, 'NHL', home, away)
        if not e or not e.get('id'):
            continue
        if e['id'] not in boxes:
            boxes[e['id']] = nhl_box(e['id'])
        box = boxes[e['id']]
        if not box:
            continue
        p = box.get(nname(r['player']))
        if p is None:
            r['result'] = 'VOID'
            continue
        if r['market'] == 'SOG':
            v = num(p.get('S', p.get('SOG')))
            if v is None:
                continue
            finish(r, v)
        elif r['market'] == 'SAVES':
            sa, sv = num(p.get('SA')), num(p.get('SV'))
            if sv is None:
                continue
            if not sa:
                r['result'] = 'VOID'
                continue
            finish(r, sv)

def save(rows, now):
    items = sorted(rows.values(), key=lambda r: (r['tip'], r['player'], r['market'], r.get('pick', 'OVER')))
    LOG.parent.mkdir(exist_ok=True)
    pd.DataFrame(items, columns=COLS).to_csv(LOG, index=False)
    clean = [{c: (None if pd.isna(r[c]) else r[c]) for c in COLS} for r in items]
    since = ', '.join(s + ' ' + v[1][:10] for s, v in SOURCES.items()) + ', Totals ' + ', '.join(k + ' ' + v[:10] for k, v in TOTALS_START.items()) + ', Spreads ' + ', '.join(k + ' ' + v[:10] for k, v in SPREADS_START.items())
    OUT.write_text(json.dumps(dict(updated=now.isoformat(), since=since, picks=clean), allow_nan=False))
    graded = sum(1 for r in items if r['result'] in ('W', 'L', 'P'))
    print('picks', len(items), 'graded', graded)

def main():
    now = pd.Timestamp.now(tz='UTC')
    rows = load_log()
    for sport, (path, since) in SOURCES.items():
        if '--backfill' in sys.argv:
            backfill(rows, sport, path, since)
        p = Path(path)
        if p.exists():
            add_picks(rows, json.loads(p.read_text()), now, sport)
    if '--backfill' in sys.argv:
        backfill(rows, 'TOTALS', TOTALS_PATH, min(TOTALS_START.values()))
    tp = Path(TOTALS_PATH)
    if tp.exists():
        payload = json.loads(tp.read_text())
        add_totals(rows, payload, now)
        add_spreads(rows, payload, now)
    grade_nba(rows, now)
    grade_nfl(rows, now)
    grade_nhl(rows, now)
    grade_totals(rows, now)
    save(rows, now)

if __name__ == '__main__':
    main()
