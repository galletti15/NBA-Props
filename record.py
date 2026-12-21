"""OVER-pick record tracker. NBA only for now. Run: python record.py [--backfill]"""
import sys, json, subprocess
from pathlib import Path
import pandas as pd
from espn_data import update_history, norm
from pipeline import NAME_ALIASES

LOG = Path('data/pick_log.csv')
OUT = Path('docs/record.json')
SINCE = '2026-12-10T00:00:00Z'
COLS = ['sport', 'date', 'player', 'team', 'opp', 'market', 'line', 'proj', 'edge', 'tip', 'actual', 'result']
PARTS = {'PRA': ('PTS', 'REB', 'AST'), 'PR': ('PTS', 'REB'), 'PA': ('PTS', 'AST'), 'RA': ('REB', 'AST'), 'ST+BK': ('STL', 'BLK')}

def utc(x):
    t = pd.Timestamp(x)
    return t.tz_localize('UTC') if t.tzinfo is None else t.tz_convert('UTC')

def key(r):
    return (r['sport'], r['player'], r['market'], r['tip'])

def load_log():
    if not LOG.exists():
        return {}
    df = pd.read_csv(LOG).astype(object)
    df = df.where(df.notna(), None)
    return {key(r): r for r in df.to_dict('records')}

def add_picks(rows, payload, as_of, sport='NBA'):
    for r in payload.get('props', []):
        if r.get('pick') != 'OVER' or not r.get('tip'):
            continue
        if r.get('proj_source', 'consensus') != 'consensus':
            continue
        tip = utc(r['tip'])
        if as_of >= tip:
            continue
        row = dict(sport=sport, date=tip.tz_convert('America/New_York').strftime('%Y-%m-%d'), player=r['player'],
                   team=r['team'], opp=r['opp'], market=r['market'], line=r['line'], proj=r['proj'], edge=r['edge'],
                   tip=tip.isoformat(), actual=None, result=None)
        old = rows.get(key(row))
        if old and old.get('result'):
            continue
        rows[key(row)] = row

def backfill(rows):
    out = subprocess.check_output(['git', 'log', '--reverse', '--since=' + SINCE, '--format=%H %cI', '--', 'docs/data.json'], text=True)
    n = 0
    for line in out.splitlines():
        sha, ts = line.split()
        try:
            payload = json.loads(subprocess.check_output(['git', 'show', sha + ':docs/data.json']))
        except Exception:
            continue
        add_picks(rows, payload, utc(ts))
        n += 1
    print('snapshots read', n)

def grade(rows, hist, now):
    inv = {v: k for k, v in NAME_ALIASES.items()}
    for r in rows.values():
        if r.get('result'):
            continue
        tip = utc(r['tip'])
        if now < tip + pd.Timedelta(hours=4):
            continue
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
        actual = float(sum(row[c] for c in PARTS.get(r['market'], (r['market'],))))
        r['actual'] = actual
        line = float(r['line'])
        r['result'] = 'W' if actual > line else ('L' if actual < line else 'P')

def save(rows, now):
    items = sorted(rows.values(), key=lambda r: (r['tip'], r['player'], r['market']))
    LOG.parent.mkdir(exist_ok=True)
    pd.DataFrame(items, columns=COLS).to_csv(LOG, index=False)
    clean = [{c: (None if pd.isna(r[c]) else r[c]) for c in COLS} for r in items]
    OUT.write_text(json.dumps(dict(updated=now.isoformat(), since=SINCE[:10], picks=clean), allow_nan=False))
    graded = sum(1 for r in items if r['result'] in ('W', 'L', 'P'))
    print('picks', len(items), 'graded', graded)

def main():
    now = pd.Timestamp.now(tz='UTC')
    rows = load_log()
    if '--backfill' in sys.argv:
        backfill(rows)
    p = Path('docs/data.json')
    if p.exists():
        add_picks(rows, json.loads(p.read_text()), now)
    hist = update_history()
    grade(rows, hist, now)
    save(rows, now)

if __name__ == '__main__':
    main()
