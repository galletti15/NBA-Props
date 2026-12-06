"""NCAAB projection from opponent-adjusted ratings (replaces the recent-score model)."""
import time
from datetime import timedelta
import ncaab_ratings as nr

BASE = 'https://site.api.espn.com/apis/site/v2/sports/basketball/mens-college-basketball/scoreboard'
DEADLINE_SECONDS = 300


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


def add_shadow(result, route, totals, state, now):
    try:
        model = nr.fit(season_rows(state, now, totals.get))
        idx = totals.team_index(route)
        for g in result.get('games', []):
            hi, ai = idx.get(totals.key(g['home'])), idx.get(totals.key(g['away']))
            p = nr.project(model, hi, ai) if hi and ai else None
            g['projection'] = p
            g['sample'] = None
            g.pop('projection_v2', None)
            if p:
                g['model_status'] = 'Opponent-adjusted ratings (this season only; not validated against betting lines)'
            elif hi and ai:
                g['model_status'] = 'Insufficient completed-game history'
        result['shadow_status'] = 'NCAAB projections now use opponent-adjusted ratings, replacing the recent-score model described above'
    except Exception as exc:
        reason = str(exc) if isinstance(exc, RuntimeError) else type(exc).__name__
        result['shadow_status'] = 'Opponent-adjusted ratings unavailable (' + reason + '); showing the older recent-score projection'
