"""Walk-forward backtest of NCAAB opponent-adjusted ratings (no Odds API credits)."""
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
import requests
import ncaab_ratings as nr
import ncaab_shadow as sh

STATE = Path('data/free-plan-totals.json')
OUT = Path('docs/ncaab-backtest.json')
LAMBDAS = (1, 2, 3, 4, 6, 8)
WARMUP_DAYS = 14


def games_from(rows):
    out = []
    for i in range(0, len(rows) - 1, 2):
        a, b = rows[i], rows[i + 1]
        if a[0] != b[1] or a[1] != b[0]:
            continue
        if a[2] == -1:
            a, b = b, a
        out.append((a[0], b[0], a[2] == 0, a[3], b[3]))
    return out


def evaluate(days, lams=LAMBDAS, warmup=WARMUP_DAYS):
    keys = sorted(days)
    res = {l: dict(n=0, ae_margin=0.0, ae_zero=0.0, ae_total=0.0, bias_total=0.0, sxy=0.0, sxx=0.0) for l in lams}
    for k in range(warmup, len(keys)):
        test = games_from([tuple(r) for r in days[keys[k]]])
        if not test:
            continue
        train = [tuple(r) for d in keys[:k] for r in days[d]]
        for lam in lams:
            model = nr.fit(train, lam=lam)
            r = res[lam]
            for h, a, neutral, hp, ap in test:
                p = nr.project(model, h, a, neutral=neutral)
                if not p:
                    continue
                am, at = hp - ap, hp + ap
                r['n'] += 1
                r['ae_margin'] += abs(am - p['margin'])
                r['ae_zero'] += abs(am)
                r['ae_total'] += abs(at - p['total'])
                r['bias_total'] += p['total'] - at
                r['sxy'] += am * p['margin']
                r['sxx'] += p['margin'] ** 2
    out = {}
    for lam, r in res.items():
        n = r['n']
        if n:
            out[str(lam)] = dict(games=n, margin_mae=round(r['ae_margin'] / n, 2), margin_mae_if_predicting_zero=round(r['ae_zero'] / n, 2),
                                 total_mae=round(r['ae_total'] / n, 2), total_bias=round(r['bias_total'] / n, 2),
                                 margin_slope=round(r['sxy'] / r['sxx'], 3) if r['sxx'] else None)
    return out


def load_days(now):
    state = json.loads(STATE.read_text()) if STATE.exists() else {}
    days = dict(state.get('ncaab_days', {}))
    cutoff = (now - timedelta(days=2)).strftime('%Y%m%d')
    for d in nr.season_dates(now):
        if d <= cutoff and d not in days:
            r = requests.get(sh.BASE, params=dict(dates=d, groups=50, limit=400), timeout=25)
            r.raise_for_status()
            days[d] = [list(x) for x in nr.parse_scoreboard(r.json())]
    return {d: v for d, v in days.items() if d <= cutoff}


def main():
    now = datetime.now(timezone.utc)
    days = load_days(now)
    result = dict(updated=now.isoformat(), days=len(days), warmup_days=WARMUP_DAYS,
                  note='Walk-forward: each day predicted using only earlier games. margin_slope above 1 means predictions are too compressed toward zero; below 1 means too spread out.',
                  by_lambda=evaluate(days))
    OUT.parent.mkdir(exist_ok=True)
    OUT.write_text(json.dumps(result, indent=1))
    print(json.dumps(result, indent=1))


if __name__ == '__main__':
    main()
