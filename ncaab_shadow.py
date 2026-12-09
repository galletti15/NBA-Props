"""NCAAB projection from external consensus (PropFinder + SportsLine + DRatings) exclusively."""
import json
from pathlib import Path

CONSENSUS_FILE = Path('data/ncaab_consensus_today.json')


def load_consensus():
    if not CONSENSUS_FILE.exists():
        return {}
    try:
        data = json.loads(CONSENSUS_FILE.read_text())
        lookup = {}
        for g in data.get('games', []):
            away = g.get('away', '').strip().lower()
            home = g.get('home', '').strip().lower()
            lookup[(away, home)] = (g, False)
            lookup[(home, away)] = (g, True)
        return lookup
    except Exception:
        return {}


def add_shadow(result, route, totals, state, now):
    consensus_map = load_consensus()
    matched_consensus = 0

    for g in result.get('games', []):
        home_name = g['home'].strip().lower()
        away_name = g['away'].strip().lower()
        
        # Match against external consensus
        match = consensus_map.get((away_name, home_name))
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

        # No external consensus for this game -> leave projection as None
        g['projection'] = None
        g['sample'] = None
        g.pop('projection_v2', None)
        g['model_status'] = 'Projection unavailable (not covered by 3-site consensus)'

    if matched_consensus > 0:
        result['shadow_status'] = f'NCAAB projections use 3-source consensus exclusively ({matched_consensus} games matched; unlisted games marked unavailable)'
    else:
        result['shadow_status'] = 'NCAAB consensus projections unavailable (waiting for daily consensus input)'
