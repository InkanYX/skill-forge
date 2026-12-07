"""Account defaults govern future work; completed and in-flight snapshots are immutable."""
import json
from copy import deepcopy

from sqlalchemy import select
from app.database import CreationProject, CreationExecution, ImageJob, AgentRun
from app.image_quality_defaults import image_parameters


def bind_profile(profile, current, image=False, size=None):
    result = deepcopy(profile)
    role = 'image_model_name' if image else 'planning_model_name'
    model = current.get(role) or result.get('model') or current.get('model_name', '')
    options = current.get('model_settings', {}).get(model, {})
    parameter_field = 'request_parameters' if image else 'text_parameters'
    fallback = current.get(parameter_field, {}) if model == current.get('model_name') else {}
    result.update(revision=current['revision'], model=model,
        parameters=deepcopy(options.get(parameter_field, fallback)),
        capabilities=deepcopy(options.get('capabilities', {})))
    if image and size and size != 'default':
        result['parameters']['size'] = size
    if image:
        result['parameters'] = image_parameters(model, result['parameters'])
        result.pop('review_model', None)
        result.pop('review_parameters', None)
        if current.get('auto_review') and current.get('planning_model_name'):
            result['review_model'] = current['planning_model_name']
            result['review_parameters'] = deepcopy(current.get('model_settings', {}).get(
                current['planning_model_name'], {}).get('vision_parameters', {}))
    return result


def same_connection(profile, current):
    return all(profile.get(key) == current.get(key) for key in ('base_url', 'generation_path', 'edit_path'))


def sync_account_tasks(session, config):
    """Called in the configuration save transaction, using only this account's rows."""
    current = {key: getattr(config, key) for key in (
        'id', 'revision', 'model_name', 'planning_model_name', 'image_model_name',
        'auto_review', 'base_url', 'generation_path', 'edit_path')}
    for key in ('model_settings', 'request_parameters', 'text_parameters'):
        current[key] = json.loads(getattr(config, key) or '{}')
    for project in session.scalars(select(CreationProject).where(CreationProject.owner_id == config.owner)
            .with_for_update(skip_locked=True)):
        content = json.loads(project.content)
        changed = False
        for field, role in (('planning_model', 'planning_model_name'), ('image_model', 'image_model_name')):
            if current[role] and content.get(field) != current[role]:
                content[field] = current[role]
                changed = True
        if changed:
            project.content = json.dumps(content, ensure_ascii=False)
            project.revision += 1
            project.updated_at = config.updated_at
    projects = select(CreationProject.id).where(CreationProject.owner_id == config.owner)
    for task in session.scalars(select(CreationExecution).where(CreationExecution.project_id.in_(projects),
            CreationExecution.status == 'queued').with_for_update(skip_locked=True)):
        payload = json.loads(task.input)
        profile = payload.get('profile', {})
        if profile.get('id') != config.id or not same_connection(profile, current):
            continue
        payload['profile'] = bind_profile(profile, current, image=task.stage == 'images')
        for field, role in (('planning_model', 'planning_model_name'), ('image_model', 'image_model_name')):
            if current[role]: payload.setdefault('settings', {})[field] = current[role]
        task.input = json.dumps(payload, ensure_ascii=False)
        task.updated_at = config.updated_at
    for job in session.scalars(select(ImageJob).where(ImageJob.owner_id == config.owner,
            ImageJob.config_id == config.id, ImageJob.status.in_(('queued', 'paused')),
            ImageJob.deleted_at.is_(None)).with_for_update(skip_locked=True)):
        profile = json.loads(job.execution_profile or '{}')
        if not profile or profile.get('verification') or not same_connection(profile, current):
            continue
        updated = bind_profile(profile, current, image=True, size=job.size)
        job.execution_profile = json.dumps(updated, ensure_ascii=False)
        job.model_name, job.config_name, job.updated_at = updated['model'], config.name, config.updated_at
    for run in session.scalars(select(AgentRun).where(AgentRun.owner_id == config.owner,
            AgentRun.config_id == config.id, AgentRun.status == 'queued').with_for_update(skip_locked=True)):
        if current['planning_model_name']: run.model_name = current['planning_model_name']
        if current['auto_review'] and current['planning_model_name']:
            run.vision_model_name = current['planning_model_name']
