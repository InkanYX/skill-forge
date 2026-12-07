import copy
import json
from uuid import uuid4
from sqlalchemy import select
from sqlalchemy.orm import Session
from app.database import CreationProject, CreationDocument, CreationExecution, ImageJob, SkillPackage, SkillVersion
from app.creation_skills import snapshot_for, planning_snapshot, select_skill
from app.task_skill_configuration import refresh_image_profile, sync_builtin_tasks
from app.creation_projects import process_creation_one
from app.visual_styles import snapshot_style
from app.skill_agent import plan_with_skills
from test_creation_projects import project_setup, confirmed_project
from test_standard_images import standard


def old_snapshot(engine, snapshot):
    old = copy.deepcopy(snapshot)
    with Session(engine) as session, session.begin():
        current = session.get(SkillVersion, old['primary']['version_id'])
        previous = SkillVersion(id=str(uuid4()), skill_id=current.skill_id, version_label='old-policy',
            content_sha256='old', compiled_sha256='old', created_at=current.created_at)
        session.add(previous)
        previous_id, package_id = previous.id, previous.skill_id
    for item in [old['primary'], *old.get('catalog', []), *old.get('companions', [])]:
        if item['skill_id'] == package_id:
            item.update(version_id=previous_id, version='old-policy', sha256='old')
    old.pop('builtin_policy_revision', None)
    return old


def test_all_owners_upgrade_without_rewriting_completed_artifacts(project_setup):
    client, store, engine, directory, _ = project_setup
    project = confirmed_project(project_setup)
    with Session(engine) as session:
        row = session.get(CreationProject, project['id'])
        data = json.loads(row.content)
    old = old_snapshot(engine, data['skill_snapshot'])
    identifiers = []
    with Session(engine) as session, session.begin():
        original = session.get(CreationProject, project['id'])
        data['skill_snapshot'] = old
        data['visual_style_snapshot'] = snapshot_style({'preset':'cinematic'})
        data['visual_style_snapshot']['version'] = '2.1.0'
        original.content = json.dumps(data)
        for owner in ('owner-a', 'owner-b'):
            row = CreationProject(id=str(uuid4()), title='车棚', owner_id=owner,
                content=json.dumps(data), created_at=original.created_at, updated_at=original.updated_at)
            identifiers.append(row.id)
            session.add(row)
        docs = {d.id:d.content for d in session.scalars(select(CreationDocument))}
        for status in ('queued','paused','running','succeeded','failed','unknown'):
            identifier = str(uuid4())
            session.add(ImageJob(id=identifier, owner_id='owner-a', request_id=identifier,
                fingerprint=identifier, config_id='test',config_name='test',base_url='https://example.test',
                encrypted_key='',model_name='test',prompt='ORIGINAL',size='default',mode='generate',status=status,
                message='',created_at=original.created_at,updated_at=original.updated_at,
                execution_profile=json.dumps({'skill_workflow':old,'prepared_by_agent':True})))
        for status in ('queued','running','succeeded'):
            session.add(CreationExecution(id=str(uuid4()),project_id=original.id,stage='brief',status=status,
                input=json.dumps({'skill_snapshot':old}),output='{}',created_at=original.created_at,updated_at=original.updated_at))
    counts=sync_builtin_tasks(engine,directory)
    assert counts['projects'] == 3 and counts['images'] == 2 and counts['executions'] == 1
    assert sync_builtin_tasks(engine,directory) == {'projects':0,'images':0,'executions':0}
    with Session(engine) as session:
        for identifier in [project['id'], *identifiers]:
            data=json.loads(session.get(CreationProject,identifier).content)
            assert data['skill_snapshot']['primary']['version'] == '2.8.0'
            assert data['visual_style_snapshot']['version'] == '2.3.0'
        assert {d.id:d.content for d in session.scalars(select(CreationDocument))} == docs
        for job in session.scalars(select(ImageJob)):
            profile=json.loads(job.execution_profile)
            assert job.prompt == 'ORIGINAL'
            assert profile['skill_workflow']['primary']['version'] == ('2.8.0' if job.status in ('queued','paused') else 'old-policy')
            if job.status in ('queued','paused'):
                assert profile['skill_update_after_confirmation']
                assert not profile.get('skill_refresh_required')
        for execution in session.scalars(select(CreationExecution)):
            saved=json.loads(execution.input)
            if saved.get('skill_snapshot'):
                assert saved['skill_snapshot']['primary']['version'] == ('2.8.0' if execution.status=='queued' else 'old-policy')


def test_inherited_and_explicit_builtin_versions_follow_active_release(project_setup):
    client, store, engine, directory, project = project_setup
    with Session(engine) as session:
        data=json.loads(session.get(CreationProject,project['id']).content)
    old=old_snapshot(engine,data['skill_snapshot'])
    assert snapshot_for(engine,directory,None,'车棚',inherited=old)['primary']['version']=='2.8.0'
    assert select_skill(engine,directory,None,old['primary'])['version']=='2.8.0'
    for image_type in ('listing','a_plus'):
        current=planning_snapshot(engine,directory,None,old,image_type)
        assert current['primary']['version']=='2.8.0'
    # Repreparation preserves actual edit inputs and does not change provider or model.
    profile={'skill_workflow':old,'reference_manifest':[{'role':'product'}],
        'model':'configured-model','base_url':'https://configured.example','revision_prepared':True}
    updated=refresh_image_profile(engine,directory,None,profile)
    assert updated['reference_manifest']==profile['reference_manifest']
    assert updated['model']==profile['model'] and updated['base_url']==profile['base_url']
    assert updated['skill_update_after_confirmation'] and updated['revision_prepared']
    assert not updated.get('skill_refresh_required')
    assert profile['revision_prepared']
    unprepared = {key:value for key,value in profile.items() if key != 'revision_prepared'}
    assert refresh_image_profile(engine,directory,None,unprepared)['skill_refresh_required']


def test_queued_planning_resolves_latest_even_without_backfill(project_setup):
    client, store, engine, directory, _=project_setup
    project=confirmed_project(project_setup)
    with Session(engine) as session:
        original=json.loads(session.get(CreationProject,project['id']).content)['skill_snapshot']
    old=old_snapshot(engine,original)
    response=client.post('/api/creation-projects/'+project['id']+'/stages/brief',json={
        'revision':project['revision'],'request_id':str(uuid4()),'brief_mode':'replan'})
    assert response.status_code==202, response.text
    with Session(engine) as session, session.begin():
        execution=session.scalar(select(CreationExecution).where(CreationExecution.status=='queued'))
        payload=json.loads(execution.input);payload['skill_snapshot']=old;execution.input=json.dumps(payload)
    seen=[]
    def planner(store, identifier, project_id, payload, stage):
        seen.append(payload['skill_snapshot']['primary']['version'])
        raise ValueError('stop before any provider call')
    assert process_creation_one(store,planner=planner)
    assert seen==['2.8.0']


def test_old_direction_is_subordinate_to_current_rules_in_actual_model_context(project_setup, tmp_path):
    client, store, engine, directory, project=project_setup
    with Session(engine) as session:
        snapshot=json.loads(session.get(CreationProject,project['id']).content)['skill_snapshot']
    old=old_snapshot(engine,snapshot)
    old['pinned']=[old['primary']['skill_id']]
    seen=[]
    def provider(messages, tools):
        system='\n'.join(m['content'] for m in messages if m['role']=='system' and isinstance(m['content'],str))
        assert '旧图需、视觉方向、制作卡' in system
        assert '无字无人不等于禁止用途道具' in system
        assert '用户要求放车时' in system
        assert '车棚内停放合适尺度的车辆' in json.dumps(messages,ensure_ascii=False)
        seen.append(True)
        return {'content':'{"status":"ready","prompt":"A square carport scene with an unbranded car. No people or text."}'}
    _, trace=plan_with_skills(engine,directory,tmp_path/'context',old,'按当前技能策划',
        {'instruction':'首图棚内放一辆无品牌车','old_direction':'首图禁止车辆，只能放在附图。'},provider)
    assert seen
    assert trace['used_skills'][0]['version']=='2.8.0'


def test_builtin_sync_preserves_personal_version_selection(project_setup):
    client, store, engine, directory, project=project_setup
    with Session(engine) as session, session.begin():
        row=session.get(CreationProject,project['id']);data=json.loads(row.content)
        original=session.get(SkillVersion,data['skill_snapshot']['primary']['version_id'])
        package=SkillPackage(id=str(uuid4()),name='personal-style',source='imported',owner_id=row.owner_id,
            created_at=row.created_at,updated_at=row.updated_at)
        session.add(package)
        versions=[]
        for label in ('1.0','2.0'):
            v=SkillVersion(id=str(uuid4()),skill_id=package.id,version_label=label,
                content_sha256=label,compiled_sha256=label,created_at=row.created_at)
            session.add(v);versions.append(v.id)
        package.current_version_id=versions[1]
        saved={'skill_id':package.id,'version_id':versions[0],'name':package.name,'version':'1.0'}
        data['skill_snapshot']['companions']=[saved]
        data['skill_snapshot']['catalog'].append(saved)
        row.content=json.dumps(data)
    sync_builtin_tasks(engine,directory)
    with Session(engine) as session:
        data=json.loads(session.get(CreationProject,project['id']).content)
        assert data['skill_snapshot']['companions']==[saved]
