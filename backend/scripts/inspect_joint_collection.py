"""Read-only collection diagnostics; no model or MCP calls and no credentials."""
import json
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parents[1]))
from sqlalchemy import select
from sqlalchemy.orm import Session
from app.database import database_url, make_engine
from app.market_insights import MarketQuery
from app.joint_research import COLLECTOR

engine = make_engine(database_url())
with Session(engine) as session:
    rows = session.scalars(select(MarketQuery).where(MarketQuery.tool == COLLECTOR).order_by(MarketQuery.created_at.desc()).limit(3)).all()
    for row in rows:
        result = json.loads(row.result or '{}')
        print(json.dumps({'id': row.id, 'status': row.status, 'phase': result.get('phase'), 'config': json.loads(row.arguments), 'selected': result.get('selected_asins'), 'versions': len(result.get('versions', []))}, ensure_ascii=False, default=str))
        for call in result.get('calls', []):
            response = call.get('response', call.get('result'))
            print(json.dumps({'id': call.get('id'), 'tool': call.get('tool'), 'status': call.get('status'), 'args': call.get('arguments'), 'shape': str(response)[:650]}, ensure_ascii=False))
        for attempt in result.get('report_attempts', [])[-1:]:
            draft = attempt.get('draft', {})
            print(json.dumps({'draft_slots': [(t.get('slot'), len(t.get('rows', []))) for t in draft.get('tables', [])], 'family_panel_count': len(draft.get('family_panel', []))}, ensure_ascii=False))
        destination = Path('.cache/joint-collection-diagnostic') / str(row.id)
        destination.mkdir(parents=True, exist_ok=True)
        (destination / 'saved-result.json').write_text(json.dumps(result, ensure_ascii=False), encoding='utf-8')
engine.dispose()
