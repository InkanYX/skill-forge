"""Restart exactly one user's latest failed brief through the normal stage endpoint."""
import json
import os
import sys
import time
from pathlib import Path
from types import SimpleNamespace
from uuid import UUID
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'backend'))
from sqlalchemy import select
from sqlalchemy.orm import Session
from app.authorization import principal
from app.creation_projects import build_creation_router, StageInput
from app.database import UserAccount, CreationProject, CreationExecution, database_url, make_engine
from app.image_configurations import ImageConfigStore


def restart_latest(store, username, request_id):
    with Session(store.engine) as session:
        user = session.scalar(select(UserAccount).where(UserAccount.username == username))
        if not user or not user.is_active: raise RuntimeError('Account missing or disabled.')
        owner = user.id
        previous = session.get(CreationExecution, request_id)
        if previous:
            project = session.get(CreationProject, previous.project_id)
            if not project or project.owner_id != owner or previous.stage != 'brief':
                raise RuntimeError('Request ID belongs to another task.')
            return previous.id
        source = session.scalar(select(CreationExecution).join(CreationProject,
            CreationExecution.project_id == CreationProject.id).where(CreationProject.owner_id == owner,
            CreationExecution.stage == 'brief').order_by(CreationExecution.created_at.desc()).limit(1))
        if not source or source.status != 'failed':
            raise RuntimeError('Latest brief is not a failed task; no duplicate request submitted.')
        project = session.get(CreationProject, source.project_id)
        payload = json.loads(source.input)
        creative = payload.get('creative_planning', {})
        planning = payload.get('content_planning', {})
        value = StageInput(revision=project.revision, request_id=UUID(request_id),
            instruction=payload.get('instruction', ''), brief_mode=planning.get('mode'),
            planning_direction=planning.get('direction', ''),
            creative_mode=creative.get('mode', 'balanced'), creative_locked=creative.get('locked', ''),
            creative_flexible=creative.get('flexible', ''), explore_directions=creative.get('explore', False),
            creative_direction_id=(creative.get('selected_direction') or {}).get('id', ''))
        project_id = project.id
    route = next(route for route in build_creation_router(store).routes
        if route.path == '/api/creation-projects/{identifier}/stages/{stage}')
    token = principal.set({'id': owner})
    try:
        route.endpoint(SimpleNamespace(state=SimpleNamespace(image_owner=owner)), UUID(project_id), 'brief', value)
    finally:
        principal.reset(token)
    return request_id


def main():
    username, request_id, output_path = sys.argv[1:4]
    engine = make_engine(database_url())
    store = ImageConfigStore(engine, Path(os.environ['SKILL_FORGE_DATA_DIR']))
    try:
        identifier = restart_latest(store, username, request_id)
        while True:
            with Session(engine) as session:
                row = session.get(CreationExecution, identifier)
                payload, result = json.loads(row.input), json.loads(row.output or '{}')
                diagnostic = result.get('diagnostic', {})
                report = {'id': row.id, 'project_id': row.project_id, 'status': row.status,
                    'model': payload['profile']['model'], 'updated_at': row.updated_at,
                    'http_status': diagnostic.get('http_status'), 'error_type': diagnostic.get('error_type')}
                if row.status == 'succeeded':
                    project = session.get(CreationProject, row.project_id)
                    content = json.loads(project.content)
                    report['brief_document_id'] = content.get('active', {}).get('brief')
                Path(output_path).write_text(json.dumps(report, ensure_ascii=True, indent=2), encoding='utf-8')
                if row.status not in ('queued', 'running'): break
            time.sleep(10)
    finally:
        engine.dispose()


if __name__ == '__main__': main()
