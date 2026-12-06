"""Opponent-adjusted score ratings for NCAAB (shadow projection only)."""
from datetime import datetime, timedelta

LAMBDA = 6.0
HFA_MAX = 3.0
ITERATIONS = 40
MIN_GAMES = 3


def fit(rows, lam=LAMBDA, iterations=ITERATIONS):
    """rows: (scorer, defender, loc, points); loc +1 scorer home, -1 away, 0 neutral."""
    if not rows:
        return None
    mu = sum(r[3] for r in rows) / len(rows)
    off, dfn, hfa = {}, {}, 1.5
    games, by_scorer, by_defender = {}, {}, {}
    for r in rows:
        for t in (r[0], r[1]):
            off.setdefault(t, 0.0)
            dfn.setdefault(t, 0.0)
        games[r[0]] = games.get(r[0], 0) + 1
        by_scorer.setdefault(r[0], []).append(r)
        by_defender.setdefault(r[1], []).append(r)
    for _ in range(iterations):
        for t, rs in by_scorer.items():
            off[t] = sum(p - mu - hfa * loc - dfn[d] for s, d, loc, p in rs) / (len(rs) + lam)
        for t, rs in by_defender.items():
            dfn[t] = sum(p - mu - hfa * loc - off[s] for s, d, loc, p in rs) / (len(rs) + lam)
        num = sum(loc * (p - mu - off[s] - dfn[d]) for s, d, loc, p in rows)
        den = sum(loc * loc for s, d, loc, p in rows) + 20
        hfa = max(0.0, min(HFA_MAX, num / den))
    return dict(mu=mu, off=off, dfn=dfn, hfa=hfa, games=games)


def project(model, home, away, neutral=False):
    if not model:
        return None
    g = model['games']
    if min(g.get(home, 0), g.get(away, 0)) < MIN_GAMES:
        return None
    h = 0.0 if neutral else model['hfa']
    hp = model['mu'] + h + model['off'][home] + model['dfn'][away]
    ap = model['mu'] - h + model['off'][away] + model['dfn'][home]
    return dict(home=round(hp, 1), away=round(ap, 1), total=round(hp + ap, 1), margin=round(hp - ap, 1))


def parse_scoreboard(data):
    rows = []
    for event in data.get('events', []):
        for comp in event.get('competitions', []):
            if not comp.get('status', event.get('status', {})).get('type', {}).get('completed'):
                continue
            cs = comp.get('competitors', [])
            if len(cs) != 2:
                continue
            try:
                pts = [float(c['score']) for c in cs]
            except (KeyError, TypeError, ValueError):
                continue
            ids = [str(c.get('team', {}).get('id')) for c in cs]
            neutral = bool(comp.get('neutralSite'))
            for i in (0, 1):
                loc = 0 if neutral else (1 if cs[i].get('homeAway') == 'home' else -1 if cs[i].get('homeAway') == 'away' else 0)
                rows.append((ids[i], ids[1 - i], loc, pts[i]))
    return rows


def season_dates(now):
    year = now.year if now.month >= 7 else now.year - 1
    day = datetime(year, 11, 1, tzinfo=now.tzinfo)
    out = []
    while day.date() <= now.date():
        out.append(day.strftime('%Y%m%d'))
        day += timedelta(days=1)
    return out
