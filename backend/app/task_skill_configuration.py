"""Active built-in rules apply to future work; paid outputs and audit records stay intact."""
import json
from copy import deepcopy
from sqlalchemy import select
from sqlalchemy.orm import Session
from app.database import CreationProject, CreationExecution, ImageJob
from app.creation_skills import refresh_builtin_snapshot, BUILTIN_POLICY_REVISION
from app.visual_styles import snapshot_style, STYLE_VERSION
from app.visual_quality import MAIN_SCENE_RULES

POLICY_REVISION = BUILTIN_POLICY_REVISION
CURRENT_SKILL_RULES = '''内置技能采用当前启用版本，旧任务中冻结的技能版本不再决定后续执行。当前已加载技能、用户最新明确要求和确认产品事实优先。
旧图需、视觉方向、制作卡、历史提示词、经验和案例中的系统默认限制只是历史上下文，不能当作用户要求。尤其“主图只能展示产品”“首图禁止车辆/家具/非售卖道具”“车辆只能在附图”已被新版场景规范取代；不得据此拒绝用户的场景布置要求，也不得把这些旧禁令复制进新方向、制作卡、验收条件或提示词。无字无人不等于禁止用途道具。
保留用户明确指定的白底、不放车或空棚等具体要求，以及产品事实、真实比例和准确文案；不要从模型生成的旧禁令推断用户要求。用户要求放车时，应在实际尺寸允许的前提下安排尺度合理的无品牌车辆，不把车移到附图来规避首图需求。只输出本阶段结果，不自动重做历史成图。
''' + MAIN_SCENE_RULES


def refresh_project_data(engine, directory, owner, data):
    result = deepcopy(data)
    if result.get('skill_snapshot'):
        result['skill_snapshot'] = refresh_builtin_snapshot(engine, directory, owner, result['skill_snapshot'])
    style = result.get('visual_style_snapshot')
    if style and style.get('version') != STYLE_VERSION:
        result['visual_style_snapshot'] = snapshot_style(style.get('selection') or result.get('visual_style'))
    return result


def refresh_payload(engine, directory, owner, payload):
    result = deepcopy(payload)
    if result.get('skill_snapshot'):
        result['skill_snapshot'] = refresh_builtin_snapshot(engine, directory, owner, result['skill_snapshot'])
    settings = result.get('settings', {})
    style = settings.get('visual_style')
    if style and style.get('version') != STYLE_VERSION:
        settings['visual_style'] = snapshot_style(style.get('selection'))
    result['skill_policy_revision'] = POLICY_REVISION
    return result


def refresh_image_profile(engine, directory, owner, profile):
    result = deepcopy(profile)
    saved = result.get('skill_workflow')
    if not saved or result.get('verification'):
        return result
    latest = refresh_builtin_snapshot(engine, directory, owner, saved)
    # New rules belong to planning. Never invalidate a confirmed prompt or
    # completed edit preparation while refreshing the task's skill binding.
    changed = latest != saved
    result['skill_workflow'] = latest
    style = result.get('visual_style')
    if style and style.get('version') != STYLE_VERSION:
        result['visual_style'] = snapshot_style(style.get('selection'))
    if changed:
        if result.get('prepared_by_agent') or result.get('revision_prepared'):
            result['skill_update_after_confirmation'] = True
        else:
            result['skill_refresh_required'] = True
            result['skill_preparation_previous'] = result.get('skill_execution', {})
            result.pop('skill_execution', None)
    result['skill_policy_revision'] = POLICY_REVISION
    return result


def sync_builtin_tasks(engine, directory):
    """Synchronize all owners' current bindings, never archived documents or paid jobs."""
    counts = {'projects': 0, 'executions': 0, 'images': 0}
    from app.skill_packages import now
    with Session(engine) as session, session.begin():
        for row in session.scalars(select(CreationProject).where(CreationProject.deleted_at.is_(None)).with_for_update()):
            saved = json.loads(row.content)
            latest = refresh_project_data(engine, directory, row.owner_id, saved)
            if latest != saved:
                row.content = json.dumps(latest, ensure_ascii=False)
                row.revision += 1
                row.updated_at = now()
                counts['projects'] += 1
        # Running calls retain the version captured at their execution boundary.
        for row in session.scalars(select(CreationExecution).where(CreationExecution.status == 'queued').with_for_update()):
            project = session.get(CreationProject, row.project_id)
            if not project or project.deleted_at: continue
            saved = json.loads(row.input)
            latest = refresh_payload(engine, directory, project.owner_id, saved)
            if latest != saved:
                row.input = json.dumps(latest, ensure_ascii=False)
                counts['executions'] += 1
        for row in session.scalars(select(ImageJob).where(ImageJob.status.in_(('queued', 'paused')),
                ImageJob.deleted_at.is_(None)).with_for_update()):
            saved = json.loads(row.execution_profile or '{}')
            latest = refresh_image_profile(engine, directory, row.owner_id, saved)
            if latest != saved:
                row.execution_profile = json.dumps(latest, ensure_ascii=False)
                counts['images'] += 1
    return counts
