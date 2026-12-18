"""Restore only the six verified SPC000251 materials and its pre-deletion selection."""
import argparse
import hashlib
import io
import json
import sys
from pathlib import Path

from dotenv import dotenv_values
from PIL import Image
from sqlalchemy import select
from sqlalchemy.orm import Session

root = Path(__file__).resolve().parents[2]
config = dotenv_values(root / '.lan-runtime/deployment.env')
parser = argparse.ArgumentParser()
parser.add_argument('--apply', action='store_true')
parser.add_argument('--workspace-code', action='store_true')
args = parser.parse_args()
backend = root / 'backend' if args.workspace_code else Path((root / '.lan-runtime/backend-release-root.txt').read_text(encoding='utf-8-sig').strip())
sys.path.insert(0, str(backend))
from app.database import CreationProject, CreationMaterial, CreationExecution, CreationDocument, ImageConfiguration, ImageJob, make_engine
from app.creation_materials import generation_reference, material_path, MAX_REFERENCE_BYTES
from app.creation_projects import touch, check_idle

PROJECT = '73fe057f-b34c-4486-ab5c-31cd85232498'
PLAN = '2dbd1319-f3b1-4754-986a-4aff24cb5ff3'
OWNER = '04a40a28-ecd5-404c-a2a7-d11c2378ad1a'
SOURCE_RUN = '0add809b-073c-4b21-96f9-a95585670b8f'
PRE_DELETE_DOCUMENT = 'b256bde9-1f77-49a6-a3b8-bfd6395aa15f'
RESTORE_IDS = {'18ddd1a9-9f38-4426-9faf-a06f1e4a5c62', '4831fb4d-718d-4bca-8782-6e2e6c69173d',
    '9b1e04ed-f089-4a50-ba72-2f7ee42dcc82', 'd9d7e3cc-d73b-48cb-874d-331bc9ffe45c',
    'f49accf9-0893-4fd3-b1ff-55cadd7cd7b3', 'eb2ee161-130a-49c7-942d-0871decc507e'}
engine = make_engine(config['DATABASE_URL'])
try:
    with Session(engine) as session, session.begin():
        project = session.get(CreationProject, PROJECT, with_for_update=args.apply)
        assert project.owner_id == OWNER and not project.deleted_at
        source = session.get(CreationExecution, SOURCE_RUN)
        assert source.project_id == PROJECT
        candidates = [m for m in json.loads(source.input)['materials'] if m['id'] in RESTORE_IDS]
        assert {m['id'] for m in candidates} == RESTORE_IDS
        doc = session.get(CreationDocument, PRE_DELETE_DOCUMENT)
        assert doc.project_id == PROJECT and doc.confirmed_at
        cfg = session.scalar(select(ImageConfiguration).where(ImageConfiguration.owner == OWNER))
        assert cfg is not None and cfg.image_model_name
        cfg_digest = hashlib.sha256(json.dumps({c.name: getattr(cfg, c.name) for c in cfg.__table__.columns}, sort_keys=True, default=str).encode()).hexdigest()
        plan = session.get(CreationProject, PLAN)
        plan_data = json.loads(plan.content)
        assert plan.owner_id == OWNER and plan_data.get('image_model') == cfg.image_model_name
        assert plan_data.get('planning_model') == cfg.planning_model_name
        from app.task_model_configuration import bind_profile
        current_config = {key: getattr(cfg, key) for key in ('revision', 'model_name', 'planning_model_name', 'image_model_name', 'auto_review')}
        for key in ('model_settings', 'request_parameters', 'text_parameters'):
            current_config[key] = json.loads(getattr(cfg, key) or '{}')
        effective = bind_profile({}, current_config, image=True)
        converted = []
        for item in candidates:
            path = material_path(Path(config['SKILL_FORGE_DATA_DIR']), PROJECT, item['id'])
            raw = path.read_bytes()
            assert len(raw) == item['size'] and hashlib.sha256(raw).hexdigest() == item['digest']
            prepared = generation_reference(raw)
            with Image.open(io.BytesIO(prepared)) as image:
                assert image.format == 'PNG' and image.width * image.height <= 20_000_000
                converted.append({'name': item['name'], 'original_bytes': len(raw), 'reference_bytes': len(prepared), 'pixels': list(image.size)})
            assert len(prepared) <= MAX_REFERENCE_BYTES
        if args.apply:
            check_idle(session, PROJECT)
            check_idle(session, PLAN)
            backup = root / '.lan-runtime/backups/fhx-materials-before-restore-20261216.json'
            if not backup.exists():
                backup.write_text(json.dumps({'project_id': PROJECT, 'revision': project.revision,
                    'content': json.loads(project.content), 'material_ids': list(session.scalars(select(CreationMaterial.id).where(CreationMaterial.project_id == PROJECT))),
                    'configuration_digest': cfg_digest}, ensure_ascii=False), encoding='utf-8')
            for item in candidates:
                existing = session.get(CreationMaterial, item['id'])
                if existing:
                    assert existing.project_id == PROJECT and existing.digest == item['digest']
                else:
                    session.add(CreationMaterial(project_id=PROJECT, **item))
            data = json.loads(project.content)
            already_restored = bool(data.get('material_recovery', {}).get('fhx-20261216'))
            if not already_restored:
                data.setdefault('active', {})['analysis'] = doc.id
                data['analysis_confirmed'] = True
                data['stage'] = 'analysis'
                data.pop('analysis_checkpoint', None)
                snapshot = json.loads(doc.content).get('research_snapshot')
                if snapshot: data['market_research'] = snapshot
                data.setdefault('material_recovery', {})['fhx-20261216'] = {'restored_ids': sorted(RESTORE_IDS), 'analysis_document': doc.id}
                touch(project, data)
            session.flush()
            assert session.scalar(select(CreationMaterial.id).where(CreationMaterial.id.in_(RESTORE_IDS)))
            session.refresh(cfg)
            assert hashlib.sha256(json.dumps({c.name: getattr(cfg, c.name) for c in cfg.__table__.columns}, sort_keys=True, default=str).encode()).hexdigest() == cfg_digest
        print(json.dumps({'status': 'restored' if args.apply else 'verified', 'materials': converted,
            'model': cfg.image_model_name, 'planning_model': cfg.planning_model_name, 'configuration_unchanged': True,
            'project_model_matches_configuration': True,
            'effective_image_parameters': {k: v for k, v in effective['parameters'].items() if k in ('quality', 'size', 'output_format', 'background', 'n')},
            'reference_limit_bytes': MAX_REFERENCE_BYTES}, ensure_ascii=True))
finally:
    engine.dispose()
