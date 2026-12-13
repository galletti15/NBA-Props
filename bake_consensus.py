import json
from datetime import datetime, timezone
from pathlib import Path

TOTALS_PATH = Path('docs/totals.json')
NBA_CONSENSUS = Path('docs/nba_totals_consensus_today.json')
NCAAB_CONSENSUS = Path('docs/ncaab_consensus_today.json')

if TOTALS_PATH.exists():
    data = json.loads(TOTALS_PATH.read_text())
    
    # Load consensus
    nba_games = json.loads(NBA_CONSENSUS.read_text()).get('games', []) if NBA_CONSENSUS.exists() else []
    ncaab_games = json.loads(NCAAB_CONSENSUS.read_text()).get('games', []) if NCAAB_CONSENSUS.exists() else []
    
    import ncaab_shadow
    
    for league_entry in data.get('leagues', []):
        league = league_entry.get('league')
        if league in ('NBA', 'NCAAB'):
            ncaab_shadow.add_shadow(league_entry, '', None, {}, datetime.now(timezone.utc))
            
    TOTALS_PATH.write_text(json.dumps(data, indent=2))
    print("Directly baked consensus into docs/totals.json")
