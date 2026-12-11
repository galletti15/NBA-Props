"""Projection from external consensus (PropFinder + SportsLine + DRatings) across sports."""
import json, re, unicodedata
from pathlib import Path

FILES = {
    'NCAAB': Path('data/ncaab_consensus_today.json'),
    'NBA': Path('data/nba_totals_consensus_today.json'),
    'NFL': Path('data/nfl_totals_consensus_week14.json'),
    'NCAAF': Path('data/ncaaf_totals_consensus_today.json')
}

NAME_ALIASES = {
    'ncaatstate': 'ncstate',
    'northcarolinastate': 'ncstate',
    'uncgreensboro': 'uncg',
    'tennesseestate': 'tnst',
    'westernillinois': 'wiu',
    'southcarolinastate': 'scst',
    'northernkentucky': 'nku',
    'northcarolinacentral': 'nccu',
    'coloradostate': 'colost',
    'kansasstate': 'kstate',
    'oregonstate': 'orst',
    'sandiegostate': 'sdst',
    'montanastate': 'monst',
    'northerniowa': 'niowa',
    'ucirvine': 'ucirv',
    'prairieviewam': 'pvam',
    'prairieview': 'pvam',
    'grandcanyon': 'gc',
    'memphis': 'memp',
    'wichitastate': 'wichst',
}

def clean(s):
    s = unicodedata.normalize('NFKD', str(s)).encode('ascii', 'ignore').decode().lower()
    cleaned = re.sub(r'[^a-z0-9]', '', s)
    return NAME_ALIASES.get(cleaned, cleaned)

def load_consensus(sport):
    fpath = FILES.get(sport)
    if not fpath or not fpath.exists():
        return {}
    try:
        data = json.loads(fpath.read_text())
        lookup = {}
        for g in data.get('games', []):
            away = clean(g.get('away', ''))
            home = clean(g.get('home', ''))
            lookup[(away, home)] = (g, False)
            lookup[(home, away)] = (g, True)
        return lookup
    except Exception:
        return {}

def match_teams(away_raw, home_raw, consensus_map):
    a = clean(away_raw)
    h = clean(home_raw)
    
    # Exact cleaned match
    if (a, h) in consensus_map:
        return consensus_map[(a, h)]
    
    # Substring / partial match on clean tokens
    for (ca, ch), val in consensus_map.items():
        if (ca in a or a in ca) and (ch in h or h in ch):
            return val
    return None

def add_shadow(result, route, totals, state, now):
    league = result.get('league')
    consensus_map = load_consensus(league)
    matched_consensus = 0

    for g in result.get('games', []):
        home_name = g['home']
        away_name = g['away']
        
        match = match_teams(away_name, home_name, consensus_map) if consensus_map else None
        if match:
            c_entry, is_flipped = match
            if c_entry.get('consensus_total') is not None:
                tot = c_entry['consensus_total']
                ap = c_entry.get('away_projected')
                hp = c_entry.get('home_projected')
                if ap is not None and hp is not None:
                    away_score = hp if is_flipped else ap
                    home_score = ap if is_flipped else hp
                else:
                    away_score = round(tot / 2.0, 1)
                    home_score = round(tot / 2.0, 1)
                
                g['projection'] = dict(
                    home=home_score,
                    away=away_score,
                    total=tot
                )
                src_count = c_entry.get('sources', 3)
                g['model_status'] = f'Consensus model ({src_count}-source consensus: PropFinder, SportsLine, DRatings)'
                g['sample'] = None
                g.pop('projection_v2', None)
                matched_consensus += 1
                continue

        # If it's a sport configured with consensus files but this game wasn't matched
        if league in ('NCAAB', 'NBA', 'NFL') and consensus_map:
            g['projection'] = None
            g['sample'] = None
            g.pop('projection_v2', None)
            g['model_status'] = 'Projection unavailable (not covered by 3-site consensus)'

    if matched_consensus > 0:
        result['shadow_status'] = f'{league} projections use 3-source consensus exclusively ({matched_consensus} games matched; unlisted games marked unavailable)'
    elif league in ('NCAAB', 'NBA', 'NFL'):
        result['shadow_status'] = f'{league} consensus projections unavailable (waiting for consensus input)'
