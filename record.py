"""OVER-pick record tracker (NBA, NFL). Run: python record.py [--backfill]"""
import sys, json, re, subprocess, unicodedata
from pathlib import Path
import pandas as pd
from espn_data import update_history, norm
from pipeline import NAME_ALIASES

LOG = Path('data/pick_log.csv')
OUT = Path('docs/record.json')
SOURCES = {'NBA': ('docs/data.json', '2026-12-10T00:00:00Z'), 'NFL': ('docs/nfl.json', '2026-12-09T23:57:00Z')}
COLS = ['sport', 'date', 'player', 'team', 'opp', 'market', 'line', 'proj', 'edge', 'tip', 'actual', 'result']
PARTS = {'PRA': ('PTS', 'REB', 'AST'), 'PR': ('PTS', 'REB'), 'PA': ('PTS', 'AST'), 'RA': ('REB', 'AST'), 'ST+BK': ('STL', 'BLK')}
NFL_COLS = {'PASS YDS': 'passing_yards', 'PASS ATT': 'attempts', 'PASS CMP': 'completions', 'PASS TD': 'passing_tds', 'INT': 'passing_interceptions', 'RUSH YDS': 'rushing_yards', 'RUSH ATT': 'carries', 'REC YDS': 'receiving_yards', 'REC': 'receptions'}

def utc(x):
    t = pd.Timestamp(x)
    return t.tz_localize('UTC') if t.tzinfo is None else t.tz_convert('UTC')

def key(r):
    return (r['sport'], r['player'], r['market'], r['tip'])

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
    df = df.where(df.notna(), None)
    return {key(r): r for r in df.to_dict('records')}

def add_picks(rows, payload, as_of, sport):
    for r in payload.get('props', []):
        tip_raw = r.get('tip') or r.get('start')
        if r.get('pick') != 'OVER' or not tip_raw:
            continue
        if sport == 'NBA' and r.get('proj_source', 'consensus') != 'consensus':
            continue
        if sport == 'NFL' and 'onsensus' not in str(r.get('status', '')):
            continue
        tip = utc(tip_raw)
        if as_of >= tip:
            continue
        row = dict(sport=sport, date=tip.tz_convert('America/New_York').strftime('%Y-%m-%d'), player=r['player'],
                   team=r['team'], opp=r['opp'], market=r['market'], line=r['line'], proj=r['proj'], edge=r['edge'],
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
        add_picks(rows, payload, utc(ts), sport)
        n += 1
    print(sport, 'snapshots read', n)

def grade_nba(rows, now):
    todo = [r for r in rows.values() if r['sport'] == 'NBA' and not r.get('result') and now >= utc(r['tip']) + pd.Timedelta(hours=4)]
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

def finish(r, actual):
    r['actual'] = actual
    line = float(r['line'])
    r['result'] = 'W' if actual > line else ('L' if actual < line else 'P')

def grade_nfl(rows, now):
    todo = [r for r in rows.values() if r['sport'] == 'NFL' and not r.get('result') and now >= utc(r['tip']) + pd.Timedelta(hours=4)]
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

def save(rows, now):
    items = sorted(rows.values(), key=lambda r: (r['tip'], r['player'], r['market']))
    LOG.parent.mkdir(exist_ok=True)
    pd.DataFrame(items, columns=COLS).to_csv(LOG, index=False)
    clean = [{c: (None if pd.isna(r[c]) else r[c]) for c in COLS} for r in items]
    since = ', '.join(s + ' ' + v[1][:10] for s, v in SOURCES.items())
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
    grade_nba(rows, now)
    grade_nfl(rows, now)
    save(rows, now)

if __name__ == '__main__':
    main()
