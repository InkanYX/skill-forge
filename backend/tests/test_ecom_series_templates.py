import copy
import json
from uuid import uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.creation_projects import process_creation_one
from app.database import ImageJob
from app.image_workflows import normalize, definitions, validate_ecom_brief
from test_standard_images import standard
from test_creation_projects import project_setup, confirmed_project, confirm, edit
from test_brief_requirements import complete_brief


def selection():
    return normalize({'mode': 'isolated', 'workflow': 'ecom-details-image',
        'options': {'template': 'auto', 'output': 'listing'}})


def create(setup):
    client, *_ = setup
    source = confirmed_project(setup)
    response = client.post('/api/creation-projects', json={'title': '逐张模板套图', 'kind': 'plan',
        'source_product_id': source['id'], 'goal': '主图展示产品，附图讲清材质', 'image_count': 2,
        'planning_model': 'planner', 'image_model': 'image-editor', 'skill': selection()})
    assert response.status_code == 201, response.text
    return response.json()


def content_for(plan):
    value = complete_brief({'shots': [
        {'id': 'hero', 'name': '产品场景主图', 'content': '完整展示真实产品', 'copy': '',
            'reference_ids': [plan['materials'][0]['id']]},
        {'id': 'material', 'name': '材质特写', 'content': '展示材质纹理', 'copy': 'Material Detail',
            'reference_ids': [plan['materials'][1]['id']]}]})
    for shot, template, variant in zip(value['shots'], ['02-lifestyle-scene', '04-detail-macro'], ['outdoor', 'texture']):
        shot['ecom_template'] = {'template': template, 'variant': variant, 'source': 'auto',
            'reason': '根据本张购买目的，分别采用完整场景或材质证据的表达。', 'needs_design': False}
    return value


def test_auto_defaults_and_invalid_template_combinations():
    assert definitions()[1]['defaults']['template'] == 'auto'
    assert selection()['options']['template'] == 'auto'
    for options in [{'template': 'auto', 'variant': 'morning'}, {'template': 'auto', 'scope': 'single', 'variant': 'morning'}]:
        with pytest.raises(HTTPException):
            normalize({'mode': 'isolated', 'workflow': 'ecom-details-image', 'options': options})
    with pytest.raises(ValueError, match='每张'):
        validate_ecom_brief(selection(), {'shots': [{'id': 'a'}]})
    with pytest.raises(ValueError, match='变体无效'):
        validate_ecom_brief(selection(), {'shots': [{'ecom_template': {'template': '04-detail-macro', 'variant': 'outdoor'}}]})


def test_legacy_fixed_plan_can_reselect_from_all_actual_templates(tmp_path, monkeypatch):
    from app.creation_skills import ecom_template_context
    from app.image_workflows import ROOT
    def read_template(_root, path, _offset, _limit):
        return {'content': (ROOT / 'ecom-details-image' / path).read_text(encoding='utf-8'), 'truncated': False}
    monkeypatch.setattr('app.creation_skills.read_text', read_template)
    snapshot = {'workflow_selection': normalize({'mode': 'isolated', 'workflow': 'ecom-details-image',
        'options': {'template': '02-lifestyle-scene'}}),
        'primary': {'skill_id': 'ecom', 'version_id': 'version'}}
    document = {'shots': [{'ecom_template': {'template': '02-lifestyle-scene',
        'variant': '', 'source': 'auto', 'needs_design': True}}]}
    library, sources = ecom_template_context(tmp_path, snapshot, 'brief', document)
    assert len(library) == len(sources) == 25
    assert all(item['sha256'] for item in sources)
    document['shots'][0]['ecom_template']['needs_design'] = False
    library, _ = ecom_template_context(tmp_path, snapshot, 'prompts', document)
    assert [item['template'] for item in library] == ['02-lifestyle-scene']


def test_manual_template_must_be_applied_and_unaffected_shots_stay_identical(project_setup):
    client, *_ = project_setup
    plan = create(project_setup)
    value = content_for(plan)
    plan = edit(client, plan, 'brief', value)
    changed = copy.deepcopy(plan['documents']['brief']['content'])
    changed['shots'][1]['ecom_template'].update(template='17-exploded-view', variant='', source='manual', needs_design=True)
    plan = edit(client, plan, 'brief', changed)
    response = client.post(f"/api/creation-projects/{plan['id']}/documents/brief/confirm", json={'revision': plan['revision']})
    assert response.status_code == 422 and '更新图需' in response.text
    baseline = plan['documents']['brief']['content']
    ready = copy.deepcopy(baseline)
    ready['shots'][1]['ecom_template']['needs_design'] = False
    validate_ecom_brief(selection(), ready, require_ready=True, baseline=baseline)
    wrong = copy.deepcopy(ready)
    wrong['shots'][1]['ecom_template']['template'] = '04-detail-macro'
    with pytest.raises(ValueError, match='手动指定'):
        validate_ecom_brief(selection(), wrong, require_ready=True, baseline=baseline)
    wrong = copy.deepcopy(ready)
    wrong['shots'][0]['layout'] = '不应修改其他图'
    with pytest.raises(ValueError, match='其他图片'):
        validate_ecom_brief(selection(), wrong, require_ready=True, baseline=baseline)


def test_auto_plan_manual_update_prompt_and_jobs_use_actual_templates(project_setup, monkeypatch):
    client, store, engine, _, _ = project_setup
    plan = create(project_setup)
    content = content_for(plan)
    observed = []

    def planner(_engine, _storage, _directory, snapshot, policy, payload, provider, **kwargs):
        observed.append(payload['stage'])
        library = {item['template']: item for item in payload['ecom_template_library']}
        assert all('prompt_template' in item and 'variants' in item for item in library.values())
        if payload['stage'] == 'brief':
            assert len(library) == 25
            assert 'texture' in library['04-detail-macro']['variants']
            value = copy.deepcopy(payload['current_draft'] or content)
            if payload['current_draft']:
                assert value['shots'][1]['ecom_template']['template'] == '17-exploded-view'
                value['shots'][1]['ecom_template'].update(needs_design=False, reason='按用户要求用拆解示意说明部件与材质关系。')
                value['shots'][1]['layout'] = '以有依据的部件拆解和引线说明真实结构。'
                value['shots'][1]['design']['composition'] = '部件沿真实连接关系分层展开，右侧放对应标签。'
        else:
            assert set(library) == {'02-lifestyle-scene', '17-exploded-view'}
            value = {'prompts': [{'shot_id': shot['id'], 'prompt':
                'Show the entire product, without added text or people.' if i == 0 else
                'Draw an evidence-based exploded structure with accurate connectors. Heading: Material Detail.',
                'reference_ids': shot['reference_ids']} for i, shot in enumerate(payload['previous']['brief']['shots'])]}
        assert kwargs['response_check'](json.dumps(value)) is None
        return json.dumps(value), {'used_skills': [{'name': 'ecom-details-image'}]}

    monkeypatch.setattr('app.skill_agent.plan_with_skills', planner)
    url = '/api/creation-projects/' + plan['id']
    def run(stage, **options):
        response = client.post(url + '/stages/' + stage, json={'revision': plan['revision'],
            'request_id': str(uuid4()), **options})
        assert response.status_code == 202, response.text
        assert process_creation_one(store)
        updated = client.get(url).json()
        assert updated['executions'][-1]['status'] == 'succeeded', updated['executions'][-1]
        assert any(item['method'] == 'template_context' for item in updated['executions'][-1]['output']['trace']['files'])
        return updated
    plan = run('brief', brief_mode='replan')
    first = copy.deepcopy(plan['documents']['brief']['content']['shots'][0])
    changed = copy.deepcopy(plan['documents']['brief']['content'])
    changed['shots'][1]['ecom_template'].update(template='17-exploded-view', variant='', source='manual', needs_design=True)
    plan = edit(client, plan, 'brief', changed)
    plan = run('brief', brief_mode='optimize')
    assert plan['documents']['brief']['content']['shots'][0] == first
    plan = confirm(client, plan, 'brief')
    plan = run('prompts')
    plan = confirm(client, plan, 'prompts')
    response = client.post(url + '/generate', json={'revision': plan['revision'], 'request_id': str(uuid4()),
        'shot_ids': ['hero', 'material'], 'image_model': 'image-editor'})
    assert response.status_code == 202, response.text
    assert process_creation_one(store)
    with Session(engine) as session:
        jobs = session.query(ImageJob).filter(ImageJob.task_id == plan['id']).all()
        assert len(jobs) == 2
        assert {json.loads(job.execution_profile)['shot_template']['template'] for job in jobs} == {'02-lifestyle-scene', '17-exploded-view'}
    assert observed == ['brief', 'brief', 'prompts']
