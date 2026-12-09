"""NCAAB projection from external consensus (PropFinder + SportsLine + DRatings) with ratings fallback."""
import json
import time
from datetime import timedelta
from pathlib import Path
import ncaab_ratings as nr

BASE = 'https://site.api.espn.com/apis/site/v2/sports/basketball/mens-college-basketball/scoreboard'
DEADLINE_SECONDS = 300
CONSENSUS_FILE = Path('data/ncaab_consensus_today.json')


def season_rows(state, now, get):
    days = state.setdefault('ncaab_days', {})
    final_before = (now - timedelta(days=2)).strftime('%Y%m%d')
    start = time.monotonic()
    rows = []
    for d in nr.season_dates(now):
        if d in days:
            rows += [tuple(x) for x in days[d]]
            continue
        if time.monotonic() - start > DEADLINE_SECONDS:
            raise RuntimeError('Score history time budget reached')
        day_rows = nr.parse_scoreboard(get(BASE, dates=d, groups=50, limit=400))
        if d <= final_before:
            days[d] = [list(x) for x in day_rows]
        rows += day_rows
    return rows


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

    # Fit underlying ratings model as resilience fallback
    model = None
    idx = {}
    try:
        model = nr.fit(season_rows(state, now, totals.get))
        idx = totals.team_index(route)
    except Exception:
        pass

    for g in result.get('games', []):
        home_name = g['home'].strip().lower()
        away_name = g['away'].strip().lower()
        
        # Check external consensus first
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

        # Fallback to opponent-adjusted model
        hi, ai = idx.get(totals.key(g['home'])), idx.get(totals.key(g['away']))
        p = nr.project(model, hi, ai) if hi and ai and model else None
        g['projection'] = p
        g['sample'] = None
        g.pop('projection_v2', None)
        if p:
            g['model_status'] = 'Opponent-adjusted ratings fallback (insufficient external consensus)'
        elif hi and ai:
            g['model_status'] = 'Insufficient completed-game history'

    if matched_consensus > 0:
        result['shadow_status'] = f'NCAAB projections use external consensus model ({matched_consensus} games matched from PropFinder, SportsLine, DRatings)'
    else:
        result['shadow_status'] = 'NCAAB projections using opponent-adjusted fallback ratings (no external consensus matched)'
