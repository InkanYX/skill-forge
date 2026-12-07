"""Read-only release check; never contact an image or text provider."""
import json
import os
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'backend'))
from sqlalchemy import select
from sqlalchemy.orm import Session
from app.database import CreationProject, SkillPackage, SkillVersion, make_engine, database_url
from app.task_skill_configuration import refresh_project_data
from app.image_purpose import resolved_shot_size

engine = make_engine(database_url())
try:
    storage = Path(os.environ['SKILL_FORGE_DATA_DIR'])
    mismatches = 0
    projects = 0
    skills = []
    with Session(engine) as session:
        for package in session.scalars(select(SkillPackage).where(SkillPackage.source == 'builtin')):
            version = session.get(SkillVersion, package.current_version_id) if package.current_version_id else None
            skills.append({'name': package.name, 'version': version.version_label if version else None})
        for row in session.scalars(select(CreationProject).where(CreationProject.deleted_at.is_(None))):
            data = json.loads(row.content)
            if data.get('skill_snapshot'):
                projects += 1
                if refresh_project_data(engine, storage, row.owner_id, data) != data:
                    mismatches += 1
    assert resolved_shot_size({'goal': '制作商品套图'}) == '2000x2000'
    assert resolved_shot_size({'goal': '制作A+'}) == '1464x600'
    assert resolved_shot_size({'goal': '制作A+'}, '1200x900') == '1200x900'
    print(json.dumps({'projects_checked': projects, 'outdated_bindings': mismatches,
        'skills': skills, 'listing_default': '2000x2000', 'aplus_default': '1464x600',
        'provider_calls': 0}, ensure_ascii=False))
    if mismatches: raise SystemExit(1)
finally:
    engine.dispose()
