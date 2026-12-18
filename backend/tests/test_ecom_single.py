"""Single ecom design stays independent of listing sets and never calls paid APIs."""
import copy
import json
from uuid import uuid4

import pytest
from sqlalchemy.orm import Session

from app.creation_projects import process_creation_one
from app.database import ImageJob
from app.image_workflows import normalize, instructions, required_resources
from app.image_purpose import main_shot_ids, resolved_shot_size
from test_standard_images import standard
from test_creation_projects import project_setup, confirmed_project, confirm
from test_brief_requirements import complete_brief


def selection(purpose='feature', canvas='2400x1350'):
    return normalize({'mode': 'isolated', 'workflow': 'ecom-details-image',
        'options': {'scope': 'single', 'purpose': purpose, 'canvas': canvas,
                    'template': '02-lifestyle-scene', 'variant': 'outdoor'}})


def create(client, source, **updates):
    return client.post('/api/creation-projects', json={
        'title': '独立功能图', 'kind': 'plan', 'source_product_id': source['id'],
        'goal': '只展示屋面材质', 'image_count': 1, 'planning_model': 'planner',
        'image_model': 'image-editor', 'skill': selection(), **updates})


def test_single_semantics_and_legacy_serialization():
    legacy = normalize({'mode': 'isolated', 'workflow': 'ecom-details-image'})
    assert set(legacy['options']) == {'template', 'variant', 'driver', 'output', 'campaign'}
    for purpose in ('feature', 'hero'):
        skill = selection(purpose)
        assert normalize(skill) == skill
        assert resolved_shot_size({'skill': skill}) == '2400x1350'
        assert main_shot_ids({'skill': skill}, {'shots': [{'id': 'one', 'name': '展示'}]}) == ({'one'} if purpose == 'hero' else set())
        assert required_resources(skill) == ['references/templates/02-lifestyle-scene.json']
        assert '严格只有一张' in instructions(skill)


def test_single_cannot_expand_count_or_document(project_setup):
    client, *_ = project_setup
    source = confirmed_project(project_setup)
    assert create(client, source, image_count=2).status_code == 422
    plan = create(client, source).json()
    url = '/api/creation-projects/' + plan['id']
    response = client.put(url, json={**plan['settings'], 'title': plan['title'],
        'revision': plan['revision'], 'image_count': 2})
    assert response.status_code == 422
    content = complete_brief({'shots': [{'id': str(i), 'name': '材质', 'content': '展示原件材质',
        'reference_ids': [plan['materials'][0]['id']]} for i in range(2)]})
    response = client.put(url + '/documents/brief', json={'revision': plan['revision'], 'content': content})
    assert response.status_code == 422 and '只能包含一张' in response.text


@pytest.mark.parametrize('automatic', [False, True])
def test_single_confirmed_flow_preserves_template_references_and_canvas(project_setup, monkeypatch, automatic):
    client, store, engine, _, _ = project_setup
    source = confirmed_project(project_setup)
    choice = selection()
    if automatic:
        choice['options'].update(template='auto', variant='')
    response = create(client, source, skill=choice)
    assert response.status_code == 201, response.text
    plan = response.json()
    assert plan['settings']['image_count'] == 1
    refs = [plan['materials'][0]['id']]
    content = complete_brief({'shots': [{'id': 'material', 'name': '屋面材质',
        'content': '实拍屋面材质', 'copy': 'Roof Material', 'reference_ids': refs}]})
    if automatic:
        content['shots'][0]['ecom_template'] = {'template': '04-detail-macro', 'variant': 'texture',
            'source': 'auto', 'reason': '金属屋面材质需要近景纹理与侧光，符合本张强调板肋和接缝的需求。'}
    observed = []

    def no_history(*args, **kwargs):
        pytest.fail('Single design must not query sibling plan history')
    monkeypatch.setattr('app.brief_planning.history_for', no_history)

    def planner(_engine, _storage, _directory, snapshot, policy, payload, provider, **options):
        observed.append(payload['stage'])
        assert snapshot['workflow_selection'] == choice
        assert [item['name'] for item in snapshot['catalog']] == ['ecom-details-image']
        assert '严格只有一张' in policy
        entries = payload['output_schema']['properties']['shots' if payload['stage'] == 'brief' else 'prompts']
        assert entries['minItems'] == entries['maxItems'] == 1
        if payload['stage'] == 'brief':
            assert payload['settings']['goal'] == '只展示屋面材质'
            assert payload['previous']['analysis']
            if automatic:
                assert len(payload['ecom_template_library']) == 25
                assert 'ecom_template' in payload['output_schema']['$defs']['Shot']['required']
                missing = copy.deepcopy(content)
                missing['shots'][0].pop('ecom_template')
                assert options['response_check'](json.dumps(missing)) is not None
            assert payload['content_planning']['history'] == []
            duplicate = copy.deepcopy(content)
            duplicate['shots'].append({**duplicate['shots'][0], 'id': 'extra'})
            assert '严格只有一张' in options['response_check'](json.dumps(duplicate))
            value = content
        else:
            if automatic:
                assert [item['template'] for item in payload['ecom_template_library']] == ['04-detail-macro']
            value = {'prompts': [{'shot_id': 'material', 'prompt':
                'Create a detailed roof material product image. Exact heading: "Roof Material".', 'reference_ids': refs}]}
        assert options['response_check'](json.dumps(value)) is None
        return json.dumps(value), {'used_skills': [{'name': 'ecom-details-image'}]}

    monkeypatch.setattr('app.skill_agent.plan_with_skills', planner)
    url = '/api/creation-projects/' + plan['id']
    for stage in ('brief', 'prompts'):
        response = client.post(url + '/stages/' + stage, json={'revision': plan['revision'],
            'request_id': str(uuid4()), **({'brief_mode': 'replan'} if stage == 'brief' else {})})
        assert response.status_code == 202, response.text
        assert process_creation_one(store)
        plan = client.get(url).json()
        assert plan['executions'][-1]['status'] == 'succeeded', plan['executions'][-1]
        plan = confirm(client, plan, stage)
    assert observed == ['brief', 'prompts']
    assert plan['documents']['brief']['content']['shots'][0]['copy'] == 'Roof Material'
    response = client.post(url + '/generate', json={'revision': plan['revision'],
        'request_id': str(uuid4()), 'shot_ids': ['material'], 'image_model': 'image-editor'})
    assert response.status_code == 202, response.text
    assert process_creation_one(store)
    with Session(engine) as session:
        jobs = session.query(ImageJob).filter(ImageJob.task_id == plan['id']).all()
        assert len(jobs) == 1
        profile = json.loads(jobs[0].execution_profile)
        assert profile['parameters']['size'] == '2400x1350'
        assert profile['skill_workflow']['workflow_selection'] == choice
        if automatic:
            assert profile['shot_template']['template'] == '04-detail-macro'


def test_single_scope_skips_all_p1_coverage():
    from app.brief_planning import require_priority_coverage
    require_priority_coverage({'settings': {'skill': selection()}, 'content_planning': {
        'selling_point_order': [{'id': 'p1', 'title': '其他功能', 'priority': 'P1'}]}}, {'shots': []})
