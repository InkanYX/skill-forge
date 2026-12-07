"""Read-only account task diagnostics; excludes prompts, credentials and URLs."""
import json
import re
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'backend'))
from sqlalchemy import select, func, or_
from sqlalchemy.orm import Session
from app.database import UserAccount, ImageJob, ImageConfiguration, CreationProject, CreationExecution, database_url, make_engine


def clean(value):
    value = re.sub(r'https?://\S+', '[URL hidden]', str(value))
    value = re.sub(r'(?i)(bearer\s+|sk-)[\w.\-]+', '[credential hidden]', value)
    value = re.sub(r'(?i)((?:api[_-]?key|secret[_-]?key|token|authorization)["\s:=]+)[^\s,;"}]+', r'\1[hidden]', value)
    return value[:1800]


def diagnostic(raw):
    try:
        obj = json.loads(raw or '{}')
    except ValueError:
        return {}
    return {k: clean(obj[k]) for k in ('http_status', 'error_type', 'provider_message', 'method', 'path', 'elapsed_ms') if k in obj}


engine = make_engine(database_url())
try:
    with Session(engine) as session:
        user = session.scalar(select(UserAccount).where(or_(func.lower(UserAccount.username) == sys.argv[1].lower(), func.lower(UserAccount.display_name) == sys.argv[1].lower())))
        if user is None:
            candidates = list(session.scalars(select(UserAccount).where(or_(UserAccount.username.ilike('%' + sys.argv[1] + '%'), UserAccount.display_name.ilike('%' + sys.argv[1] + '%')))))
            output = {'found': False, 'candidates': [{'username': c.username, 'display_name': c.display_name} for c in candidates]}
        else:
            jobs = list(session.scalars(select(ImageJob).where(ImageJob.owner_id == user.id).order_by(ImageJob.created_at.desc()).limit(40)))
            configs = list(session.scalars(select(ImageConfiguration).where(ImageConfiguration.owner.in_([user.id, user.username]))))
            executions = list(session.scalars(select(CreationExecution).join(CreationProject,
                CreationExecution.project_id == CreationProject.id).where(CreationProject.owner_id == user.id)
                .order_by(CreationExecution.created_at.desc()).limit(8)))
            planning = []
            for execution in executions:
                payload = json.loads(execution.input or '{}')
                project = session.get(CreationProject, execution.project_id)
                content = json.loads(project.content or '{}') if project else {}
                planning.append({'id': execution.id, 'project_id': execution.project_id,
                    'stage': execution.stage, 'status': execution.status, 'created_at': execution.created_at,
                    'model': payload.get('profile', {}).get('model'), 'project_planning_model': content.get('planning_model'),
                    'error': clean(execution.error), 'diagnostic': diagnostic(json.dumps(json.loads(execution.output or '{}').get('diagnostic', {})))})
            context = []
            for j in jobs[:5]:
                profile = json.loads(j.execution_profile or '{}')
                project_id = profile.get('creation_project_id') or j.set_id
                project = session.get(CreationProject, project_id) if project_id else None
                content = json.loads(project.content or '{}') if project else {}
                context.append({'job_id': j.id, 'parent_job_id': j.parent_job_id,
                    'retry_source_job_id': profile.get('retry_source_job_id'),
                    'project_id': project_id, 'project_image_model': content.get('settings', {}).get('image_model'),
                    'project_updated_at': project.updated_at if project else None})
            output = {'found': True, 'username': user.username, 'owner_id': user.id, 'recent_context': context, 'recent_counts': dict(Counter(j.status for j in jobs)),
                'planning_executions': planning,
                'configurations': [{'id': c.id, 'model': c.image_model_name or c.model_name, 'planning_model': c.planning_model_name, 'selected_model': c.model_name, 'saved_models': json.loads(c.model_names or '[]'), 'saved_key': bool(c.encrypted_api_key), 'updated_at': c.updated_at} for c in configs],
                'jobs': [{'id': j.id, 'created_at': j.created_at, 'updated_at': j.updated_at, 'deleted_at': j.deleted_at, 'status': j.status, 'mode': j.mode,
                    'model': j.model_name, 'message': clean(j.message), 'shot': j.shot_index, 'set_id': j.set_id,
                    'diagnostic': diagnostic(j.provider_diagnostic),
                    'attempts': [{'attempt': a.get('attempt'), 'status': a.get('status'), 'diagnostic': diagnostic(json.dumps(a.get('diagnostic', {})))} for a in json.loads(j.execution_result or '{}').get('attempts', [])]} for j in jobs]}
    print(json.dumps(output, ensure_ascii=True, indent=2))
finally:
    engine.dispose()
