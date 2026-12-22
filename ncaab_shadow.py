"""Projection from external consensus (PropFinder + SportsLine + DRatings, plus Dimers when available) across sports."""
import json, re, unicodedata
from pathlib import Path

FILES = {
    'NCAAB': Path('data/ncaab_consensus_today.json'),
    'NBA': Path('data/nba_totals_consensus_today.json'),
    'NFL': Path('data/nfl_totals_consensus_week14.json'),
    'NCAAF': Path('data/ncaaf_totals_consensus_today.json')
}

NAME_ALIASES = {
    # Florida International
    'floridaintl': 'fiu',
    'floridainternational': 'fiu',
    'fiu': 'fiu',
    # UMKC / Kansas City
    'umkc': 'kansascity',
    'kansascity': 'kansascity',
    # IUPUI / IU Indianapolis
    'iupui': 'iuindianapolis',
    'iuindianapolis': 'iuindianapolis',
    'iuin': 'iuindianapolis',
    # Loyola Chicago
    'loyolachi': 'loyolachicago',
    'loyolachicago': 'loyolachicago',
    # Southeast Missouri State
    'semissouri': 'southeastmissouristate',
    'semissourist': 'southeastmissouristate',
    'southeastmissouristate': 'southeastmissouristate',
    'semo': 'southeastmissouristate',
    # UIC
    'uic': 'uic',
    'illinois-chicago': 'uic',
    'illinoischicago': 'uic',
    'illchi': 'uic',
    # Existing aliases
    'ncstate': 'ncstate',
    'ncst': 'ncstate',
    'northcarolinastate': 'ncstate',
    'uncgreensboro': 'uncg',
    'uncg': 'uncg',
    'tennesseestate': 'tnst',
    'tnst': 'tnst',
    'westernillinois': 'wiu',
    'wiu': 'wiu',
    'southcarolinastate': 'scst',
    'scst': 'scst',
    'northernkentucky': 'nku',
    'nku': 'nku',
    'northcarolinacentral': 'nccu',
    'nccu': 'nccu',
    'coloradostate': 'colost',
    'colost': 'colost',
    'kansasstate': 'kstate',
    'kstate': 'kstate',
    'oregonstate': 'orst',
    'orst': 'orst',
    'sandiegostate': 'sdst',
    'sdst': 'sdst',
    'montanastate': 'monst',
    'monst': 'monst',
    'northerniowa': 'niowa',
    'niowa': 'niowa',
    'ucirvine': 'ucirv',
    'ucirv': 'ucirv',
    'prairieviewam': 'pvam',
    'prairieview': 'pvam',
    'pvam': 'pvam',
    'grandcanyon': 'gc',
    'gc': 'gc',
    'memphis': 'memp',
    'memp': 'memp',
    'wichitastate': 'wichst',
    'wichst': 'wichst',
}

STOPWORDS = {
    'university', 'college', 'state', 'st', 'the', 'of', 'at',
    # Common mascots
    'wildcats', 'bulldogs', 'tigers', 'panthers', 'cougars', 'eagles', 'rams',
    'beavers', 'norse', 'knights', 'spartans', 'wolfpack', 'leathernecks',
    'shockers', 'antelopes', 'aztecs', 'bobcats', 'anteaters', 'toreros',
    'boilermakers', 'volunteers', 'cowboys', 'pioneers', 'roadrunners', 'lions',
    'musketeers', 'flames', 'bonnies', 'owls', 'kangaroos', 'redhawks',
    'jaguars', 'ramblers', 'riverhawks', 'racers', 'broncos', 'highlanders',
    'goldenbears', 'wolves', 'commodores'
}

def clean_alphanumeric(s):
    s = unicodedata.normalize('NFKD', str(s)).encode('ascii', 'ignore').decode().lower()
    return re.sub(r'[^a-z0-9]', '', s)

def get_tokens(s):
    s = unicodedata.normalize('NFKD', str(s)).encode('ascii', 'ignore').decode().lower()
    return set(re.findall(r'[a-z0-9]+', s))

def normalize_team(s):
    alpha = clean_alphanumeric(s)
    if alpha in NAME_ALIASES:
        return NAME_ALIASES[alpha]
    
    tokens = [t for t in re.findall(r'[a-z0-9]+', s.lower()) if t not in STOPWORDS]
    if tokens:
        clean_core = ''.join(tokens)
        if clean_core in NAME_ALIASES:
            return NAME_ALIASES[clean_core]
        return clean_core
    return alpha

def load_consensus(sport):
    fpath = FILES.get(sport)
    if not fpath or not fpath.exists():
        return []
    try:
        data = json.loads(fpath.read_text())
        return data.get('games', [])
    except Exception:
        return []

def match_single_team(name1, name2):
    c1 = clean_alphanumeric(name1)
    c2 = clean_alphanumeric(name2)
    if c1 == c2:
        return True
    
    n1 = normalize_team(name1)
    n2 = normalize_team(name2)
    if n1 == n2 or n1 in c2 or n2 in c1 or n1 in n2 or n2 in n1:
        return True
    
    # Significant token overlap (ignoring common mascots / stop words)
    t1 = {t for t in get_tokens(name1) if t not in STOPWORDS}
    t2 = {t for t in get_tokens(name2) if t not in STOPWORDS}
    if t1 and t2 and (t1.issubset(t2) or t2.issubset(t1) or (t1 & t2)):
        return True
    
    return False

def find_consensus_game(away_raw, home_raw, consensus_games):
    for g in consensus_games:
        c_away = g.get('away', '')
        c_home = g.get('home', '')
        
        # Straight match
        if match_single_team(away_raw, c_away) and match_single_team(home_raw, c_home):
            return g, False
        
        # Flipped match
        if match_single_team(away_raw, c_home) and match_single_team(home_raw, c_away):
            return g, True
    return None

def add_shadow(result, route, totals, state, now):
    league = result.get('league')
    consensus_games = load_consensus(league)
    matched_consensus = 0
    max_sources = 3

    for g in result.get('games', []):
        home_name = g['home']
        away_name = g['away']
        
        match = find_consensus_game(away_name, home_name, consensus_games) if consensus_games else None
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
                max_sources = max(max_sources, src_count)
                site_names = 'PropFinder, SportsLine, DRatings, Dimers' if src_count >= 4 else 'PropFinder, SportsLine, DRatings'
                g['model_status'] = f'Consensus model ({src_count}-source consensus: {site_names})'
                g['sample'] = None
                g.pop('projection_v2', None)
                matched_consensus += 1
                continue

        # If it's a sport configured with consensus files but this game wasn't matched
        if league in ('NCAAB', 'NBA', 'NFL') and consensus_games:
            g['projection'] = None
            g['sample'] = None
            g.pop('projection_v2', None)
            g['model_status'] = 'Projection unavailable (not covered by site consensus)'

    if matched_consensus > 0:
        result['shadow_status'] = f'{league} projections use {max_sources}-source consensus exclusively ({matched_consensus} games matched; unlisted games marked unavailable)'
    elif league in ('NCAAB', 'NBA', 'NFL'):
        result['shadow_status'] = f'{league} consensus projections unavailable (waiting for consensus input)'
