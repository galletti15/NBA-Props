"""Spread projection from consensus home/away scores, plus posted spread lines."""

def quotes(event, totals):
    home, away = totals.key(event['home_team']), totals.key(event['away_team'])
    out = []
    for book in event.get('bookmakers', []):
        for m in book.get('markets', []):
            if m.get('key') != 'spreads':
                continue
            h = a = None
            for o in m.get('outcomes', []):
                if o.get('point') is None or o.get('price') is None:
                    continue
                k = totals.key(o.get('name', ''))
                if k == home:
                    h = o
                elif k == away:
                    a = o
            if h and a and float(h['point']) == -float(a['point']):
                out.append(dict(book=book['title'], line=float(h['point']), home_price=float(h['price']), away_price=float(a['price']), updated=m.get('last_update', book.get('last_update'))))
    return out

def add_spreads(result, sport, totals):
    games = result.get('games', [])
    if not games:
        return
    events = {}
    status = 'Spread lines checked; unavailable lines are not inferred'
    try:
        for e in totals.odds(sport, '/odds', markets='spreads'):
            events[(totals.key(e['home_team']), totals.key(e['away_team']))] = e
    except Exception as exc:
        status = 'Spread odds unavailable: ' + (str(exc) if isinstance(exc, RuntimeError) else type(exc).__name__)
    for g in games:
        p = g.get('projection')
        if p and p.get('home') is not None and p.get('away') is not None and p['home'] != p['away']:
            g['spread_projection'] = dict(home_line=round(p['away'] - p['home'], 1))
            g['spread_status'] = status
        else:
            g['spread_projection'] = None
            g['spread_status'] = status + '. Spread projection unavailable: no team-level projection for this game'
        e = events.get((totals.key(g['home']), totals.key(g['away'])))
        g['spread_quotes'] = quotes(e, totals) if e else []
