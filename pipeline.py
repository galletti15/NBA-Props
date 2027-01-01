"""NBA prop projection pipeline. Run: python pipeline.py  (needs ODDS_API_KEY env)"""
import os, csv, json, math, difflib, datetime as dt, requests, numpy as np, pandas as pd
from pathlib import Path
from scipy import stats as st
from espn_data import update_history, norm

SEASON_START = pd.Timestamp("2026-10-20")
KEY = os.environ.get("ODDS_API_KEY", "")
BASE = "https://api.the-odds-api.com/v4/sports/basketball_nba"
NY_BOOKS = "draftkings,fanduel,betmgm,williamhill_us,fanatics,betrivers,espnbet"
MARKETS = {
    "player_points": "PTS",
    "player_rebounds": "REB",
    "player_assists": "AST",
    "player_threes": "FG3M",
    "player_steals": "STL",
    "player_blocks": "BLK",
    "player_points_rebounds_assists": "PRA",
    "player_points_rebounds": "PR",
    "player_points_assists": "PA",
    "player_rebounds_assists": "RA",
    "player_blocks_steals": "ST+BK"
}
OUT = "docs/data.json"
DIAG = "docs/nba_diagnostics.json"
SEEN = {}
CONSENSUS_FILE = Path("data/nba_consensus_today.csv")
CONS_TEAM = {"GS":"GSW","NY":"NYK","NO":"NOP","PHO":"PHX","SA":"SAS"}
HDR = {"User-Agent": "Mozilla/5.0"}
P_PLAY = {"out":0.0,"doubtful":0.1,"questionable":0.5,"day-to-day":0.7,"probable":0.9}
K_PRIOR, W_LAST = 400.0, 0.35   # tune with backtest.py
NAME_ALIASES = {
    "nic claxton": "nicolas claxton",
    "bones hyland": "nahshon hyland",
    "cam thomas": "cameron thomas",
    "dominick barlow": "dom barlow",
    "ronald holland": "ron holland",
    "ronald holland ii": "ron holland",
    "elijah harkless": "ej harkless",
    "herbert jones": "herb jones"
}
TEAM_ABBR = {"Atlanta Hawks":"ATL","Boston Celtics":"BOS","Brooklyn Nets":"BKN","Charlotte Hornets":"CHA",
 "Chicago Bulls":"CHI","Cleveland Cavaliers":"CLE","Dallas Mavericks":"DAL","Denver Nuggets":"DEN",
 "Detroit Pistons":"DET","Golden State Warriors":"GSW","Houston Rockets":"HOU","Indiana Pacers":"IND",
 "Los Angeles Clippers":"LAC","LA Clippers":"LAC","Los Angeles Lakers":"LAL","Memphis Grizzlies":"MEM",
 "Miami Heat":"MIA","Milwaukee Bucks":"MIL","Minnesota Timberwolves":"MIN","New Orleans Pelicans":"NOP",
 "New York Knicks":"NYK","Oklahoma City Thunder":"OKC","Orlando Magic":"ORL","Philadelphia 76ers":"PHI",
 "Phoenix Suns":"PHX","Portland Trail Blazers":"POR","Sacramento Kings":"SAC","San Antonio Spurs":"SAS",
 "Toronto Raptors":"TOR","Utah Jazz":"UTA","Washington Wizards":"WAS"}

class OddsAPIError(RuntimeError):
    """Safe-to-log Odds API failure."""


def _fl(x):
    """Round down to a whole number (epsilon guards float noise such as 6.9999999)."""
    return None if x is None else float(math.floor(x + 1e-9))


def load_consensus():
    if not CONSENSUS_FILE.exists():
        return {}
    out = {}
    with CONSENSUS_FILE.open() as f:
        for r in csv.DictReader(f):
            row = {"team": r["team"], "name": r["player"]}
            for s in ["PTS", "REB", "AST", "FG3M", "STL", "BLK"]:
                v = r.get(s.lower())
                # single stats are rounded down first
                row[s] = _fl(float(v)) if v not in (None, "") else None
            # Combos are summed from the already rounded-down components
            pts = row.get("PTS")
            reb = row.get("REB")
            ast = row.get("AST")
            stl = row.get("STL")
            blk = row.get("BLK")
            if pts is not None and reb is not None and ast is not None:
                row["PRA"] = pts + reb + ast
                row["PR"] = pts + reb
                row["PA"] = pts + ast
                row["RA"] = reb + ast
            if stl is not None and blk is not None:
                row["ST+BK"] = stl + blk
            p_key = norm(r["player"])
            out[p_key] = row
            p_alias = NAME_ALIASES.get(p_key)
            if p_alias and p_alias not in out:
                out[p_alias] = row
    return out


def odds_request(path, expected_type, **params):
    if not KEY:
        raise OddsAPIError('ODDS_API_KEY is missing')
    try:
        response = requests.get(BASE + path, params={'apiKey': KEY, **params}, timeout=30)
    except requests.RequestException:
        raise OddsAPIError(f'Odds API {path}: network error or timeout') from None
    details = [f'Odds API {path}: HTTP {response.status_code}']
    for header in ('x-requests-remaining', 'x-requests-used', 'x-requests-last'):
        value = response.headers.get(header, '')
        if value.isascii() and value.replace('.', '', 1).isdigit():
            details.append(f'{header}={value}')
    context = '; '.join(details)
    try:
        data = response.json()
    except ValueError:
        raise OddsAPIError(context + '; response is not valid JSON') from None
    hints = {
        'OUT_OF_USAGE_CREDITS': 'Usage credits exhausted',
        'INVALID_API_KEY': 'API key rejected',
        'MISSING_API_KEY': 'API key missing',
        'INVALID_MARKET': 'Requested market rejected',
    }
    error_code = data.get('error_code') if isinstance(data, dict) else None
    hint = hints.get(error_code) if isinstance(error_code, str) else None
    if not 200 <= response.status_code < 300:
        fallback = {401: 'Authentication or account authorization failed',
                    403: 'Access denied', 429: 'Request limit reached'}.get(
                        response.status_code, 'Provider request failed')
        raise OddsAPIError(context + '; ' + (hint or fallback))
    if isinstance(data, dict) and ('error_code' in data or 'message' in data):
        raise OddsAPIError(context + '; ' + (hint or 'Provider returned an error object'))
    if not isinstance(data, expected_type):
        raise OddsAPIError(context + f'; expected {expected_type.__name__}, received {type(data).__name__}')
    if expected_type is list:
        required = {'id', 'commence_time', 'home_team', 'away_team'}
        if any(not isinstance(event, dict) or not required.issubset(event) for event in data):
            raise OddsAPIError(context + '; invalid game-list structure')
    if expected_type is dict and not isinstance(data.get('bookmakers'), list):
        raise OddsAPIError(context + '; missing or invalid bookmakers list')
    return data

def team_ctx(cur):
    """Opponent defense and pace factors (1.0 = league average) from this season's box scores."""
    tg = cur.groupby(["GAME_ID", "TEAM_ABBREVIATION", "OPP"]).PTS.sum().reset_index()
    tg.columns = ["GAME_ID", "TEAM", "OPP", "FOR"]
    m = tg.merge(tg[["GAME_ID", "TEAM", "FOR"]].rename(columns={"TEAM":"OPP", "FOR":"AGAINST"}), on=["GAME_ID", "OPP"])
    t = m.groupby("TEAM").agg(f=("FOR", "mean"), a=("AGAINST", "mean"), n=("FOR", "size"))
    lg = t.f.mean()
    w = t.n/(t.n + 5)   # shrink small samples toward average
    return {tm: (1 + w[tm]*(r.a/lg - 1), 1 + w[tm]*((r.f + r.a)/2/lg - 1)) for tm, r in t.iterrows()}

def injuries():
    j = requests.get("https://site.api.espn.com/apis/site/v2/sports/basketball/nba/injuries",
                     headers=HDR, timeout=30).json()
    return {norm(i["athlete"]["displayName"]): i.get("status", "")
            for t in j.get("injuries", []) for i in t.get("injuries", [])}

def play_prob(inj, name):
    s = inj.get(norm(name), "").lower()
    return next((v for k, v in P_PLAY.items() if k in s), 1.0)

def odds_events():
    events = odds_request('/events', list)
    now = pd.Timestamp.now(tz='UTC')
    cutoff = now + pd.Timedelta(hours=30)
    return [e for e in events if now < pd.to_datetime(e['commence_time'], utc=True) < cutoff]

def spreads():
    """Home-team median spread per event id (negative = home favored)."""
    r = odds_request('/odds', list, bookmakers=NY_BOOKS, markets='spreads', oddsFormat='american')
    out = {}
    for e in r:
        pts = [o["point"] for b in e.get("bookmakers", []) for m in b["markets"]
               for o in m["outcomes"] if o["name"] == e["home_team"]]
        if pts: out[e["id"]] = float(np.median(pts))
    return out

def props(ev):
    r = odds_request(f"/events/{ev['id']}/odds", dict, bookmakers=NY_BOOKS,
                     markets=','.join(MARKETS), oddsFormat='american')
    rows = []
    for b in r.get("bookmakers", []):
        for m in b["markets"]:
            by = {}
            for o in m["outcomes"]:
                by.setdefault((o["description"], o["point"]), {})[o["name"]] = o["price"]
            for (p, line), s in by.items():
                two = "Over" in s and "Under" in s
                rec = SEEN.setdefault(norm(p), {"name": p, "two": set(), "one": set()})
                rec["two" if two else "one"].add(m["key"])
                if two:
                    rows.append(dict(player=p, market=m["key"], line=line, book=b["title"],
                                     over=s["Over"], under=s["Under"], game=ev))
    return rows

def imp(a): return 100/(a+100) if a > 0 else -a/(-a+100)
def novig(o, u): po, pu = imp(o), imp(u); return po/(po+pu)
def wavg(x, w): x, w = np.asarray(x, float), np.asarray(w, float); return (x*w).sum()/w.sum()

def project(cur, prev, stat, opp_def, opp_pace, own_pace, b2b, spread, usage_boost):
    """Per-minute rate (Bayesian blend of history, season, last 10) x projected minutes x matchup."""
    if stat not in cur.columns:
        return 0.0, 0.05
    cur = cur.sort_values("GAME_DATE"); pri = prev.sort_values("GAME_DATE")
    n = len(cur)
    pw = 0.97 ** np.arange(len(pri))[::-1]
    prior = wavg(pri[stat]/pri.MIN.clip(lower=1), pri.MIN*pw) if len(pri) >= 15 else np.nan
    cur_rate = cur[stat].sum()/max(cur.MIN.sum(), 1) if n else np.nan
    last = cur.tail(10)
    last_rate = wavg(last[stat]/last.MIN.clip(lower=1), last.MIN*np.linspace(.5, 1, len(last))) if n else np.nan
    base = prior if not np.isnan(prior) else cur_rate
    m = cur.MIN.sum() if n else 0
    season_est = (m*cur_rate + K_PRIOR*base)/(m + K_PRIOR) if n else base
    rate = (1-W_LAST)*season_est + W_LAST*(last_rate if n >= 5 else season_est)
    mh = cur.MIN.tail(10).values if n >= 5 else pri.MIN.tail(20).values
    mins = wavg(mh, np.linspace(.5, 1, len(mh))); sd = max(np.std(mh), 2.0)
    if b2b: mins *= 0.97
    if abs(spread) > 11: mins *= 1 - min(0.08, (abs(spread)-11)*0.01)
    mins *= 1 + usage_boost*0.5
    mu = rate*mins*(opp_pace*own_pace)**0.5*opp_def**0.6*(1 + usage_boost*0.6)
    return mu, (sd/max(mins, 1))**2

def p_over(mu, line, var_extra, stat):
    if mu <= 0: return 0.0
    k = math.floor(line)
    if stat in ("PTS","REB","AST","FG3M","PRA","PR","PA","RA"):
        var = max(mu*(1.15 + var_extra*mu*0.5), mu*1.05)
        p = mu/var; n = mu*p/(1-p)
        return float(st.nbinom.sf(k, n, p))
    return float(st.poisson.sf(k, mu))

def write_diagnostics(cons, out, inj, events):
    """Explain why consensus players have no card, and list odds players with no consensus match."""
    teams_today = {TEAM_ABBR.get(e["home_team"]) for e in events} | {TEAM_ABBR.get(e["away_team"]) for e in events}
    shown = {norm(r["player"]) for r in out}
    rows, seen_names = [], set()
    for row in cons.values():
        name = row.get("name")
        if not name or name in seen_names:
            continue
        seen_names.add(name)
        k = norm(name)
        if k in shown or NAME_ALIASES.get(k) in shown:
            continue
        team = CONS_TEAM.get(row["team"], row["team"])
        rec = SEEN.get(k) or SEEN.get(NAME_ALIASES.get(k, k))
        if team not in teams_today:
            reason = "team has no game in the next 30 hours"
        elif rec is None:
            reason = "no prop lines for this player in the Odds API (US sportsbooks)"
        elif not rec["two"]:
            reason = "only one-sided lines posted (over or under missing)"
        elif play_prob(inj, name) == 0:
            reason = "ESPN injury status: out"
        else:
            reason = "posted markets not covered by the consensus stats"
        rows.append(dict(player=name, team=team, reason=reason,
                         markets_seen=sorted(rec["two"] | rec["one"]) if rec else []))
    cons_names = {k: v.get("name") for k, v in cons.items()}
    unmatched = []
    for k, rec in SEEN.items():
        if k in cons:
            continue
        near = difflib.get_close_matches(k, list(cons), n=1, cutoff=0.8)
        unmatched.append(dict(player=rec["name"], markets=sorted(rec["two"] | rec["one"]),
                              closest_consensus_name=cons_names.get(near[0]) if near else None))
    unmatched.sort(key=lambda r: (r["closest_consensus_name"] is None, r["player"]))
    payload = dict(updated=dt.datetime.utcnow().isoformat()+"Z", consensus_players=len(seen_names),
                   players_with_props=len(shown), odds_players_seen=len(SEEN),
                   consensus_players_without_cards=sorted(rows, key=lambda r: (r["reason"], r["player"])),
                   odds_players_without_consensus=unmatched)
    Path(DIAG).parent.mkdir(exist_ok=True)
    tmp = Path(DIAG).with_suffix(".tmp")
    tmp.write_text(json.dumps(payload))
    tmp.replace(DIAG)

def main():
    hist = update_history()
    cur = hist[hist.GAME_DATE >= SEASON_START]; prev = hist[hist.GAME_DATE < SEASON_START]
    print("history rows", len(hist), "current-season rows", len(cur))
    ctx = team_ctx(cur) if len(cur) else {}
    cons = load_consensus()
    print("consensus players", len(cons))
    inj = injuries(); sp = spreads()
    rows = []
    events = odds_events()
    for ev in events:
        try:
            rows += props(ev)
        except OddsAPIError:
            raise
        except Exception as exc:
            raise RuntimeError('NBA prop parsing failed: ' + type(exc).__name__) from None
    df = pd.DataFrame(rows); out = []
    if not df.empty:
        for (player, mkt), g in df.groupby(["player","market"]):
            stat = MARKETS[mkt]; k = norm(player)
            cr = cons.get(k) or cons.get(NAME_ALIASES.get(k, k))
            if cr is None or cr.get(stat) is None: continue
            pp = play_prob(inj, player)
            if pp == 0: continue
            c = cur[cur.KEY == k]; p = prev[prev.KEY == k]
            ev = g.iloc[0]["game"]
            team = CONS_TEAM.get(cr["team"], cr["team"])
            home, away = TEAM_ABBR.get(ev["home_team"]), TEAM_ABBR.get(ev["away_team"])
            opp = away if team == home else home
            od, op = ctx.get(opp, (1, 1)); _, own = ctx.get(team, (1, 1))
            b2b = bool(len(c) and (pd.Timestamp(ev["commence_time"]).tz_localize(None) - c.GAME_DATE.max()).days <= 1)
            hs = sp.get(ev["id"], 0.0); spread = hs if team == home else -hs
            mu = float(cr[stat])
            if stat in ("PTS", "REB", "AST", "FG3M", "STL", "BLK") and len(c) + len(p) >= 15:
                _, ve = project(c, p, stat, od, op, own, b2b, spread, 0.0)
            else:
                ve = 0.05
            
            cands = []
            for line_val, sub in g.groupby("line"):
                bo = sub.loc[sub.over.idxmax()]
                bu = sub.loc[sub.under.idxmax()]
                po = p_over(mu, float(line_val), ve, stat)
                fair = float(np.mean([novig(r.over, r.under) for r in sub.itertuples()]))
                edge = round((po - fair) * pp, 3)
                pick = "OVER" if po > fair else "UNDER"
                pick_best_odds = bo.over if pick == "OVER" else bu.under
                if pick_best_odds < -125:
                    continue
                cands.append(dict(line=float(line_val), bo=bo, bu=bu, po=po, fair=fair, edge=edge, pick=pick))
            
            if not cands:
                continue
            
            cands.sort(key=lambda x: abs(x["edge"]), reverse=True)
            best = cands[0]
            
            out.append(dict(player=player, team=team, opp=opp, market=stat, proj=round(mu, 2), line=best["line"],
                p_over=round(best["po"], 3), mkt_p_over=round(best["fair"], 3), edge=best["edge"],
                play_prob=pp, usage_boost=0.0, spread=spread,
                pick=best["pick"], best_over=f"{best['bo'].over:+d} {best['bo'].book}",
                best_under=f"{best['bu'].under:+d} {best['bu'].book}", status=inj.get(k, "").lower() or "healthy",
                tip=ev["commence_time"], proj_source="consensus"))
        out.sort(key=lambda r: -abs(r["edge"]))
    msg = "Projections are the average of RotoWire, FantasyPros, SportsLine and Dimers. Players without a consensus projection are not shown."
    json.dump({"updated": dt.datetime.utcnow().isoformat()+"Z", "message": msg, "props": out}, open(OUT, "w"))
    print(len(out), "props written")
    try:
        write_diagnostics(cons, out, inj, events)
    except Exception as exc:
        print("diagnostics skipped:", type(exc).__name__)

if __name__ == "__main__": main()
