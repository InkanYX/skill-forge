"""Read-only release verification, no model or image provider requests."""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(sys.argv[1]).resolve()))
from sqlalchemy import select
from sqlalchemy.orm import Session
from app.database import SkillPackage, database_url, make_engine
from app.image_workflows import definitions, normalize
from app.creation_skills import planning_snapshot, snapshot_for
from app.database import data_directory

catalog = definitions()
assert [(len(item.get('layouts', [])), len(item.get('styles', [])), len(item.get('templates', []))) for item in catalog] == [(21, 22, 0), (0, 0, 25)]
engine = make_engine(database_url())
try:
    with Session(engine) as session:
        rows = list(session.scalars(select(SkillPackage).where(SkillPackage.name.in_([item['id'] for item in catalog]), SkillPackage.source == 'builtin')))
        assert len(rows) == 2 and all(row.current_version_id for row in rows), 'New Skills are not active.'
    for item in catalog:
        choice = normalize({'mode': 'isolated', 'workflow': item['id'], 'options': item['defaults']})
        snapshot = snapshot_for(engine, data_directory(), None, '图片策划', choice)
        snapshot = planning_snapshot(engine, data_directory(), None, snapshot, 'a_plus')
        assert [row['name'] for row in snapshot['catalog']] == [item['id']]
        assert not snapshot['companions'] and not snapshot['allow_auto']
    print(json.dumps({'status': 'ready', 'workflows': [item['id'] for item in catalog], 'layouts': 21, 'styles': 22, 'templates': 25, 'paid_calls': 0}))
finally:
    engine.dispose()
